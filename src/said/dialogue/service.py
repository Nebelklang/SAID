"""Verify references and keep recovered text in a private local cache."""
from __future__ import annotations

from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3

from said.core.project import canonical_locale
from said.core.provenance import hash_file, hash_json

from .catalogue import asset_path, fingerprint, require
from .readers import SourceText

CACHE_ID = 0x53414944
MAX_ERRORS = 100


def default_cache_path():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif os.sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = Path(os.environ.get("XDG_DATA_HOME", ""))
        base = xdg if xdg.is_absolute() else Path.home() / ".local" / "share"
    return base / "said" / "dialogue" / "text-v1.sqlite3"


class Cache:
    def __init__(self, path, *, readonly=False):
        if str(path) != ":memory:":
            path = Path(path).resolve()
            if readonly and path.exists():
                self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            elif readonly:
                self.db = sqlite3.connect(":memory:")
                readonly = False
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Restrict freshly created files on POSIX. Windows inherits the user directory ACL.
                mode = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                try:
                    os.close(os.open(path, mode, 0o600))
                except FileExistsError:
                    pass
                self.db = sqlite3.connect(path)
        else:
            self.db = sqlite3.connect(path)
            readonly = False
        try:
            self.db.execute("PRAGMA temp_store=MEMORY")
            with self.db:
                self.db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
                application_id = self.db.execute("PRAGMA application_id").fetchone()[0]
                current = self.db.execute("PRAGMA user_version").fetchone()[0]
                tables = self.db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
                if application_id == CACHE_ID:
                    require(current == 1, "Unsupported dialogue cache version")
                elif not readonly and (application_id, current, tables) == (0, 0, 0):
                    self.db.execute("""
                        CREATE TABLE reference_text (
                            identity TEXT NOT NULL, version TEXT NOT NULL, text TEXT NOT NULL,
                            PRIMARY KEY (identity, version)
                        ) WITHOUT ROWID
                    """)
                    self.db.execute("""
                        CREATE TABLE asr_text (
                            identity TEXT PRIMARY KEY, text TEXT NOT NULL, digest TEXT NOT NULL
                        ) WITHOUT ROWID
                    """)
                    self.db.execute(f"PRAGMA application_id = {CACHE_ID}")
                    self.db.execute("PRAGMA user_version = 1")
                else:
                    raise ValueError("File is not a SAID dialogue cache")
        except BaseException:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    @staticmethod
    def _binding(work, locale, ref):
        key = ref["key"] if "key" in ref else ["kh", ref["kh"]]
        location = hash_json([work, locale, ref["table"], ref.get("namespace", ""), key])
        facts = [ref[k] for k in ("sha256", "chars", "words")] + [ref.get("duration_ms")]
        if "source_window" in ref:
            facts.append(ref["source_window"])
        version = hash_json(facts)
        return location, version

    def reference(self, work, locale, ref):
        location, version = self._binding(work, locale, ref)
        row = self.db.execute("SELECT text FROM reference_text WHERE identity=? AND version=?",
                              (location, version)).fetchone()
        if row is not None:
            return row[0], None
        old = self.db.execute("SELECT 1 FROM reference_text WHERE identity=? LIMIT 1", (location,)).fetchone()
        return None, "version_mismatch" if old else "missing_cache"

    def store_reference(self, work, locale, ref, text):
        self.db.execute("INSERT OR REPLACE INTO reference_text(identity,version,text) VALUES (?,?,?)",
                        (*self._binding(work, locale, ref), text))

    def asr(self, job):
        row = self.db.execute("SELECT text,digest FROM asr_text WHERE identity=?", (job.identity,)).fetchone()
        return row[0] if row and fingerprint(row[0])["sha256"] == row[1] else None

    def store_asr(self, job, text):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO asr_text VALUES (?,?,?)",
                            (job.identity, text, fingerprint(text)["sha256"]))


    def create_spoken_reference_tables(self):
        with self.db:
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS spoken_result (
                    identity TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL
                ) WITHOUT ROWID
            """)
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS spoken_reference (
                    cue TEXT PRIMARY KEY, identity TEXT NOT NULL, source TEXT NOT NULL
                ) WITHOUT ROWID
            """)

    def spoken_result(self, identity):
        row = self.db.execute("SELECT payload,digest FROM spoken_result WHERE identity=?", (identity,)).fetchone()
        if row is not None:
            value = json.loads(row[0])
            require(hash_json(value) == row[1], "Private spoken-result cache digest mismatch")
            return value
        return None

    def store_spoken_result(self, identity, value):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO spoken_result VALUES (?,?,?)",
                            (identity, json.dumps(value, ensure_ascii=False), hash_json(value)))

    def link_spoken_result(self, cue, identity, source):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO spoken_reference VALUES (?,?,?)",
                            (cue, identity, json.dumps(source, ensure_ascii=False)))

    def spoken_reference(self, cue):
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='spoken_reference'"
        ).fetchone() is None:
            return None
        row = self.db.execute("SELECT identity,source FROM spoken_reference WHERE cue=?", (cue,)).fetchone()
        if row is None:
            return None
        result = self.spoken_result(row[0])
        require(result is not None, "Private spoken-reference result is missing")
        return {"source": json.loads(row[1]), **result}


