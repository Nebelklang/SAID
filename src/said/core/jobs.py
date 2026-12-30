"""Atomic receipts and kernel-backed project locks, using only the standard library."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .provenance import now

LOCK_NAME = ".said-project.lock"
LOCK_GUARD = ".said-project.guard"
_locks: dict[str, threading.RLock] = {}
_depth: dict[tuple[str, int, int], int] = {}
_registry = threading.Lock()


class JobLockedError(RuntimeError):
    kind = "locked"


StageError = JobLockedError


def read_json(path: str | Path, default=None):
    path = Path(path)
    if not path.is_file():
        return default
    # NTFS may briefly deny an open while a writer replaces the receipt.
    # Retry only that open, never the writer or a failed JSON validation.
    try:
        raw = _while_shared(lambda: path.read_text(encoding="utf-8-sig"), 0.25)
    except FileNotFoundError:
        # A status receipt may disappear between is_file and open.
        return default
    return json.loads(raw)


def _while_shared(operation, wait):
    deadline = time.monotonic() + wait
    while True:
        try:
            return operation()
        except PermissionError as exc:
            remaining = deadline - time.monotonic()
            if getattr(exc, "winerror", None) not in (5, 32, 33) or remaining <= 0:
                raise
            time.sleep(min(0.01, remaining))


def write_receipt(path, data, payload=None, *, replace_wait=0.0, create_only=False,
                  before_publish=None, full_snapshot=False) -> Path:
    """Merge a receipt and replace it atomically; failed writes preserve the live file.

    Both ``(path, data)`` and ``(project, relative_path, data)`` are supported.
    Callers sharing a project must hold its project lock while updating receipts.
    With full_snapshot, the caller supplies the entire locked document. Skip
    the second read and merge so removed keys stay removed.
    An opt-in replace wait tolerates a short-lived Windows file-sharing conflict.
    With create_only, publish exclusively without reading or merging the destination.
    The optional callback runs after the staged bytes are flushed, before publication.
    """
    if payload is not None:
        path, data = Path(path) / data, payload
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = {} if create_only or full_snapshot else read_json(path, {})
    payload_data = dict(data)
    payload_data.setdefault("written_at", now())
    merged = {**(existing if isinstance(existing, dict) else {}), **payload_data}
    encoded = json.dumps(merged, ensure_ascii=False, indent=None if full_snapshot else 2) + "\n"
    def write(temporary):
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        if before_publish is not None:
            before_publish()

    if create_only:
        return atomic_new(path, write)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    try:
        write(temporary)
        _while_shared(lambda: os.replace(temporary, path), replace_wait)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def exclusive_rename_supported():
    if sys.platform == "linux":
        import ctypes

        return hasattr(ctypes.CDLL(None), "renameat2")
    return os.name == "nt"


def rename_exclusive(source, destination):
    """Move a local file or directory atomically without replacing an existing target."""
    if os.name == "nt":
        source.rename(destination)  # Windows refuses any existing destination.
    elif sys.platform == "linux":
        import ctypes

        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise OSError("no_exclusive_rename")
        # Absolute paths ignore both directory descriptors. RENAME_NOREPLACE = 1.
        if rename(-1, os.fsencode(os.path.abspath(source)), -1, os.fsencode(os.path.abspath(destination)), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    else:
        raise OSError("no_exclusive_rename")


def atomic_new(path, writer) -> Path:
    """Publish a fully written new file exclusively, cleaning failed staging writes."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    try:
        writer(temporary)
        # A hard link publishes complete bytes and fails if the destination exists.
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _process_state(pid: int) -> tuple[bool, float | None]:
    if pid <= 0:
        return True, None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel.GetExitCodeProcess.restype = wintypes.BOOL
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            kernel.GetProcessTimes.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() != 87, None
            try:
                code = wintypes.DWORD()
                if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True, None
                if code.value != 259:
                    return False, None
                times = [wintypes.FILETIME() for _ in range(4)]
                if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
                    return True, None
                ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                return True, ticks / 10_000_000 - 11_644_473_600
            finally:
                kernel.CloseHandle(handle)
        except (OSError, AttributeError):
            return True, None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, None
    except OSError:
        return True, None
    return True, None


def holder_alive(holder: dict) -> bool:
    """Uncertain process identity retains the lock instead of allowing takeover."""
    try:
        alive, started = _process_state(int(holder.get("pid", 0)))
        if not alive:
            return False
        return started is None or holder.get("started") is None or abs(float(holder["started"]) - started) < 1
    except (ValueError, TypeError):
        return True


def _kernel_lock(handle, acquire: bool) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN)


def _local_guard(project):
    key = os.path.normcase(str(project))
    with _registry:
        return key, _locks.setdefault(key, threading.RLock())


@contextmanager
def project_snapshot(project, *, thread_wait):
    """Keep local writes outside one read snapshot. Never create files or own the OS lock."""
    _, lock = _local_guard(Path(project).resolve())
    if not lock.acquire(timeout=max(0.0, thread_wait)):
        raise JobLockedError("Project update in progress")
    try:
        yield
    finally:
        lock.release()


@contextmanager
# A status poll can briefly hold the JSON file even after the job has committed.
# Wait only for receipt replacement/removal, never repeat the protected operation.
def project_lock(project, stage, *, write_status=True, replace_wait=0.25, thread_wait=0.0):
    """Hold one writer per project; crashes release the OS lock automatically.

    The guard inode is permanent to prevent stale-lock takeover races. Metadata
    is separate, so readers can inspect it while the guard byte is locked.
    First publication can take the guard without writing a project status receipt.
    Reentry is allowed only on the owning thread in the owning process.
    A reader may wait briefly for another local thread. The OS guard stays nonblocking.
    """
    project = Path(project).resolve()
    project.mkdir(parents=True, exist_ok=True)
    key, lock = _local_guard(project)
    identity = (key, os.getpid(), threading.get_ident())
    if not lock.acquire(timeout=max(0.0, thread_wait)):
        raise JobLockedError(f"Project is already running: {project}")
    try:
        if _depth.get(identity, 0):
            _depth[identity] += 1
            try:
                yield
            finally:
                _depth[identity] -= 1
            return
        path = project / LOCK_NAME
        with (project / LOCK_GUARD).open("a+b") as guard:
            if guard.seek(0, os.SEEK_END) == 0:
                guard.write(b" ")
                guard.flush()
            try:
                _kernel_lock(guard, True)
            except OSError as exc:
                holder = read_json(path, {})
                raise JobLockedError(f"Project is already running: {project}; holder={holder}") from exc
            _depth[identity] = 1
            reported = False
            try:
                previous = project / ".episode-run.lock"
                if previous.exists():
                    try:
                        holder = read_json(previous)
                    except (OSError, ValueError):
                        holder = None
                    if not isinstance(holder, dict) or holder_alive(holder):
                        raise JobLockedError(f"A legacy project worker may still be running: {previous}")
                if write_status:
                    write_receipt(path, {"pid": os.getpid(), "started": _process_state(os.getpid())[1],
                                         "stage": stage, "since": now()}, replace_wait=replace_wait)
                    reported = True
                yield
            finally:
                _depth.pop(identity, None)
                try:
                    if reported:
                        _while_shared(lambda: path.unlink(missing_ok=True), replace_wait)
                finally:
                    _kernel_lock(guard, False)
    finally:
        lock.release()
