"""Local assistant history for one explicitly registered project workspace."""
import json

from said.core.jobs import LOCK_GUARD, project_lock, write_receipt
from said.core.provenance import now

from .inbox import identifier
from .workspaces import DOCUMENT_LIMIT, Workspace, document, local_path


HISTORY = "assistant/history.json"
SCHEMA = "said.assistant.history.v1"
_MISSING = object()


class AssistantStore:
    """Store private chat without putting message bodies in SSE payloads."""

    def __init__(self, workspace: Workspace):
        if workspace.kind != "project":
            raise ValueError("Assistant history requires a project workspace")
        self.workspace = workspace

    def _require_workspace(self, workspace_id):
        if workspace_id != self.workspace.id:
            raise ValueError("Assistant event belongs to a different workspace")

    def history(self, workspace_id):
        """Read a stable snapshot of the workspace conversation."""
        self._require_workspace(workspace_id)
        receipt = document(self.workspace.root, HISTORY, _MISSING)
        if receipt is _MISSING:
            return {"schema": SCHEMA, "workspace_id": workspace_id, "events": []}
        if (not isinstance(receipt, dict) or receipt.get("schema") != SCHEMA
                or receipt.get("workspace_id") != workspace_id or not isinstance(receipt.get("events"), list)):
            raise ValueError("Invalid assistant history or workspace binding")
        ids = set()
        for sequence, event in enumerate(receipt["events"], 1):
            if (not isinstance(event, dict) or event.get("sequence") != sequence
                    or not isinstance(event.get("id"), str) or event["id"] in ids):
                raise ValueError("Invalid assistant history sequence")
            ids.add(event["id"])
        return receipt

    def add_message(self, workspace_id, *, message_id, role, text):
        """Append a local message or return its exact previously stored event."""
        if role not in ("user", "assistant") or not isinstance(text, str) or not text.strip():
            raise ValueError("An assistant message requires a role and text")
        return self._append(workspace_id, {"id": f"message:{identifier(message_id)}",
                                          "kind": "message", "role": role, "text": text})

    def chat_history(self, workspace_id):
        return [row for row in self.history(workspace_id)["events"] if row.get("kind") == "web_chat"][-100:]

    def chat_turn(self, workspace_id, data):
        if (set(data) != {"provider", "thread", "turn", "question", "answer"}
                or data["provider"] not in ("SAID", "ChatGPT", "Claude", "Gemini")
                or any(not isinstance(data[k], str) or not data[k].strip() or len(data[k]) > 8192
                       for k in ("question", "answer"))):
            raise ValueError("Invalid web chat")
        identifier(data["thread"])
        return self._append(workspace_id, {"id": "web:" + identifier(data["turn"]), "kind": "web_chat", **data})

    def _append(self, workspace_id, event):
        self._require_workspace(workspace_id)
        if self.workspace.read_only:
            raise ValueError("Workspace is read-only")
        root = self.workspace.root
        local_path(root, LOCK_GUARD)
        with project_lock(root, "assistant history", write_status=False):
            receipt = self.history(workspace_id)
            events = receipt["events"]
            for prior in events:
                if prior["id"] == event["id"]:
                    payload = {key: value for key, value in prior.items() if key not in {"sequence", "at"}}
                    if event != payload:
                        raise ValueError("Assistant event ID already binds another payload")
                    return prior
            stored = {**event, "sequence": len(events) + 1, "at": now()}
            updated = {**receipt, "events": [*events, stored], "written_at": stored["at"]}
            if len((json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8")) > DOCUMENT_LIMIT:
                raise ValueError("Assistant history exceeds the project document limit")
            write_receipt(local_path(root, HISTORY), updated)
            return stored