class Result:
    def __init__(self):
        self.errors = []
        self.counts = Counter()

    def error(self, code, **location):
        self.counts["error_count"] += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append({"code": code, **location})

    def output(self, **fields):
        return {**fields, **self.counts, "ok": not self.counts["error_count"], "errors": self.errors}


def _locales(dialogue, selected):
    declared = dialogue.manifest["locales"]
    locales = {canonical_locale(locale) for locale in selected} if selected else set(declared)
    require(locales <= set(declared), "Locale is not present in the language matrix")
    return locales


def _references(dialogue, locales):
    for line in dialogue.lines.values():
        for locale, language in line["languages"].items():
            if locale in locales:
                for ref in language.get("texts", []):
                    yield line["id"], locale, ref


def _match(text, ref):
    return all(value == ref[field] for field, value in fingerprint(text).items())


def reference_issue(entry, ref):
    """Check a reader result against the existing text and native timing pins."""
    if not _match(entry.value, ref):
        return "text_mismatch"
    window = ref.get("source_window")
    if (entry.duration_ms is not None and ref.get("duration_ms", entry.duration_ms) != entry.duration_ms
            or window is not None and entry.window != (window["start_ms"], window["end_ms"])):
        return "timing_mismatch"
    return None


def _check(dialogue, cache, source, locales, *, extract, progress=None):
    selected = _locales(dialogue, locales)
    references = list(_references(dialogue, selected))
    if progress is not None:
        progress.start(len(references))
    result = Result()
    work = dialogue.manifest["work"]
    # Physical installation is inferred per locale and authority category. A missing
    # table inside an installed locale is an error, while optional locale files can be absent.
    locations = {(locale, ref["table"]) for _, locale, ref in references}
    installed = {(locale, dialogue.tables[table]["format"] == "private")
                 for locale, table in locations
                 if hasattr(source, "exists") and source.exists(locale, dialogue.tables[table])}
    with cache.db:
        for checked, (line, locale, ref) in enumerate(references):
            if progress is not None:
                progress.advance(checked)
            location = {"line": line, "locale": locale, "ref": ref["id"]}
            if source is not None:
                table = dialogue.tables[ref["table"]]
                if not locales and hasattr(source, "exists") and (locale, table["format"] == "private") not in installed:
                    result.counts["not_installed"] += 1
                    continue
                try:
                    entry = source(locale, ref)
                    if isinstance(entry, str):
                        entry = SourceText(entry)
                    if entry is None:
                        result.error("missing_source", **location)
                        continue
                    if issue := reference_issue(entry, ref):
                        result.error(issue, **location)
                        continue
                except (ValueError, OSError, KeyError, TypeError):
                    result.error("source_unreadable", **location)
                    continue
                if extract:
                    cache.store_reference(work, locale, ref, entry.value)
            else:
                value, code = cache.reference(work, locale, ref)
                if code or not _match(value, ref):
                    result.error(code or "text_mismatch", **location)
                    continue
            result.counts["verified"] += 1
    if references and result.counts["not_installed"] == len(references):
        result.error("no_sources_installed")
    states = Counter(dialogue.text_states(line).get(locale, "unknown")
                     for line in dialogue.lines.values() for locale in selected)
    return result.output(work=work, build=dialogue.manifest["build"], revision=dialogue.manifest["revision"],
                         expected=len(references), verified=result.counts["verified"],
                         not_installed=result.counts["not_installed"], text_states=dict(sorted(states.items())))


