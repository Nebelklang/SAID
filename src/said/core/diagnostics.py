"""Private local inference events. Never accept payloads, exception text or caller IDs."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
import re
import time
from uuid import uuid4

_KINDS = ("drama3_benchmark", "drama3", "parakeet", "whisper",
          "mod_port", "project_import", "sound_studio", "print", "translate", "ui", "asr_benchmark", "parakeet_benchmark", "ocr_benchmark",
          "external_import", "portable", "chat", "texture", "project_plan", "recordings",
          "text_export", "text_edit", "bible", "game_package", "game_scan", "software_update", "profile_update")
_STEPS = ("measure", "infer", "validate", "save", "analyze", "encode", "interpret", "verify",
          "translate", "ocr", "upscale", "mix", "export", "prepare", "convert", "load", "publish",
          "select", "import", "separate", "generate", "render", "navigate", "review")
_PROBLEMS = ("timeout", "missing", "space", "access", "busy", "invalid", "unsupported", "runtime",
             "transport", "memory", "unhandled", "rejection", "admission", "timeline", "publish",
             "unknown", "conflict", "service", "unavailable", "mismatch", "stuck", "unclear", "slow")
_VIEWS = ("projects", "library", "progress", "print", "texture", "games", "models", "inventory",
          "bible", "inbox", "mod-port", "capabilities", "editor", "studio", "other")



# Error messages may include a second path, escaped JSON or a quoted account.
# Omit the full free-text field when a path is present. Never rewrite project data.
_PRIVATE_PATH = re.compile(
    r"(?i)(?:[a-z]:[/\\]|[/\\]{2}|file:/|[/\\][^\r\n/\\]{1,120}[/\\]"
    r"|(?:^|\s)~/|%(?:userprofile|appdata|localappdata)%|\$env:userprofile)"
)


def public_error(value):
    """Filter an outgoing error tree before serialization, including nested fields."""
    if isinstance(value, dict):
        return {public_error(key): public_error(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [public_error(item) for item in value]
    if not isinstance(value, str):
        return value
    from unicodedata import normalize
    from urllib.parse import unquote
    import html

    probe = normalize("NFKC", value)
    for _ in range(4):
        decoded = html.unescape(unquote(probe))
        decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), decoded)
        if decoded == probe:
            break
        probe = decoded
    else:
        return "[private detail omitted]"
    if _PRIVATE_PATH.search(probe):
        return "[private path omitted]"
    return value


def _problem(exc):
    if isinstance(exc, OSError) and exc.errno == 28:
        return "space"
    for cls, code in ((TimeoutError, "timeout"), (PermissionError, "access"),
                      (FileNotFoundError, "missing"), (MemoryError, "memory"), (OSError, "transport"),
                      ((KeyError, ValueError, TypeError), "invalid"), (RuntimeError, "runtime")):
        if isinstance(exc, cls):
            return code
    return "unknown"

_ID = re.compile("[0-9a-f]{32}")
_JOBS = 100
_STEPS_PER_JOB = 30
_AGE = 7 * 86400
_BYTES = 4 * 1024 * 1024


def enabled():
    return os.getenv("SAID_DIAGNOSTICS", "1").strip().lower() not in ("0", "false", "off", "no")


def _path(write):
    from .pack_catalog import plain_path
    from .packs import store_path

    root = store_path().parent / "diagnostics"
    if ".." in root.parts or not root.is_absolute() or str(root).startswith(("//", "\\\\")):
        raise ValueError("local storage required")
    for directory in (*reversed(root.parents), root):
        try:
            plain_path(directory, directory=True)
        except FileNotFoundError:
            if not write:
                raise
            directory.mkdir(mode=0o700, exist_ok=True)
            plain_path(directory, directory=True)
    path = root / "events-v1.sqlite3"
    try:
        plain_path(path)
    except FileNotFoundError:
        if not write:
            raise
    return path


@contextmanager
def _database(write):
    import sqlite3

    path = _path(write)
    target = path if write else path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(target, timeout=0.05, uri=not write)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if write:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={_BYTES // size}")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, job_id TEXT, kind TEXT, event TEXT, step TEXT,
                at INTEGER, elapsed_ms INTEGER, selections INTEGER, active INTEGER)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_job ON events(job_id, seq)")
            db.execute("""CREATE TABLE IF NOT EXISTS info (
                job_id TEXT PRIMARY KEY, problem TEXT, view TEXT, layers TEXT)""")
        yield db


def _experts(kind, selections, active):
    if (kind in ("drama3", "drama3_benchmark") and type(selections) is int and type(active) is int
            and 0 <= active <= selections < 2**53 and bool(active) == bool(selections)):
        return {"selections": selections, "active": active}
    return None


class _Job:
    def __init__(self, kind):
        self._kind = kind if type(kind) is str and kind in _KINDS else None

    def __enter__(self):
        self._id = None
        self._step = None
        self._counts = None
        self._problem = None
        self._view = None
        self._layers = {}
        self._remaining = _STEPS_PER_JOB
        try:
            if not self._kind or not enabled():
                self._kind = None
                return self
            self._id = uuid4().hex
            self._start = time.monotonic_ns()
        except Exception:
            self._kind = None
        self._emit("start")
        return self

    @property
    def job_id(self):
        return self._id

    def step(self, step):
        if type(step) is str and step in _STEPS:
            self._step = step
            if self._remaining:
                self._remaining -= 1
                self._emit("step")

    def experts(self, *, selections, active):
        """Whole-run counters supplied directly by a measuring adapter only."""
        self._counts = _experts(self._kind, selections, active)

    def observation(self, payload):
        """Atomic series of counts for one declared language pair, not a hardware policy."""
        if self._kind not in ("drama3","drama3_benchmark"):
            return False
        from .expert_stats import measured_layers
        rows = measured_layers(payload)
        if not rows:
            return False
        candidate = {h["layer"]:dict(layer=h["layer"],counts=h["counts"],
                                      language=h["language"],source=payload["source"]) for h in rows}
        if len(json.dumps(list(candidate.values()), separators=(",",":"))) > 16384:
            return False
        self._layers = candidate
        self._counts = None
        if all(r["active"] is not None for r in rows):
            self.experts(selections=sum(r["selections"] for r in rows),
                         active=sum(r["active"] for r in rows))
        return True

    def routing(self, *, counts, total, layer, language=None):
        """One absolute snapshot per layer, supplied by a measuring adapter only."""
        try:
            from .expert_stats import histogram
            if self._kind not in ("drama3", "drama3_benchmark"):
                return False
            h = histogram(counts, total=total, layer=layer, language=language)
            if not h or len(self._layers) >= 128 and layer not in self._layers:
                return False
            reduced = {"layer":layer, "counts":h["counts"], "language":language}
            updated = {**self._layers, layer:reduced}
            if len(json.dumps(list(updated.values()), separators=(",",":"))) > 16384:
                return False
            self._layers = updated
            return True
        except Exception:
            return False

    def failure(self, code, *, view=None):
        self._problem = code if type(code) is str and code in _PROBLEMS else "unknown"
        self._view = view if type(view) is str and view in _VIEWS else None

    def __exit__(self, exc_type, exc, tb):
        if exc_type and not self._problem:
            self.failure(_problem(exc))
        self._emit("error" if self._problem else "end")

    def _emit(self, event):
        if not self._kind:
            return
        try:
            if not enabled():
                return
            elapsed = (time.monotonic_ns() - self._start) // 1_000_000
            at = int(time.time())
            counts = self._counts or {}
            # Each event commits independently, never across an inference call.
            with _database(True) as db:
                db.execute("DELETE FROM events WHERE at < ?", (at - _AGE,))
                db.execute("""INSERT INTO events
                    (job_id,kind,event,step,at,elapsed_ms,selections,active) VALUES (?,?,?,?,?,?,?,?)""",
                           (self._id, self._kind, event, self._step, at, elapsed,
                            counts.get("selections"), counts.get("active")))
                db.execute("""DELETE FROM events WHERE job_id IN (
                    SELECT job_id FROM events GROUP BY job_id ORDER BY MAX(seq) DESC LIMIT -1 OFFSET ?
                )""", (_JOBS,))
                db.execute("DELETE FROM info WHERE job_id NOT IN (SELECT job_id FROM events)")
                if self._problem or self._layers:
                    layers = json.dumps(list(self._layers.values()),separators=(",",":"))
                    db.execute("INSERT OR REPLACE INTO info VALUES (?,?,?,?)",
                               (self._id,self._problem,self._view,layers))
        except Exception:
            # Even a failed import, corrupt file, busy lock or full disk is nonfatal.
            pass


def job(kind):
    """Use one fresh context per invocation. Unknown kinds disable recording."""
    return _Job(kind)


def _event(row):
    job_id, kind, event, step, at, elapsed, selections, active = row
    if (not _ID.fullmatch(job_id) or kind not in _KINDS or event not in ("start", "step", "end", "error")
            or step not in (None, *_STEPS) or type(at) is not int or type(elapsed) is not int or elapsed < 0):
        raise ValueError("invalid event")
    return {"job_id": job_id, "kind": kind, "event": event, "step": step,
            "at": datetime.fromtimestamp(at, timezone.utc).isoformat(), "elapsed_ms": elapsed,
            "experts": _experts(kind, selections, active)}


def _read(field, query, value):
    try:
        if not enabled():
            return {"available": False, field: []}
        with _database(False) as db:
            rows = db.execute("SELECT job_id,kind,event,step,at,elapsed_ms,selections,active FROM events "
                              + query, (int(time.time()) - _AGE, value))
            items = [_event(row) for row in rows]
            if items and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='info'").fetchone():
                last = {row["job_id"]:row for row in items}
                if field=="events":
                    extras = db.execute("SELECT job_id,problem,view,layers FROM info WHERE job_id=?",(value,))
                else:
                    extras = db.execute("SELECT job_id,problem,view,NULL FROM info LIMIT 100")
                for key,problem,view,layers in extras:
                    if key not in last:
                        continue
                    if problem in _PROBLEMS:
                        last[key]["problem"] = problem
                    if view in _VIEWS:
                        last[key]["view"] = view
                    if layers and len(layers)<=16384 and field=="events":
                        from .expert_stats import histogram
                        metrics = []
                        for x in json.loads(layers)[:128]:
                            h = histogram(x["counts"],total=len(x["counts"]),layer=x["layer"],
                                          language=x.get("language"))
                            if h:
                                if type(x.get("source")) is str and re.fullmatch("[a-z]{2}",x["source"]):
                                    h["source"] = x["source"]
                                metrics.append(h)
                        if metrics:
                            last[key]["routing"] = metrics
            return {"available": True, field: items}
    except FileNotFoundError:
        return {"available": True, field: []}
    except Exception:
        return {"available": False, field: []}


def overview(limit=50):
    """Latest durable event per job. Missing terminal event means outcome unknown."""
    limit = min(_JOBS, max(0, limit)) if type(limit) is int else 50
    return _read("jobs", """WHERE seq IN (SELECT MAX(seq) FROM events WHERE at >= ? GROUP BY job_id)
                          ORDER BY seq DESC LIMIT ?""", limit)


def detail(job_id):
    if not enabled():
        return {"available": False, "events": []}
    if type(job_id) is not str or not _ID.fullmatch(job_id):
        return {"available": True, "events": []}
    return _read("events", f"WHERE at >= ? AND job_id = ? ORDER BY seq LIMIT {_STEPS_PER_JOB + 2}", job_id)


def for_export(job_id, *, confirmed=False):
    """The UI confirms a single selected job. Never export the store or raw files."""
    if confirmed is not True:
        return None
    data = detail(job_id)
    return data if data["events"] else None
