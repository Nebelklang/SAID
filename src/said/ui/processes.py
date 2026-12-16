"""Cooperative admission for a workspace's existing local claim dispatcher."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from threading import Lock

from said.core.jobs import JobLockedError, LOCK_NAME, project_lock, write_receipt

from .workspaces import document, local_path, plain

DIRECTORY = "pipeline/worker-control"
RECEIPT = "state.json"
SCHEMA = "said.ui.worker-control.v1"
MISSING = object()
TRANSITIONS = {
    "idle": ("start", "accepting"),
    "accepting": ("pause", "paused"),
    "paused": ("resume", "accepting"),
}


class ProcessConflict(Exception):
    def __init__(self, status):
        self.status = status


class ProcessReceiptWriteError(OSError):
    pass


class ProcessControl:
    """Share one coordinator directory across the UI and all claim callers.

    The dispatcher owns jobs, lease recovery, renewal and completion. Its
    active_claims callback reads the count of live leases without modifying
    the queue. The coordinator must bind only a dispatcher that honors claim().
    """

    def __init__(self, root, active_claims, *, state_root=None, queue_snapshot=None):
        self.root = plain(Path(root)).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Worker control requires a workspace directory")
        self.state_root = self.root if state_root is None else plain(Path(state_root)).resolve(strict=True)
        if not self.state_root.is_dir():
            raise ValueError("Worker control requires a state directory")
        self.active_claims = active_claims
        self.queue_snapshot = queue_snapshot
        # A Windows reader can hold the destination open against os.replace.
        self._receipt_lock = Lock()

    @contextmanager
    def _locked(self, stage):
        directory = local_path(self.state_root, DIRECTORY)
        for name in (LOCK_NAME, ".said-project.guard"):
            local_path(self.state_root, Path(DIRECTORY) / name)
        with project_lock(directory, stage):
            yield

    def _state(self):
        with self._receipt_lock:
            receipt = document(self.state_root, Path(DIRECTORY) / RECEIPT, MISSING)
        if receipt is MISSING:
            return "idle", 0
        if (not isinstance(receipt, dict) or receipt.get("schema") != SCHEMA
                or receipt.get("mode") not in ("accepting", "paused")
                or type(receipt.get("revision")) is not int or receipt["revision"] < 1):
            raise ValueError("Invalid worker control receipt")
        return receipt["mode"], receipt["revision"]

    def _status(self, mode, revision, *, queue=None):
        active = self.active_claims() if queue is None else queue["active_claims"]
        if type(active) is not int or active < 0:
            raise ValueError("Invalid active claim count")
        status = {"state": "draining" if mode == "paused" and active else mode,
                  "revision": revision, "action": TRANSITIONS[mode][0], "active_claims": active}
        if queue is not None:
            status["queue"] = {key: value for key, value in queue.items() if key != "active_claims"}
        return status

    def status(self, *, include_queue=False):
        state = self._state()
        for _ in range(2):
            queue = self.queue_snapshot() if include_queue and self.queue_snapshot is not None else None
            status = self._status(*state, queue=queue)
            current = self._state()
            if current == state:
                return status
            # A transition can commit while active_claims reads the queue.
            state = current
        raise JobLockedError("Worker control changed while reading status")

    def transition(self, action, revision):
        if action not in ("start", "pause", "resume") or type(revision) is not int or revision < 0:
            raise ValueError("Invalid worker control command")
        with self._locked("worker control"):
            mode, current = self._state()
            allowed, next_mode = TRANSITIONS[mode]
            if action != allowed or revision != current:
                raise ProcessConflict(self._status(mode, current))
            status = self._status(next_mode, current + 1)
            path = local_path(self.state_root, Path(DIRECTORY) / RECEIPT)
            try:
                with self._receipt_lock:
                    write_receipt(path, {"schema": SCHEMA, "mode": next_mode, "revision": status["revision"]})
            except OSError as exc:
                raise ProcessReceiptWriteError("Worker control receipt could not be saved") from exc
            return status

    def claim(self, reserve, /, *args, **kwargs):
        """Run the existing atomic reservation or return None for closed admission."""
        if self._state()[0] != "accepting":
            return None
        with self._locked("worker claim"):
            if self._state()[0] != "accepting":
                return None
            return reserve(*args, **kwargs)