def extract(dialogue, cache, source, locales=()):
    require(source is not None, "An installation root or private text pack is required")
    return _check(dialogue, cache, source, locales, extract=True)


def verify(dialogue, cache, source=None, locales=(), *, audio_root=None, progress=None):
    with progress.tracking() if progress is not None else nullcontext():
        text = _check(dialogue, cache, source, locales, extract=False, progress=progress)
        if progress is not None:
            progress.complete(text["ok"])
    if audio_root is None:
        return text
    audio = _verify_audio(dialogue, audio_root, _locales(dialogue, locales))
    return {**text, "ok": text["ok"] and audio["ok"], "audio": audio}


def _verify_audio(dialogue, root, locales):
    result = Result()
    digests = {}
    seen = set()
    for line in dialogue.lines.values():
        for locale, language in line["languages"].items():
            if locale not in locales:
                continue
            for ref in language.get("audio", []):
                pattern = dialogue.audio_patterns[ref["pattern"]]["pattern"]
                location = {"line": line["id"], "locale": locale, "take": ref["id"]}
                try:
                    path = asset_path(root, pattern, locale, ref["key"])
                    binding = (path, ref["sha256"])
                    if binding in seen:
                        continue
                    seen.add(binding)
                    if path not in digests:
                        digests[path] = hash_file(path)
                    if digests[path] != ref["sha256"]:
                        result.error("audio_version_mismatch", **location)
                    else:
                        result.counts["verified"] += 1
                except (ValueError, OSError):
                    result.error("audio_unreadable", **location)
    return result.output(verified=result.counts["verified"])


@dataclass(frozen=True)
class AsrJob:
    work: str
    line: str
    locale: str
    reference: dict
    pattern: str
    speakers: tuple[str, ...]
    occurrence_ids: tuple[str, ...]
    expected_text_sha256: str | None = None

    @property
    def identity(self):
        bounds = self.reference.get("speech")
        if "speech_samples" in self.reference:
            bounds = ["native_samples", self.reference["speech_samples"]]
        return hash_json([self.work, self.line, self.locale, self.reference["sha256"],
                          self.reference.get("clip"), bounds, self.speakers])


def _eligible_jobs(dialogue, locales, result, *, reference_audio=False):
    for line in dialogue.lines.values():
        states = dialogue.text_states(line)
        if line["kind"] == "nonverbal":
            continue
        if not reference_audio and (set(states.values()) != {"absent"} or set(states) != set(dialogue.manifest["locales"])):
            continue
        for locale, entry in line["languages"].items():
            if locale not in locales:
                continue
            audio = {row["id"]: row for row in entry.get("audio", [])}
            primary = [row for row in audio.values() if not row.get("alternate", False)]
            if not audio:
                continue
            uses = {}
            missing = False
            for occurrence in line["occurrences"]:
                take = occurrence.get("take", {}).get(locale)
                ref = audio[take] if take else primary[0] if len(primary) == 1 else None
                has_window = ref is not None and ("speech" in ref or (reference_audio and "speech_samples" in ref))
                if not has_window or (not reference_audio and not occurrence.get("speaker")):
                    missing = True
                    continue
                uses.setdefault(ref["id"], []).append(occurrence)
            if missing:
                result.error("missing_asr_binding", line=line["id"], locale=locale)
            for take, occurrences in uses.items():
                ref = audio[take]
                speakers = tuple(sorted({dialogue.resolved[row["speaker"]] for row in occurrences if row.get("speaker")}))
                if not reference_audio and len(speakers) != 1:
                    result.error("ambiguous_asr_speaker", line=line["id"], locale=locale, take=take)
                    continue
                yield AsrJob(dialogue.manifest["work"], line["id"], locale, ref,
                             dialogue.audio_patterns[ref["pattern"]]["pattern"], speakers,
                             tuple(row["id"] for row in occurrences),
                             entry.get("asr", {}).get("norm_sha256"))


def transcribe(dialogue, cache, engine, locales=()):
    if isinstance(engine, ConfiguredSpeech):
        from . import cascade, takes
        engine.engine = cascade.recognizer()
        cache.create_spoken_reference_tables()
        with engine.engine.resident():
            return _transcribe(dialogue, cache, engine, locales, takes.binding(dialogue))
    return _transcribe(dialogue, cache, engine, locales)


