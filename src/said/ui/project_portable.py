"""Offline text snapshots for private, quiescent BrowserProjects directories.

Trust the expected SHA-256 separately. A checksum supplied by an untrusted
sender is not authentication. Never import from an untrusted writer.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import hmac
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
from types import SimpleNamespace
import uuid
import zlib

from .locales import review_strings

_MAGIC = b"SAID-TEXT-1\n"
_MAX = 8 * 1024 * 1024
_FILE = 2 * 1024 * 1024
_PLANS = 64
_SCHEMA = "said.ui.portable-text.v1"
_START = "said.ui.start.v1"
_SELECTION = {"medium", "game", "work", "edition", "season", "episode", "evidence"}
# Fail closed on ambiguous path-like user text. Never rewrite translations.
_PATH = re.compile(r"(?i)(?:[a-z]:[\\/]|\\|(?:^|[\s=:('\"<\[])\/|file:|data:)")
# _PATH already rejects ":/". Searching for an arbitrary scheme prefix
# here would repeatedly scan the rest of long words with no separator.
_LINK = re.compile(r"(?i)(?:(?:^|/)\.\.?/|(?:%2f|%5c|%2e%2e))")
_BLOB = re.compile(r"[A-Za-z0-9+/_=-]{512}")


def _verify_restored(folder, job, bible):
    # Only on a new, unpublished copy. Reuse SAID's own freshness rules.
    with job.lock(folder, "portable-verify", write_status=False):
        report = job.check(folder)
        _require(report["source_fresh"] and report["ok"])
        consumed = job.context_consumptions(folder)
        if consumed:
            bible.require_current_context_locked(folder, consumed, text_checks=report["checks"])


def _contracts():
    from said.core import bible
    from said.core.jobs import _kernel_lock, write_receipt
    from said.core.project import canonical_locale
    from said.project.sources import _WINDOWS_LOCAL_DRIVES, _windows_drive_type
    from said.text import job
    from said.text.migration import PATHS, SCHEMAS
    from . import project_plan
    from .project_create import _project_dir

    return SimpleNamespace(
        bible=bible, verify=lambda folder: _verify_restored(folder, job, bible),
        profiles=job.PROFILES, project_dir=_project_dir, guard=job.LOCK_GUARD, kernel_lock=_kernel_lock,
        paths={**PATHS, "bible": bible.STATE, "queries": bible.QUERIES},
        schemas={**SCHEMAS, "bible": bible.SCHEMA, "plan": project_plan.SCHEMA},
        locale=canonical_locale, create=job.create_job, fingerprint=job._inventory_fingerprint,
        plan=project_plan.validate, write=write_receipt,
        local=lambda anchor: _windows_drive_type(anchor) in _WINDOWS_LOCAL_DRIVES,
    )


_PROJECT_ERRORS = (ValueError, OSError, KeyError, TypeError, RuntimeError, AttributeError, IndexError)


def _require(ok, reason=None):
    if not ok:
        error = ValueError("Invalid or unsupported portable text project")
        if reason:
            error.portable_reason = reason
        raise error


def _budget(value, maximum, unit):
    if value > maximum:
        error = ValueError("Invalid or unsupported portable text project")
        error.portable_reason = "limit"
        error.portable_limit = {"unit": unit, "observed": value, "maximum": maximum}
        raise error


@contextmanager
def _stage(reason):
    try:
        yield
    except _PROJECT_ERRORS as exc:
        if not hasattr(exc, "portable_reason"):
            exc.portable_reason = reason
        raise


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _pairs(items):
    result = dict(items)
    _require(len(result) == len(items))
    return result


def _complexity(raw):
    return raw.count(",") + raw.count("{") + raw.count("[")


def _json(raw):
    _budget(_complexity(raw), 250000, "json_complexity")
    try:
        return json.loads(raw, object_pairs_hook=_pairs, parse_constant=lambda _: _require(False))
    except (RecursionError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Invalid JSON") from None


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _chunks(payload):
    """Same wire bytes as _encode, with bounded transient storage."""
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    size = complexity = 0
    buf = io.StringIO()
    for piece in encoder.iterencode(payload):
        buf.write(piece)
        if buf.tell() >= 32768:
            text = buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
            data = text.encode()
            size += len(data)
            complexity += _complexity(text)
            _budget(size, _MAX, "json_bytes")
            _budget(complexity, 250000, "json_complexity")
            yield data
    text = buf.getvalue()
    data = text.encode()
    _budget(size + len(data), _MAX, "json_bytes")
    _budget(complexity + _complexity(text), 250000, "json_complexity")
    if data:
        yield data


def _safe_text(value, depth=0, *, receipt=False, standalone=True):
    _require(depth <= 40)
    if isinstance(value, dict):
        for key, item in value.items():
            if receipt and isinstance(item, str):
                _require(not re.search(r"(?:^|_)(?:path|filename|directory|uri|url)$", key, re.I), "text")
            _safe_text(key, depth + 1, standalone=standalone)
            _safe_text(item, depth + 1, receipt=receipt, standalone=standalone)
    elif isinstance(value, list):
        for item in value:
            _safe_text(item, depth + 1, receipt=receipt, standalone=standalone)
    elif isinstance(value, str):
        _require(not (_PATH.search(value) or _LINK.search(value) or _BLOB.search(value) or "\0" in value), "text")
        if standalone:
            _require(not re.search(r"(?<![\w.-])/", value), "text")
        value.encode("utf-8")


def _directory(root, api):
    _require(isinstance(root, Path) and root.is_absolute() and root != root.parent
             and not str(root).startswith(("//", "\\\\")), "location")
    if os.name == "nt":
        _require(re.fullmatch("[A-Za-z]:", root.drive) and api.local(root.anchor), "location")
    for part in (*reversed(root.parents), root):
        _require(part.name not in (".", "..") and part.name == part.name.rstrip(" .")
                 and ":" not in part.name, "location")
        st = part.lstat()
        _require(stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 1024, "location")
    return st


def _identity(st):
    _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
             and not getattr(st, "st_file_attributes", 0) & 1024, "location")
    _budget(st.st_size, _FILE, "file_bytes")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


class _Reader:
    def __init__(self, api):
        self.api = api
        self.pins = {}
        self.plans = {}
        self.guards = {}
        self.remaining = _MAX * 4

    def read(self, path, *, optional=False, raw=False, guard_stack=None):
        try:
            _directory(path.parent, self.api)
            pin = _identity(path.lstat())
        except FileNotFoundError:
            if not optional:
                raise
            self.pins[path] = None
            return None
        self.remaining -= pin[2]
        _budget(_MAX * 4 - self.remaining, _MAX * 4, "read_bytes")
        # project_lock initializes guards with a+b. A reader must never
        # create one, so acquire the same nonblocking primitive on rb.
        handle = path.open("rb")
        if guard_stack is not None and hasattr(self.api, "kernel_lock"):
            guard_stack.enter_context(handle)
            _require(_identity(os.fstat(handle.fileno())) == pin)
            self.api.kernel_lock(handle, True)
            guard_stack.callback(self.api.kernel_lock, handle, False)
            self.guards[path] = handle
        with (nullcontext(handle) if path in self.guards else handle) as stream:
            _require(_identity(os.fstat(stream.fileno())) == pin)
            data = stream.read(pin[2] + 1)
            _require(len(data) == pin[2] and _identity(os.fstat(stream.fileno())) == pin)
        self.pins[path] = (pin, _hash(data))
        if guard_stack is not None:
            return None
        value = data.decode("utf-8")
        if raw:
            return value
        obj = _json(value.removeprefix("\ufeff"))
        _require(isinstance(obj, dict))
        return obj

    def verify(self):
        for folder, count in self.plans.items():
            _require(_plan_count(folder, self.api) == count)
        for path, saved in self.pins.items():
            try:
                _directory(path.parent, self.api)
                current = _identity(path.lstat())
            except FileNotFoundError:
                current = None
            if saved is None:
                _require(current is None)
                continue
            pin, digest = saved
            _require(current == pin)
            # Same-size edits with restored mtimes must not silently pass.
            # Never open another handle to read our own Windows byte lock.
            held = self.guards.get(path)
            if held is not None:
                held.seek(0)
            with (nullcontext(held) if held is not None else path.open("rb")) as stream:
                _require(_identity(os.fstat(stream.fileno())) == pin)
                remaining = pin[2]
                check = hashlib.sha256()
                while remaining:
                    block = stream.read(min(65536, remaining))
                    _require(block)
                    check.update(block)
                    remaining -= len(block)
                _require(not stream.read(1) and check.hexdigest() == digest
                         and _identity(os.fstat(stream.fileno())) == pin)


_LOCALE = re.compile(r"[a-z]{2,8}(?:-[a-zA-Z0-9]{1,8})*")


def _locale(value, api):
    _require(isinstance(value, str) and len(value) <= 40 and api.locale(value) == value
             and _LOCALE.fullmatch(value))
    return value


def _source(text, *, standalone=False):
    _require(isinstance(text, str))
    _budget(len(text.encode()), 120 * 1024, "source_bytes")
    source = _json(text.removeprefix("\ufeff"))
    _safe_text(source, standalone=standalone)
    if isinstance(source, dict):
        rows = source.items()
    else:
        _require(isinstance(source, list) and all(isinstance(row, dict) and
                 set(row) == {"id", "text"} for row in source))
        rows = [(row["id"], row["text"]) for row in source]
    _budget(len(rows), 20000, "source_units")
    _require(rows and all(isinstance(k, str) and k and isinstance(v, str) and v.strip()
                          for k, v in rows))
    if isinstance(source, dict):
        return source
    result = dict(rows)
    _require(len(result) == len(rows))
    return result


def _selection(value):
    _require(isinstance(value, dict) and set(value) == _SELECTION and
             all(isinstance(x, str) and x.isprintable() and x.strip() == x and len(x) <= 512
                 for x in value.values()))
    _require(value["medium"] in {"game", "film", "episode", "audiobook"} and 0 < len(value["work"]) <= 160
             and len(value["edition"]) <= 160 and (not value["game"] or value["medium"] == "game"))
    for name in ("season", "episode"):
        _require(not value[name] or (value["medium"] == "episode"
                                    and re.fullmatch("[0-9]{1,4}", value[name])))


def _receipt_size(receipt):
    # The owning write_receipt serializes indented UTF-8 and a final newline.
    # A compact value can be valid on input yet unreadable after expansion.
    size = 1
    for part in json.JSONEncoder(ensure_ascii=False, allow_nan=False, indent=2).iterencode(receipt):
        size += len(part.encode())
        _budget(size, _FILE, "receipt_bytes")
    return size


def _manual_binding(binding, active):
    # resolve_units (the editor) does not append the briefing query ledger.
    # Only a complete manual acceptance can stand without that ledger.
    _require(isinstance(binding, dict) and set(binding) == {
        "bible_revision", "accepted_text_sha256", "bible_content_sha256",
        "decisions_sha256", "manual_review_sha256",
    }, "context")
    _require(type(binding["bible_revision"]) is int and binding["bible_revision"] == active
             and all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
                     for key, value in binding.items() if key != "bible_revision"), "context")


def _manual_context(state, config, entries, api):
    """Check editor-only approvals against the same pinned inputs, without new reads."""
    if "queries" in state or "bible" not in state:
        return
    rows = state["translations"]["translations"]
    pending = [(unit, row) for unit, row in rows.items() if row.get("context_consumptions")]
    if not pending:
        return
    bible = api.bible
    active = state["bible"]["revisions"][-1]
    inventory = {row["id"]: row for row in entries}
    owner = SimpleNamespace(answers=lambda _: state["answers"]["answers"])
    decisions = bible._decisions(owner, None)
    content_hash = bible._digest(active["content"])
    decision_hash = bible._digest(decisions)
    for unit, row in pending:
        binding = row["context_consumptions"][-1]
        _manual_binding(binding, active["revision"])
        _require(binding["bible_content_sha256"] == content_hash
                 and binding["decisions_sha256"] == decision_hash, "context")
        packet = bible._packet(active, config, inventory[unit], inventory, decisions)
        review = bible.ManualReview.for_candidate(packet, row["text"])
        _require(binding["manual_review_sha256"] == review.sha256
                 and not bible._decision_errors(packet, row["text"]), "context")


def _dependencies(states, source, digest, locale, target):
    revisions = states.get("bible", {}).get("revisions", [])
    queries = states.get("queries", {}).get("queries", [])
    if revisions:
        # Workspace.metadata uses the active production, which can legitimately
        # differ from the historical start selection in another language.
        active = revisions[-1]["content"]
        production = active.get("production")
        units = active.get("units", {})
        _require(isinstance(production, dict) and isinstance(production.get("work"), str)
                 and production["work"] and isinstance(units, dict) and units.keys() <= source.keys())
    if "queries" in states:
        _require(revisions)
    for query in queries:
        unit = query.get("unit")
        _require(isinstance(unit, str) and unit in source)
        if "bible_revision" in query:
            revision = query["bible_revision"]
            _require(type(revision) is int and 1 <= revision <= len(revisions))
        if "scope" in query:
            scope = query["scope"]
            _require(isinstance(scope, dict) and scope.get("units") == [unit]
                     and scope.get("source_sha256") == digest and scope.get("source_locale") == locale
                     and scope.get("locales") == [target])
    for row in states["translations"]["translations"].values():
        receipts = row.get("context_consumptions", [])
        _require(isinstance(receipts, list))
        for receipt in receipts:
            _require(isinstance(receipt, dict))
            revision = receipt.get("bible_revision")
            _require(type(revision) is int and 1 <= revision <= len(revisions))
            if "queries" not in states:
                _manual_binding(receipt, revision)
        if receipts:
            if "queries" not in states:
                _require(receipts[-1]["bible_revision"] == len(revisions), "context")
            _require(receipts[-1].get("accepted_text_sha256") == _hash(row["text"].encode()))


class _SourcePathMismatch(ValueError):
    portable_reason = "binding"


def _check_source_binding(source, source_path, digest):
    expected = {"path": str(source_path), "sha256": digest, "format": "json"}
    if source == expected:
        return
    # Diagnose only an otherwise exact binding. Never open, resolve or stat the
    # stored string, even if it looks local. Matching text cannot prove a move.
    saved = source.get("path") if isinstance(source, dict) else None
    if (isinstance(saved, str) and source == {**expected, "path": saved}
            and saved.isprintable() and source_path.is_absolute()):
        windows = isinstance(source_path, PureWindowsPath)
        previous = (PureWindowsPath if windows else PurePosixPath)(saved)
        if (previous.is_absolute() and previous.name == source_path.name
                and previous.parent.name and previous.parent != source_path.parent
                and ".." not in previous.parts and str(previous) == saved
                and not saved.startswith("//")
                and (not windows or (re.fullmatch("[a-zA-Z]:", previous.drive)
                                     and all(":" not in part and part.rstrip(" .") == part
                                             for part in previous.parts[1:])))):
            raise _SourcePathMismatch("Stored source location differs from this project")
    _require(False, "binding")


def _per_version(items, step, operation):
    """Preserve exception types and expose only a bounded position and locale."""
    for position, item in enumerate(items, 1):
        try:
            operation(item)
        except _PROJECT_ERRORS as exc:
            code = item if step in ("read", "verify") else (
                item.get("locale") if isinstance(item, dict) else None)
            details = {"position": position, "step": step}
            if isinstance(code, str) and len(code) <= 40 and _LOCALE.fullmatch(code):
                details["locale"] = code
            if isinstance(exc, _SourcePathMismatch):
                details["binding"] = "source_path"
            exc.portable_language = details
            raise


def _validate(payload, api, *, standalone=True, parsed_source=None):
    _require(isinstance(payload, dict) and set(payload) == {
        "schema", "selection", "source", "source_locale", "versions"} and payload["schema"] == _SCHEMA)
    _selection(payload["selection"])
    _locale(payload["source_locale"], api)
    if standalone:
        # The WebUI checks these bindings separately and owns its HTTP status.
        _require(not payload["selection"]["game"] and not payload["selection"]["evidence"], "bound")
    source = parsed_source if parsed_source is not None else _source(payload["source"], standalone=standalone)
    digest = _hash(payload["source"].encode())
    _safe_text({k: v for k, v in payload.items() if k not in ("source", "versions")},
               receipt=True, standalone=standalone)
    versions = payload["versions"]
    _require(isinstance(versions, list) and versions)
    _budget(len(versions), 32, "languages")
    _budget(len(versions) * len(source), 80000, "unit_language_pairs")
    seen = set()

    def validate(item):
        _safe_text(item, depth=2, receipt=True, standalone=standalone)
        _require(isinstance(item, dict) and set(item) == {"locale", "profile", "state", "plans"})
        target = _locale(item["locale"], api).casefold()
        _require(target not in seen and isinstance(item["profile"], str)
                 and re.fullmatch("[a-zA-Z0-9_.-]{1,80}", item["profile"]))
        if hasattr(api, "profiles"):
            _require(item["profile"] in api.profiles)
        seen.add(target)
        states = item["state"]
        _require(isinstance(states, dict) and {"answers", "translations"} <= set(states)
                 <= {"answers", "translations", "rejected", "bible", "queries"})
        for name, state in states.items():
            _require(isinstance(state, dict) and isinstance(state.get("written_at"), str)
                     and _receipt_size(state) <= _FILE)
            if name != "queries":
                _require(state.get("schema") == api.schemas[name])
        # Translation decisions use approve/rework. Speaker decisions belong
        # to the separate inbox, even when filed under a translation by mistake.
        history = states["translations"].get("review_history")
        if isinstance(history, list):
            for decision in history:
                if isinstance(decision, dict):
                    value = decision.get("value")
                    _require(decision.get("choice") not in ("confirm", "hold", "suggestion")
                             and not (isinstance(value, dict) and "role" in value), "bound")
        translations = states["translations"].get("translations")
        _require(isinstance(translations, dict) and translations.keys() <= source.keys())
        for row in translations.values():
            _require(isinstance(row, dict) and isinstance(row.get("text"), str)
                     and row["text"].strip())
            validation = row.get("validation", {})
            _require(isinstance(validation, dict))
            if "bible" in validation or row.get("context_consumptions"):
                _require("bible" in states, "context")
        for key, field in (("answers", "answers"), ("rejected", "attempts"),
                           ("bible", "revisions"), ("queries", "queries")):
            if key in states:
                records = states[key].get(field)
                _require(isinstance(records, list) and all(isinstance(x, dict) for x in records))
                if key == "bible":
                    _require(records and all(type(x.get("revision")) is int and x["revision"] == i
                                             and isinstance(x.get("content"), dict)
                                             for i, x in enumerate(records, 1)))
        with _stage("context"):
            _dependencies(states, source, digest, payload["source_locale"], item["locale"])
        plans = item["plans"]
        _require(isinstance(plans, list) and len(plans) <= _PLANS)
        for i, plan in enumerate(plans, 1):
            _require(isinstance(plan, dict) and plan.get("schema") == api.schemas["plan"]
                     and type(plan.get("version")) is int and plan["version"] == i
                     and isinstance(plan.get("written_at"), str) and _receipt_size(plan) <= _FILE)
            with _stage("plans"):
                api.plan(plan.get("plan"), medium=payload["selection"]["medium"])

    _per_version(versions, "validate", validate)


def _plan_count(folder, api):
    try:
        _directory(folder, api)
    except FileNotFoundError:
        return 0
    with os.scandir(folder) as entries:
        count = 0
        for entry in entries:
            count += 1
            _budget(count, _PLANS, "plan_versions")
            _require(re.fullmatch(r"[0-9]{8}\.json", entry.name))
    return count


def _plans(root, reader):
    folder = root / "project-plans"
    count = reader.plans[folder] = _plan_count(folder, reader.api)
    return [reader.read(folder / f"{i:08}.json") for i in range(1, count + 1)]


def _snapshot(root, api, start=None, *, locks=None):
    with ExitStack() as local:
        return _collect_snapshot(root, api, start, local if locks is None else locks)


def _check_siblings(root, targets, api):
    # Discovery and the manifest can agree while both omit an existing job.
    # Inspect only immediate locale directories and never open unlisted jobs.
    expected = {"job-" + tag for tag in targets}
    _directory(root, api)
    with os.scandir(root) as entries:
        for entry in entries:
            name = entry.name
            if name in expected or not name.startswith("job-") or not _LOCALE.fullmatch(name[4:]):
                continue
            folder = root / name
            try:
                if stat.S_ISREG(folder.lstat().st_mode):
                    continue
                _directory(folder, api)
                (folder / api.paths["config"]).lstat()
            except FileNotFoundError:
                continue
            _require(False, "manifest")


def _collect_snapshot(root, api, start, locks):
    reader = _Reader(api)
    if start is None:
        with _stage("manifest"):
            start = reader.read(root / "start.json")
    else:
        # Discovery publishes this receipt last. Count it now so a full
        # restored group still fits the next snapshot. The receipt writer
        # adds now() in UTC ISO format with at most six fractional digits.
        size = _receipt_size({"written_at": "0" * 32, **start})
        reader.remaining -= size
        _require(reader.remaining >= 0)
    _require(start.get("schema") == _START and start.get("layout") == "locale-v1"
             and set(start) <= {"schema", "layout", "selection", "target", "targets", "written_at",
                                "import_id", "import_sha256"},
             "bound" if {"external", "disc", "media"} & start.keys() else "manifest")
    targets = start.get("targets", [start.get("target")])
    with _stage("manifest"):
        _require(isinstance(targets, list) and targets and targets[0] == start.get("target"))
        _budget(len(targets), 32, "languages")
        _require(len({_locale(t, api).casefold() for t in targets}) == len(targets))
    if getattr(api, "guard", None):
        def hold(target):
            with _stage("changed"):
                reader.read(root / ("job-" + target) / api.guard, optional=True, guard_stack=locks)
        _per_version(targets, "read", hold)
    source_path = root / "source.json"
    with _stage("source"):
        text = reader.read(source_path, raw=True)
        source = _source(text, standalone=True)
    digest = _hash(text.encode())
    versions = []
    language = None

    def collect(target):
        nonlocal language
        folder = root / ("job-" + target)
        config = reader.read(folder / api.paths["config"])
        _require(set(config) <= {"schema", "written_at", "created_at", "source", "reference",
                                 "source_locale", "target_locale", "profile"}
                 and config.get("schema") == api.schemas["config"] and config.get("reference") is None
                 and config.get("target_locale") == target,
                 "bound" if config.get("reference") is not None else "binding")
        _check_source_binding(config.get("source"), source_path, digest)
        locale = _locale(config.get("source_locale"), api)
        _require(language is None or language == locale, "binding")
        language = locale
        inventory = reader.read(folder / api.paths["inventory"])
        entries = inventory.get("entries")
        _require(inventory.get("schema") == api.schemas["inventory"]
                 and inventory.get("source_sha256") == digest
                 and inventory.get("input_fingerprint") == api.fingerprint(config)
                 and isinstance(entries, list) and len(entries) == len(source)
                 and all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in entries)
                 and {row["id"]: row.get("source") for row in entries} == source, "binding")
        _require(all(row.get("reference") is None for row in entries), "bound")
        questions = reader.read(folder / api.paths["questions"])
        _require(questions.get("schema") == api.schemas["questions"] and questions.get("questions") == [])
        state = {}
        for key in ("answers", "translations", "rejected", "bible", "queries"):
            value = reader.read(folder / api.paths[key], optional=key not in {"answers", "translations"})
            if value is not None:
                state[key] = value
        with _stage("context"):
            _manual_context(state, config, entries, api)
        del inventory, entries
        with _stage("plans"):
            plans = _plans(folder, reader)
        versions.append({"locale": target, "profile": config.get("profile"), "state": state,
                         "plans": plans})

    _per_version(targets, "read", collect)
    payload = {"schema": _SCHEMA, "selection": start.get("selection"), "source": text,
               "source_locale": language, "versions": versions}
    _validate(payload, api, parsed_source=source)
    with _stage("changed"):
        reader.verify()
    # Legacy single-job starts do not claim a complete set of siblings.
    if "targets" in start or "import_sha256" in start:
        with _stage("manifest"):
            _check_siblings(root, targets, api)
    return payload


def backup_problem(exc, *, locale="de"):
    """Build the same guidance from a failed backup without rereading the project."""
    report = {"scope": "saved_text_only", "includes_media": False, "backup_created": False}
    copy = review_strings("portable", locale)
    language = getattr(exc, "portable_language", None)
    fallback = "job" if language else "location" if isinstance(exc, OSError) else "invalid"
    reason = getattr(exc, "portable_reason", fallback)
    limit = getattr(exc, "portable_limit", None)
    if reason not in copy["guidance"] or reason == "limit" and not limit:
        reason = fallback
    report.update(eligible=False, reason=reason)
    if language:
        report["language"] = language
    hint = copy["guidance"][reason]
    if reason == "limit":
        report["limit"] = limit
        unit = limit["unit"]
        suffix = " " + copy["bytes"] if unit.endswith("_bytes") else ""
        hint = " ".join((copy["limits"][unit], copy["maximum"], str(limit["maximum"]) + suffix + ".", hint))
    steps = [(reason, hint)]
    if reason not in ("bound", "changed"):
        steps.append(("recheck", copy["recheck"]))
    return _steps(report, copy, steps)


def _steps(report, copy, steps):
    if report["reason"] != "bound":
        steps.append(("separate", copy["separate"]))
    report["next_steps"] = [{"priority": i, "code": code, "hint": hint}
                            for i, (code, hint) in enumerate(steps, 1)]
    return report


def diagnose_backup(root, *, locale="de"):
    """Report the first current blocker. Does not publish a file or check a restore."""
    try:
        payload = _snapshot(root, _contracts())
        size = _pack(payload)
    except _PROJECT_ERRORS as exc:
        return backup_problem(exc, locale=locale)
    copy = review_strings("portable", locale)
    report = {"scope": "saved_text_only", "includes_media": False, "backup_created": False,
              "eligible": True, "reason": None, "package_bytes": size, "languages": len(payload["versions"])}
    return _steps(report, copy, [("backup", copy["backup"])])


def _pack(payload, write=None):
    """Count exactly the same stream on preflight, without a second output buffer."""
    compressor = zlib.compressobj()
    total = 0

    def emit(chunk):
        nonlocal total
        total += len(chunk)
        _budget(total, _MAX, "compressed_bytes")
        if write is not None:
            write(chunk)

    emit(_MAGIC)
    for chunk in _chunks(payload):
        emit(compressor.compress(chunk))
    emit(compressor.flush())
    return total


def backup(root):
    """Return compressed bytes and a separate integrity pin. No writes."""
    payload = _snapshot(root, _contracts())
    out = io.BytesIO()
    _pack(payload, out.write)
    blob = out.getvalue()
    return blob, _hash(blob)


def _decode(blob, expected, api, *, standalone=False):
    _require(type(blob) is bytes and len(blob) <= _MAX and blob.startswith(_MAGIC)
             and isinstance(expected, str) and re.fullmatch("[0-9a-f]{64}", expected)
             and hmac.compare_digest(_hash(blob), expected))
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(blob[len(_MAGIC):], _MAX + 1)
    except zlib.error:
        raise ValueError("Corrupt portable project") from None
    _require(stream.eof and not stream.unused_data and not stream.unconsumed_tail and len(raw) <= _MAX)
    payload = _json(raw.decode("utf-8"))
    _validate(payload, api, standalone=standalone)
    view = memoryview(raw)
    offset = 0
    for chunk in _chunks(payload):
        _require(view[offset:offset + len(chunk)] == chunk)
        offset += len(chunk)
    _require(offset == len(raw))
    return payload


def inspect_backup(blob, expected):
    payload = _decode(blob, expected, _contracts(), standalone=True)
    return {"selection": payload["selection"], "source_locale": payload["source_locale"],
            "translations": {v["locale"]: len(v["state"]["translations"]["translations"])
                             for v in payload["versions"]}}


class PublicationUncertain(RuntimeError):
    """The final exclusive receipt write failed. Rediscover before retrying."""


class _RestoreRequest:
    """One-use binding created by the authenticated, locked WebUI dispatcher."""

    def __init__(self, projects, pin, operation):
        self.binding = (projects, pin)
        self.operation = operation

    def consume(self, projects, pin):
        _require(self.binding == (projects, pin))
        self.binding = None
        _require(isinstance(self.operation, str) and re.fullmatch("[0-9a-f]{32}", self.operation))
        return self.operation


def _restore_digest(root, operation, pin):
    # Prevent mixing receipts between otherwise identical project groups.
    return _hash(_encode(["said.portable.group.v2", root.name, operation, pin]))


def restore(projects, blob, expected, request_id=None):
    """Create a fresh sibling offline. Only the final start receipt enables discovery."""
    api = _contracts()
    payload = _decode(blob, expected, api, standalone=True)
    if request_id is not None:
        _require(type(request_id) is _RestoreRequest)
        request_id = request_id.consume(projects, expected)
    _directory(projects, api)
    name = (api.project_dir(payload["selection"]) if hasattr(api, "project_dir")
            else "SAID--" + uuid.uuid4().hex)
    _require(re.fullmatch(r"[\w -]{1,48}--[a-f0-9]{32}", name))
    root = projects / name
    root.mkdir(mode=0o700, exist_ok=False)
    identity = _directory(root, api)
    source = root / "source.json"
    data = payload["source"].encode()
    with source.open("xb") as out:
        out.write(data)
    targets = []
    digest = _hash(data)

    def create(item):
        target = item["locale"]
        targets.append(target)
        folder = root / ("job-" + target)
        _require(os.path.samestat(identity, _directory(root, api)))
        args = (folder, source, "json", payload["source_locale"], target)
        options = dict(profile=item["profile"], expected_source_sha256=digest)
        api.create(*args, **options)
        for key, receipt in item["state"].items():
            api.write(folder / api.paths[key], receipt)
        for i, plan in enumerate(item["plans"], 1):
            api.write(folder / f"project-plans/{i:08}.json", plan, create_only=True)
        _require(api.create(*args, **options, existing_only=True))

    _per_version(payload["versions"], "restore", create)
    _require(os.path.samestat(identity, _directory(root, api)))
    start = {"schema": _START, "layout": "locale-v1", "selection": payload["selection"],
             "target": targets[0]}
    if len(targets) > 1:
        start["targets"] = targets
    if request_id is not None:
        start.update(import_id=request_id, import_sha256=_restore_digest(root, request_id, expected))
    if hasattr(api, "verify"):
        def verify(target):
            folder = root / ("job-" + target)
            _directory(folder, api)
            api.verify(folder)
        _per_version(targets, "verify", verify)
    _require(os.path.samestat(identity, _directory(root, api)))
    publishing = False
    try:
        with ExitStack() as locks:
            _require(_snapshot(root, api, start, locks=locks) == payload)
            _require(os.path.samestat(identity, _directory(root, api)))
            publishing = True
            api.write(root / "start.json", start, create_only=True)
            if request_id is not None:
                reader = _Reader(api)
                published = reader.read(root / "start.json")
                _require(isinstance(published.pop("written_at", None), str) and published == start)
                reader.verify()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        # Even releasing a guard can fail after publication. Do not retry
        # the same registered import blindly until discovery has checked it.
        if not publishing or request_id is None:
            raise
        raise PublicationUncertain("Check project discovery before retrying") from exc
    return root
