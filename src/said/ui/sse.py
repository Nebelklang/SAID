"""One watcher, bounded replay, and authenticated event-stream fan-out."""
from __future__ import annotations

from collections import Counter, deque
from threading import Condition, Event, Thread
from time import monotonic

from said.core.provenance import now

from . import progress
from .workspaces import local_path


class Events:
    def __init__(self, workspaces, *, gpu_status_provider=None, model_status_provider=None):
        self.workspaces = workspaces
        self.gpu_status_provider = gpu_status_provider
        self.model_status_provider = model_status_provider
        self.condition = Condition()
        self.stopped = Event()
        self.clients = Counter()
        self.history = deque(maxlen=128)
        self.sequence = 0
        self.gpu = {"state": "unmeasured"}
        self.worker = Thread(target=self.watch, daemon=True)
        self.worker.start()

    def subscribe(self, workspace, last_id):
        with self.condition:
            if sum(self.clients.values()) >= 16:
                return None
            self.clients[workspace] += 1
            self.condition.notify_all()
            return min(last_id, self.sequence) if last_id is not None else self.sequence

    def unsubscribe(self, workspace):
        with self.condition:
            self.clients[workspace] -= 1
            if not self.clients[workspace]:
                del self.clients[workspace]

    def publish(self, workspace, event, channel="filesystem"):
        with self.condition:
            self.sequence += 1
            self.history.append((self.sequence, workspace, event, now(), channel))
            self.condition.notify_all()

    def following(self, workspace, cursor):
        with self.condition:
            self.condition.wait_for(lambda: self.sequence > cursor or self.stopped.is_set(), timeout=12)
            if self.history and cursor < self.history[0][0] - 1:
                return self.sequence, [(self.sequence, "reset")]
            return self.sequence, [(seq, kind) for seq, owner, kind, _, _ in self.history
                                   if seq > cursor and owner in (None, workspace)]

    def activity(self, workspace):
        with self.condition:
            return [{"id": seq, "event": kind, "at": at, "channel": channel}
                    for seq, owner, kind, at, channel in reversed(self.history)
                    if owner == workspace][:20]

    def close(self):
        self.stopped.set()
        with self.condition:
            self.condition.notify_all()
        self.worker.join(timeout=2)

    def watch(self):
        previous = {}
        native = {}
        next_gpu = 0
        models = None
        while not self.stopped.is_set():
            with self.condition:
                self.condition.wait_for(lambda: bool(self.clients) or self.stopped.is_set())
                active = set(self.clients) - {"capabilities"}
            for key in active:
                ws = self.workspaces[key]
                paths = progress.watched(ws)
                if ws.review:
                    paths["inbox.updated"].update(ws.review.take_evidence_paths)
                current = {event: {path: self.stamp(ws, path) for path in names}
                           for event, names in paths.items()}
                if not ws.review:
                    receipts = current["receipt.changed"]
                    receipts.update(self._native_receipt_stamps(ws, native.setdefault(key, {}), receipts[progress.PIPELINE]))
                for event, signature in current.items():
                    if key not in previous or previous[key].get(event) != signature:
                        self.publish(key, event)
                previous[key] = current
            if active and self.gpu_status_provider is not None and monotonic() >= next_gpu:
                next_gpu = monotonic() + 5
                status = self.gpu_status_provider()
                if status != self.gpu:
                    self.gpu = status
                    self.publish(None, "gpu.status")
            if active and self.model_status_provider is not None:
                status = self.model_status_provider()
                if status != models:
                    models = status
                    self.publish(None, "model.status")
            self.stopped.wait(0.5)

    def _native_receipt_stamps(self, ws, cached, status_stamp):
        if not cached or status_stamp != cached["status_stamp"]:
            row = progress.native_pack_watch_row(ws)
            cached.clear()
            cached.update(status_stamp=status_stamp, row=row,
                          receipt=progress.native_pack_receipt(row) if row is not None else None)
        receipt = cached["receipt"]
        if receipt is None:
            return {}
        receipt_stamp = self.stamp(ws, receipt)
        if "receipt_stamp" not in cached or receipt_stamp != cached["receipt_stamp"]:
            try:
                target = progress.native_pack_target(ws, cached["row"], receipt) if receipt_stamp else None
            except OSError:
                cached.pop("receipt_stamp", None)
                cached["target"] = None
            else:
                cached.update(receipt_stamp=receipt_stamp, target=target)
        target = cached["target"]
        stamps = {receipt: receipt_stamp}
        if target is not None:
            stamps[target] = self.stamp(ws, target)
        return stamps

    @staticmethod
    def stamp(ws, relative):
        try:
            info = local_path(ws.root, relative).stat()
            return info.st_mtime_ns, info.st_size, info.st_ino
        except (OSError, ValueError):
            return None
