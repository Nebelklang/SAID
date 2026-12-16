"""Validate structural profiles against the packaged schema, without dependencies."""
from __future__ import annotations

from importlib.resources import files
import json
from pathlib import PurePosixPath, PureWindowsPath
import re

from said.core.content_policy import sensitive_text
from said.core.schema import validate_shape


def schema():
    return json.loads(files(__package__).joinpath("profile.schema.json").read_text(encoding="utf-8"))


def validate(profile):
    return _check(profile, False)


def validate_draft(document):
    """Accept a generated draft as a draft; it is never a supported profile."""
    return _check(document, True)


def _check(profile, draft):
    errors = []
    validate_shape(profile, schema(), "profile", errors)
    if errors:
        return {"schema": "said.game.profile-check.v1", "ok": False, "errors": errors, "draft": draft}
    template = profile.get("profile_kind") == "template"
    if draft:
        if profile.get("profile_kind") != "draft":
            errors.append("profile.profile_kind: a generated draft must be kind draft")
        if profile.get("public_release_allowed") is not False:
            errors.append("profile.public_release_allowed: must be false for a draft")
        if profile.get("release_status") != "draft":
            errors.append("profile.release_status: a draft has the status draft")
        if not isinstance(profile.get("origin"), dict):
            errors.append("profile.origin: required for a draft")
    else:
        if profile.get("public_release_allowed") is not True:
            errors.append("profile.public_release_allowed: must be true")
        if profile.get("release_status") not in ({"template"} if template else {"public_retail", "public_demo", "open_source"}):
            errors.append("profile.release_status: unsupported public profile status")
        if profile.get("profile_kind") == "draft" or "origin" in profile:
            errors.append("profile: generated drafts validate only as drafts")
    identity = profile.get("build_identity", {})
    if isinstance(identity, dict):
        hashes = identity.get("structure_hashes", [])
        if draft:
            if any(not isinstance(h, dict) or (h.get("value") is not None and not re.fullmatch(r"[a-f0-9]{64}", h.get("value"))) for h in hashes):
                errors.append("profile.build_identity.structure_hashes: a value is a fingerprint or null")
        elif not template and (not hashes or any(not isinstance(h, dict) or not re.fullmatch(r"[a-f0-9]{64}", h.get("value") or "") for h in hashes)):
            errors.append("profile.build_identity.structure_hashes: verified fingerprints required")
    engine = profile.get("engine", {})
    if isinstance(engine, dict):
        for adapter in engine.get("sdk_adapters", {}).values():
            if adapter not in {"said.text.locres"} and not (draft and adapter == "unassessed"):
                errors.append("profile.engine.sdk_adapters: adapter is not shipped")

    def inspect(value, key=""):
        if isinstance(value, dict):
            for name, child in value.items():
                if name in {"text_payload", "binary_data", "decryption_key", "private_key", "asset_content", "script"}:
                    errors.append("profile: embedded content is forbidden")
                inspect(child, name)
        elif isinstance(value, list):
            for child in value:
                inspect(child, key)
        elif isinstance(value, str):
            if sensitive_text(value):
                errors.append("profile: sensitive content is forbidden")
            if PureWindowsPath(value).is_absolute() or value.startswith(("/", "\\")) or re.search(r"(?<!\w)[A-Za-z]:[\\/]", value):
                errors.append("profile: absolute paths are forbidden")
            if key in {"path", "paths", "required_relative_paths", "negative_guards"} and (".." in PurePosixPath(value.replace("\\", "/")).parts or ":" in value):
                errors.append("profile: unsafe relative path")
    inspect(profile)
    for category, section in profile["assets"].items():
        if category != "text" and section.get("supported") is True:
            errors.append("profile.assets: processing is not shipped for " + category)
        elif draft and section.get("supported") is True:
            errors.append("profile.assets: a draft cannot claim support for " + category)
    for status in profile["roundtrip_status"]["text"].values():
        if status["status"] in {"verified", "partial"} and not status.get("evidence"):
            errors.append("profile.roundtrip_status: a measured status requires evidence")
        if draft and status["status"] != "unverified":
            errors.append("profile.roundtrip_status: a draft cannot claim a measured round trip")
    if template or draft:
        for section in profile.get("assets", {}).values():
            if isinstance(section, dict) and section.get("evidence", {}).get("confidence") != "unverified":
                errors.append("profile.assets: template evidence must be unverified")
    return {"schema": "said.game.profile-check.v1", "ok": not errors, "errors": sorted(set(errors)),
            "profile_id": profile.get("profile_id"), "template": template,
            "draft": draft, "deployment_supported": False}


def load(name):
    """Load a shipped template, never a machine-specific installation."""
    if name not in {"synthetic-demo", "unreal-locres-template"}:
        raise ValueError("Unknown profile template")
    return json.loads(files(__package__).joinpath(name + ".json").read_text(encoding="utf-8"))
