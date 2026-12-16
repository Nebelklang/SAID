"""Connect a single registered project to explicitly configured local chat models."""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes
from said.text.migration import read_state

from .assistant_store import AssistantStore
from .local_chat import ChatError, LocalChatProvider


PROVIDER_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
TURN_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
TEXT_LIMIT = 8192


class TurnConflict(ValueError):
    pass


def _message_provider(event):
    parts = event["id"].split(":")
    if (len(parts) == 4 and parts[0] == "message" and TURN_ID.fullmatch(parts[1])
            and PROVIDER_ID.fullmatch(parts[2]) and parts[3] == event.get("role")):
        return parts[2]
    return None


class ProjectAssistant:
    def __init__(self, workspace, providers):
        if workspace.kind != "project" or workspace.read_only:
            raise ValueError("Assistant requires a writable registered project")
        self.store = AssistantStore(workspace)
        self.workspace = workspace.id
        self.providers = providers
        self.lock = Lock()

    def offer(self):
        return {"workspace": self.workspace, "providers": [
            {"id": key, "label": provider.label} for key, provider in self.providers.items()
        ]}

    def history(self, workspace):
        snapshot = self.store.history(workspace)
        ledger = {}
        for event in snapshot["events"]:
            if event["kind"] != "message":
                continue
            provider = _message_provider(event)
            ledger[event["id"]] = {**event, "provider": provider} if provider else event
        receipt = read_state(self.store.workspace.root, "translations")
        for row in receipt.get("review_history", []):
            change, value = row.get("translation_change"), row.get("value")
            if (row.get("schema") != "said.inbox.decision.v1" or row.get("choice") != "approve"
                    or not isinstance(change, dict) or not isinstance(value, str)):
                continue
            after = hash_bytes(value.encode("utf-8"))
            if change.get("after_sha256") != after or change.get("before_sha256") == after:
                continue
            key = "change:" + row["id"]
            ledger[key] = {"id": key, "kind": "change", "state": "applied", "target": row["target"],
                           "operation": "text.accept", "at": row["created_at"]}
        events = sorted(ledger.values(), key=lambda event: event["at"])
        return {**snapshot, "events": events[-250:]}

    @contextmanager
    def turn(self, workspace, data, *, changed):
        if data.keys() != {"provider", "id", "text"} or any(not isinstance(value, str) for value in data.values()):
            raise ValueError("Invalid assistant request")
        provider, turn_id, prompt = data["provider"], data["id"], data["text"].strip()
        if provider not in self.providers or not TURN_ID.fullmatch(turn_id) or not 1 <= len(prompt) <= TEXT_LIMIT:
            raise ValueError("Invalid assistant request")
        if not self.lock.acquire(blocking=False):
            raise TurnConflict("Another assistant turn is running")
        try:
            yield self._answer(workspace, provider, turn_id, prompt, changed)
        finally:
            self.lock.release()

    def _answer(self, workspace, provider, turn_id, prompt, changed):
        events = self.store.history(workspace)["events"]
        rows = [event for event in events if event["kind"] == "message"]
        prefix = f"message:{turn_id}:"
        request = next((row for row in rows if row["id"].startswith(prefix) and row["role"] == "user"), None)
        user_id = f"{turn_id}:{provider}:user"
        answer_id = f"{turn_id}:{provider}:assistant"
        provider_rows = [row for row in rows if _message_provider(row) == provider]
        if request is not None:
            if request["id"] != f"message:{user_id}" or request["text"] != prompt:
                raise TurnConflict("This turn already binds another request")
            answer = next((row for row in rows if row["id"] == f"message:{answer_id}"), None)
            if answer is not None:
                return iter([answer["text"]])
            if provider_rows[-1] != request:
                raise TurnConflict("The incomplete turn has been superseded")
        else:
            request = self.store.add_message(workspace, message_id=user_id, role="user", text=prompt)
            provider_rows.append(request)
            changed()
        messages = [{"role": row["role"], "content": row["text"]} for row in provider_rows[-32:]]
        return self._stream(workspace, provider, answer_id, messages, changed)

    def _stream(self, workspace, provider, answer_id, messages, changed):
        fragments = []
        size = 0
        for delta in self.providers[provider].stream(messages):
            size += len(delta)
            if size > 4 * TEXT_LIMIT:
                raise ChatError("Assistant reply exceeds the history limit per turn")
            fragments.append(delta)
            yield delta
        text = "".join(fragments)
        if not text.strip():
            raise ChatError("Local model returned no text")
        self.store.add_message(workspace, message_id=answer_id, role="assistant", text=text)
        changed()


def configured_providers(path):
    path = Path(path).resolve(strict=True)
    config = json.loads(read_stable_bytes(path, limit=64 * 1024).decode("utf-8-sig"))
    if (not isinstance(config, dict) or config.keys() != {"project", "providers"}
            or not isinstance(config["project"], str) or not config["project"].strip()
            or not isinstance(config["providers"], list) or not config["providers"]):
        raise ValueError("Assistant config requires a project and local providers")
    root = (path.parent / config["project"]).resolve(strict=True)
    providers = {}
    required = {"id", "label", "origin", "model"}
    for row in config["providers"]:
        if (not isinstance(row, dict) or not required <= row.keys() <= required | {"token_env"}
                or any(not isinstance(value, str) for value in row.values())
                or not PROVIDER_ID.fullmatch(row["id"]) or row["id"] in providers):
            raise ValueError("Invalid or duplicate assistant provider")
        token = os.environ.get(row["token_env"]) if "token_env" in row else None
        if "token_env" in row and not token:
            raise ValueError("Assistant provider credential is missing")
        providers[row["id"]] = LocalChatProvider(row["label"], row["origin"], row["model"], token)
    return root, providers


def configured_assistant(path, workspaces):
    root, providers = configured_providers(path)
    workspace = next((ws for ws in workspaces.values() if ws.kind == "project" and ws.root == root), None)
    if workspace is None:
        raise ValueError("Assistant project must also be registered with --project")
    return ProjectAssistant(workspace, providers)
