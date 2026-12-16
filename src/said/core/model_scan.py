"""Explicit, cancellable discovery of local model candidates. Never opens weights."""
import json
import os
import stat
from collections import defaultdict, deque
from pathlib import Path
from threading import Event, Lock, Thread

from .pack_catalog import plain_path

_SKIP = {".git", "$recycle.bin", "system volume information", "windows", "node_modules", "__pycache__"}
_MAX_RESULTS = 256
_MAX_ENTRIES = 12_000_000


def local_roots():
    if os.name != "nt":
        return [str(Path.home())]
    from ctypes import windll

    mask = windll.kernel32.GetLogicalDrives()
    return [root for i in range(26) if mask & (1 << i)
            and windll.kernel32.GetDriveTypeW(root := f"{chr(65+i)}:\\") in (2, 3)]


def marker_status(folder, markers, files=()):
    """Compare local metadata with the preset. Never read weight contents."""
    sizes = {Path(row["filename"]): row["size"] for row in files}
    mismatch = False
    for marker in markers:
        current = folder
        for part in marker.parts[:-1]:
            current /= part
            plain_path(current, directory=True)
        size = plain_path(current / marker.name).st_size
        if not size:
            return "incomplete"
        if marker in sizes and size != sizes[marker]:
            mismatch = True
    if mismatch:
        return "size_mismatch"
    return "sizes_match" if sizes and sizes.keys() == set(markers) else "markers_present"


def whisper_candidate(folder, markers):
    """Require a complete local layout and a Whisper-specific small config."""
    if marker_status(folder, markers) == "incomplete":
        return False
    config = folder / "config.json"
    limit = 128 * 1024
    if plain_path(config).st_size > limit:
        return False
    try:
        with config.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            return False
        meta = json.loads(data)
    except (ValueError, RecursionError):
        return False
    if not isinstance(meta, dict):
        return False
    if "model_type" in meta:
        return meta["model_type"] == "whisper"
    return isinstance(meta.get("alignment_heads"), list) and isinstance(meta.get("suppress_ids"), list)


def _walk(root, stop):
    """Yield a scheduling point even in directories with no candidates."""
    pending = [root]
    while pending and not stop.is_set():
        folder = pending.pop()
        try:
            plain_path(folder, directory=True)
            with os.scandir(folder) as entries:
                yield None, False
                for item in entries:
                    if stop.is_set():
                        return
                    try:
                        if item.is_symlink() or (os.name == "nt" and
                                item.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                            yield None, True
                        elif item.is_dir(follow_symlinks=False):
                            name = item.name.casefold()
                            if name in _SKIP or name.startswith(".said-") or len(pending) >= 50000:
                                yield None, True
                            else:
                                pending.append(Path(item.path))
                                yield None, False
                        else:
                            yield item, False
                    except OSError:
                        yield None, True
        except (OSError, ValueError):
            yield None, True


class ModelScan:
    def __init__(self):
        self.lock = Lock()
        self.stop = Event()
        self.status = self._status("idle")

    @staticmethod
    def _status(state):
        return dict(state=state, roots=local_roots(), results=[], visited=0, skipped=0, truncated=False)

    def describe(self):
        with self.lock:
            return {**self.status, "results": list(self.status["results"])}

    def start(self, roots, drama, textures, asr):
        with self.lock:
            if self.status["state"] == "scanning":
                raise ValueError("model_install_running")
            self.stop.clear()
            self.status = self._status("scanning")
            Thread(target=self._run, args=(roots, drama, textures, asr),
                   daemon=True, name="said-model-scan").start()

    def _run(self, roots, drama, textures, asr):
        state = "failed"
        visited = skipped = 0
        truncated = False
        found = {}
        try:
            names = defaultdict(list)
            texture_files = {pin["id"]: pin.get("files", ()) for pin in textures}
            sizes = defaultdict(list)
            filenames = {}
            for pin in drama:
                sizes[pin["size"]].append(pin["id"])
                filenames[pin["filename"].casefold()] = pin["id"]
            from .model_setup import PARAKEET_FILE
            for key, variant, paths in [("asr", "faster-whisper", asr),
                                        ("parakeet", "parakeet-v3", (PARAKEET_FILE,)),
                                        *((p["id"], p["id"], p["markers"]) for p in textures)]:
                markers = tuple(Path(p) for p in paths)
                if markers and all(m.name and not m.anchor and ".." not in m.parts for m in markers):
                    names[os.path.normcase(markers[0].name)].append((key, variant, markers))
            workers = deque((root, _walk(root, self.stop)) for root in dict.fromkeys(roots))
            while workers and not self.stop.is_set() and not truncated:
                root, stream = workers.popleft()
                for _ in range(512):
                    row = next(stream, None)
                    if row is None:
                        break
                    item, error = row
                    visited += 1
                    skipped += int(error)
                    candidates = names.get(os.path.normcase(item.name), ()) if item else ()
                    if item and item.name.casefold().endswith(".gguf"):
                        try:
                            variants = sizes.get(item.stat(follow_symlinks=False).st_size, ())
                        except OSError:
                            skipped += 1
                            continue
                        # A familiar name on a partial download must not override size.
                        named = filenames.get(item.name.casefold())
                        if named in variants or (named is None and len(variants) == 1):
                            candidates = [*candidates, ("drama3", named or variants[0], (Path(item.name),))]
                    for key, variant, markers in candidates:
                        file = Path(item.path)
                        if Path(*file.relative_to(root).parts[-len(markers[0].parts):]) != markers[0]:
                            continue
                        folder = file.parents[len(markers[0].parts)-1]
                        try:
                            if key == "asr":
                                if not whisper_candidate(folder, markers):
                                    continue
                                status = None
                            else:
                                status = marker_status(folder, markers, texture_files.get(key, ()))
                            if status == "incomplete":
                                continue
                        except (OSError, ValueError):
                            continue
                        path = file if key == "drama3" else folder
                        found[key, path] = dict(model=key, variant=variant, path=str(path))
                        if status in ("sizes_match", "size_mismatch"):
                            found[key, path]["file_status"] = status
                    if len(found) >= _MAX_RESULTS or visited >= _MAX_ENTRIES:
                        truncated = True
                        break
                else:
                    workers.append((root, stream))
                with self.lock:
                    self.status.update(visited=visited, skipped=skipped, results=list(found.values()))
            state = "stopped" if self.stop.is_set() else "complete"
        finally:
            with self.lock:
                self.status.update(state=state, visited=visited, skipped=skipped, truncated=truncated,
                                   results=list(found.values()))