def _transcribe(dialogue, cache, engine, locales, binding=None):
    result = Result()
    for job in _eligible_jobs(dialogue, _locales(dialogue, locales), result):
        location = {"line": job.line, "locale": job.locale, "take": job.reference["id"]}
        try:
            existing = cache.asr(job)
            if binding is not None:
                row, cached = engine.observe(cache, job, binding)
                text = row["text"]
                if row.get("review_required"):
                    result.counts["review_required"] += 1
            else:
                cached = existing is not None
                text = existing if cached else engine(job)
            if not isinstance(text, str) or not text.strip():
                result.error("no_speech", **location)
                continue
            if existing != text:
                cache.store_asr(job, text)
            result.counts["cached" if cached else "generated"] += 1
        except (ValueError, RuntimeError, OSError, ImportError) as error:
            result.error(getattr(error, "kind", "asr_unavailable"), **location)
            continue
        if job.expected_text_sha256:
            if _asr_verified(job, text):
                result.counts["asr_verified"] += 1
            else:
                result.error("asr_drift", **location)
    return result.output(generated=result.counts["generated"], cached=result.counts["cached"],
                         asr_verified=result.counts["asr_verified"])


def _asr_verified(job, text):
    return job.expected_text_sha256 == fingerprint(text)["sha256"]


class AudioMismatch(ValueError):
    kind = "audio_version_mismatch"


class MissingAsr(ValueError):
    kind = "asr_requires_audio_root_and_model"


class ConfiguredSpeech:
    def __init__(self, audio_root):
        self.root = audio_root
        self.verified = {}

    def observe(self, cache, job, binding):
        from .spoken_reference import cue_key, observe, wav_window
        path = asset_path(self.root, job.pattern, job.locale, job.reference["key"])
        return observe(cache, self.engine, job, wav_window(path, job, self.verified), cue_key(binding, job))


def local_asr(audio_root, model):
    engine = None
    verified = {}
    if model is None and audio_root is not None:
        from ..core.model_setup import configured_faster_whisper_directory, configured_parakeet
        if configured_parakeet():
            return ConfiguredSpeech(audio_root)
        model = configured_faster_whisper_directory()

    def run(job):
        nonlocal engine
        if audio_root is None or model is None:
            raise MissingAsr()
        ref = job.reference
        path = asset_path(audio_root, job.pattern, job.locale, ref["key"])
        from .asr_backend import LocalFasterWhisper
        from .asr_backend import regular_file_generation, verified_source_hash

        fingerprint_args = {"reference": path.name, "purpose": "dialogue audio"}
        generation = regular_file_generation(path, **fingerprint_args)
        if verified_source_hash(path, verified).lower() != ref["sha256"]:
            raise AudioMismatch()
        if engine is None:
            engine = LocalFasterWhisper(model, device="cpu", compute_type="int8")
        offset = ref.get("clip", {}).get("start_ms", 0)
        start = (offset + ref["speech"]["start_ms"]) / 1000
        end = (offset + ref["speech"]["end_ms"]) / 1000
        spans = engine.transcribe_window(path, job.locale.split("-")[0], start=start, end=end)
        if (verified_source_hash(path, verified).lower() != ref["sha256"]
                or regular_file_generation(path, **fingerprint_args) != generation):
            raise AudioMismatch()
        return " ".join(span.text.strip() for span in spans)

    return run


def show(dialogue, cache, line, *, include_text=False, locales=()):
    row = dialogue.lines[line]
    if not include_text:
        return row
    work = dialogue.manifest["work"]
    recovered = []
    selected = _locales(dialogue, locales)
    for locale, entry in row["languages"].items():
        if locale in selected:
            for ref in entry.get("texts", []):
                text, _ = cache.reference(work, locale, ref)
                if text is not None and _match(text, ref):
                    recovered.append({"locale": locale, "ref": ref["id"],
                                      "source": dialogue.tables[ref["table"]]["authority"], "text": text})
    for job in _eligible_jobs_for_line(dialogue, row, selected):
        if (text := cache.asr(job)) is not None:
            recovered.append({"locale": job.locale, "take": job.reference["id"],
                              "source": "asr_verified" if _asr_verified(job, text) else "asr_candidate", "text": text})
    return {"line": row, "local_text": recovered}


def _eligible_jobs_for_line(dialogue, row, locales, *, reference_audio=False):
    from dataclasses import replace
    scoped = replace(dialogue, lines={row["id"]: row})
    return _eligible_jobs(scoped, locales, Result(), reference_audio=reference_audio)
