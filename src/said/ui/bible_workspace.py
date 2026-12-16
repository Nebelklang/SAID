"""Workspace bridge to the existing text-job Bible reader and writers."""
from contextlib import contextmanager
import re

from said.core import bible
from said.core.provenance import hash_json
from said.text import job
from said.ui.workspaces import Workspace


class StaleBibleVersion(ValueError):
    """The client must read the workspace Bible again."""


def _root(workspace):
    if not isinstance(workspace, Workspace) or workspace.kind != "project":
        raise ValueError("A registered text project is required")
    job.config(workspace.root)
    return workspace.root


def _state(workspace):
    root = workspace.root
    active = bible._current(root)
    decisions = sorted(bible._decisions(job, root), key=lambda row: row["id"])
    version = hash_json([workspace.id, active, decisions])
    return active, decisions, version


def describe(workspace):
    _root(workspace)
    active, decisions, version = _state(workspace)
    # This read also serves read-only mounts, where taking the job guard would write.
    if _state(workspace)[2] != version:
        raise StaleBibleVersion("Bible changed while reading")
    return {
        "revision": active["revision"] if active is not None else None,
        "version": version,
        "capabilities": {
            "read": True, "save_snapshot": not workspace.read_only,
            "save_decision": not workspace.read_only and active is not None,
        },
        "scope_fields": sorted(bible.SCOPE_FIELDS),
        "snapshot": active["content"] if active is not None else None,
        "decisions": decisions,
    }


class _RevisionConsumer:
    def __init__(self, workspace, expected, *, flat_snapshot=False):
        self.workspace = workspace
        self.expected = expected
        self.flat_snapshot = flat_snapshot

    def __getattr__(self, name):
        return getattr(job, name)

    @contextmanager
    def lock(self, root, purpose):
        # The core writer enters this extension point immediately before mutation.
        with job.lock(root, purpose, write_status=False):
            active, _, version = _state(self.workspace)
            if version != self.expected:
                raise StaleBibleVersion("Bible changed since it was read")
            if self.flat_snapshot and active and active["content"].get("layers"):
                raise ValueError("A layered Bible requires a profile and layers")
            yield


def save(workspace, payload, *, editor=None):
    """Save one existing writer operation with a compare under its own job lock."""
    root = _root(workspace)
    if workspace.read_only:
        raise PermissionError("Bible workspace is read-only")
    if (not isinstance(payload, dict) or set(payload) != {"version", "operation", "document"}
            or not isinstance(payload["version"], str) or not re.fullmatch(r"[a-f0-9]{64}", payload["version"])
            or not isinstance(payload["document"], dict)):
        raise ValueError("Bible save requires version, operation and document")
    document = payload["document"]
    if payload["operation"] == "snapshot":
        bundled = set(document) == {"profile", "layers"}
        if bundled:
            if (not isinstance(document["profile"], dict) or not isinstance(document["layers"], list)
                    or any(not isinstance(layer, dict) for layer in document["layers"])):
                raise ValueError("Bible bundle requires an object profile and a list of layer objects")
        elif document.get("schema") != bible.SCHEMA or "layers" in document:
            raise ValueError("Use a Bible snapshot or a profile/layers bundle")
        owner = _RevisionConsumer(workspace, payload["version"], flat_snapshot=not bundled)
        return bible.install(root, document, consumer=owner)
    if payload["operation"] == "decision":
        if not isinstance(editor, str) or not editor.strip() or "by" in document:
            raise ValueError("An authenticated editor is required")
        return bible.decide(root, document, editor, consumer=_RevisionConsumer(workspace, payload["version"]))
    raise ValueError("Unknown Bible save operation")
