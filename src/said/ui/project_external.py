"""Session-bound local folder proposals for the ordinary text-project importer."""
from pathlib import Path
from threading import Lock
from uuid import uuid4
import json
import os
import re
import stat

from said.core.model_setup import _local_path
from said.core.provenance import hash_bytes, hash_json
from said.dialogue.subtitles import PARSERS, parse_cues
from said.review.files import _identity, read_stable_bytes
from said.text.job import _parse_source
from .project_formats import FORMATS, convert, convert_with_references
from .project_pairs import folder_language
from .workspaces import plain

PICTURES = {"png", "jpg", "jpeg"}
MEDIA = {"mp4", "mkv", "wav", "flac", "ogg", "mp3", "m4a", "opus"}
CUES = {**{key: key for key in PARSERS}, "vtt": "webvtt"}
GAME_TEXT = {"txt", "json", *FORMATS}
SOURCES = {"fcproj", *CUES, *PICTURES, *GAME_TEXT}
LANGUAGE = re.compile(r"[. _-](en|de|ja|it|fr|es|pt|pl|nl|sv|zh|ko|ru|uk|ar|hi|tr)(?:[-_]([A-Z]{2}))?$", re.I)


def _suggest(path):
    name = re.sub(r"[. _-](forced|sdh|cc)$", "", path.stem, flags=re.I)
    locale = LANGUAGE.search(name)
    if locale:
        name = name[:locale.start()]
    episode = re.search(r"(?:^|[. _-])s(\d{1,4})e(\d{1,4})(?:$|[. _-])", name, re.I)
    work = (name[:episode.start()] if episode else name).strip(" ._-")
    return {"work": work[:160].strip(), "season": episode[1] if episode else "",
            "episode": episode[2] if episode else "",
            "language": "-".join(v for v in locale.groups() if v).lower() if locale else "",
            "stem": name.casefold()}


def _visible_name(name):
    return (not name.startswith(".") and not name.lower().endswith(".dfvc.json")
            and name.casefold() not in {"verborgen", "_key", "node_modules", "__pycache__", "venv", "bin", "obj"}
            and name.isprintable() and name.strip() == name)


def game_candidate(name, formats):
    path = Path(name)
    return path.suffix.lower()[1:] in formats and all(_visible_name(part) for part in path.parts)


def _hidden(meta):
    return bool(getattr(meta, "st_file_attributes", 0) & (0x400 | 0x1000 | 2 | 4) or stat.S_ISLNK(meta.st_mode))


def _inventory(root):
    if not root.name or not root.is_dir():
        raise ValueError
    todo, entries, visited, skipped = [(root, 0)], {}, 0, 0
    partial = False
    while todo and not partial:
        directory, depth = todo.pop(0)
        try:
            with os.scandir(_local_path(str(directory))) as stream:
                for item in stream:
                    visited += 1
                    if visited > 6000 or len(entries) >= 512:
                        partial = True
                        break
                    if not _visible_name(item.name) or (depth and item.name.lower().endswith(".fcproj")):
                        skipped += 1
                        continue
                    try:
                        meta = item.stat(follow_symlinks=False)
                    except OSError:
                        skipped += 1
                        continue
                    if _hidden(meta):
                        skipped += 1
                        continue
                    path = Path(item.path)
                    if stat.S_ISDIR(meta.st_mode):
                        if depth < 5:
                            todo.append((path, depth + 1))
                        else:
                            skipped += 1
                    elif stat.S_ISREG(meta.st_mode) and path.suffix.lower()[1:] in SOURCES | MEDIA:
                        # DirEntry.stat() on Windows can omit the volume and file ID.
                        try:
                            entries[uuid4().hex] = (path, _identity(path.lstat()))
                        except OSError:
                            skipped += 1
        except (OSError, ValueError):
            if directory == root:
                raise
            skipped += 1
    return entries, partial, skipped


def _check(item):
    path, pin = item
    # Revalidate every ancestor before opening any selected file.
    if Path(_local_path(str(path))) != path or _identity(plain(path).stat()) != pin:
        raise ValueError
    return path


def _bytes(item):
    path = _check(item)
    return read_stable_bytes(path, limit=(16 if path.suffix.lower()[1:] in PICTURES | {"fcproj"} else 4) << 20)


class ModelMissing(ValueError):
    pass


def _convert(raw, fmt):
    if fmt in FORMATS:
        return convert(raw, fmt)
    if fmt == "json":
        return raw
    if fmt in CUES:
        rows = [dict(row, id=f"sub/{i}") for i, row in enumerate(parse_cues(raw, CUES[fmt]), 1)]
    elif fmt == "txt":
        text = raw.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError
        rows = {f"line_{i}": line for i, line in enumerate(text.splitlines(), 1) if line.strip()}
    else:
        from .print_workspace import _reader, OCRUnavailable
        from said.game.print_analysis import propose
        try:
            lines = propose(raw, reader=_reader())["suggestions"]
        except (OCRUnavailable, ImportError) as exc:
            raise ModelMissing from exc
        rows = [{"id": f"ocr/{i}", "text": line["source"],
                 "region": [line[k] for k in ("x", "y", "w", "h")]}
                for i, line in enumerate(lines, 1)]
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")



MAX_PARTS = 16
MAX_NORMALIZED = 8 << 20


class ImportIssue(ValueError):
    """Public reason only. No local paths."""

    def __init__(self, code, *, reason=None, line=None):
        super().__init__(code)
        self.code = code
        self.details = {}
        if code=="externalInline" and reason in {"pair","code","locked","approved","protected_state",
                                                "unknown_state","language","cannot_copy","copy_only","markup"}:
            self.details["reason"]=reason
            if type(line) is int and line>0:
                self.details["line"]=line


def _validated(raw):
    if len(raw) > MAX_NORMALIZED:
        raise ImportIssue("externalLimit")
    rows, doc = _parse_source("source.json", "json", raw)
    if (not 1 <= len(rows) <= 20000 or len({r[0] for r in rows}) != len(rows)
            or any(not r[-1].strip() or "\0" in r[-1] for r in rows)):
        raise ValueError
    for identifier, _, _, text in rows:
        identifier.encode("utf-8")
        text.encode("utf-8")
    if isinstance(doc, list) and any(len(r.pairs) != len(r) for r in doc):
        raise ValueError
    return rows, doc


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _flat_workflow(raw, fmt, declarations, *, embedded):
    """Expose native export limits without copying private notes or status values."""
    from said.core.project import canonical_locale
    from said.text.format_export import review_xliff

    declared = [value for key, value in declarations if key in {"target-language", "trgLang"}]
    if not declared:
        # Unlabelled 1.2 files can acquire the locale during native export.
        return None, ()
    try:
        labels = {canonical_locale(value) for value in declared}
        if len(labels) != 1:
            return {"issue": "language"}, ()
        locale, = labels
        units = review_xliff(raw, fmt, target_locale=locale)
    except ValueError:
        return {"issue": "template"}, ()
    if any(entry.export_reason for entry in units):
        return {"issue": "locked"}, ()
    keep = tuple(i for i, entry in enumerate(units) if entry.edit_blockers)
    if keep and not embedded:
        return {"issue": "comparison"}, ()
    return {"target": locale}, keep


def _notes(source, fmt, normalized):
    """Keep unit notes separate from dialogue text and any translated values."""
    if fmt not in ("xliff", "xlf"):
        return []
    from said.text.format_export import _unit_notes

    try:
        units = _unit_notes(source, json.loads(normalized))
    except ValueError:
        # A readable text file may still have unsupported rich notes.
        return None
    for unit in units:
        # Keep the text, scope and language. The translator's email/name is unnecessary.
        unit["notes"] = [{"text": note["text"], "language": note["language"]} for note in unit["notes"]]
    return units


def page_notes(projects, ws, page):
    """Include shared notes only once per unit, even for a multi-segment page."""
    if not projects:
        return
    pin = getattr(projects, "note_pins", {}).get(ws.id)
    if ws.id in getattr(projects, "incomplete_notes", ()):
        page["notes_unavailable"] = True
    if not pin:
        return
    try:
        from .workspaces import local_path
        folder = ws.root.parent
        if projects.workspaces.get(ws.id) is not ws or folder.parent not in getattr(projects, "library_roots", (projects.root,)):
            raise ValueError
        raw = read_stable_bytes(local_path(folder, "xliff-notes.json"), limit=MAX_NORMALIZED)
        if hash_bytes(raw) != pin:
            raise ValueError
        keys = {item["id"] for item in page["items"]}
        view = json.loads(raw)
        if view["schema"] != "said.xliff-notes.v1":
            raise ValueError
        selected = []
        lookup = {}
        for unit in view["units"]:
            matches = keys.intersection(unit["entries"])
            if matches:
                if matches.intersection(lookup):
                    raise ValueError
                lookup.update({key: len(selected) for key in matches})
                selected.append({"unit": unit["unit"], "count": len(unit["entries"]), "notes": unit["notes"]})
        page["unit_notes"] = selected
        for item in page["items"]:
            if item["id"] in lookup:
                item["unit_notes"] = lookup[item["id"]]
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        page["notes_unavailable"] = True


def _reference(doc, fmt, translation, ref_fmt):
    # Auto-generated numbers have no semantic identity. Match subtitles by
    # exact, unique intervals, and key-based formats by exact, stable keys.
    def keyed(value):
        return value if isinstance(value, dict) else {r["id"]: r["text"] for r in value}

    if fmt in CUES and ref_fmt in CUES:
        def timed(value):
            result = {(r["start_ms"], r["end_ms"]): r for r in value}
            if len(result) != len(value):
                raise ImportIssue("externalPair")
            return result
        target = timed(translation)
        result = {r["id"]: target[k]["text"] for k, r in timed(doc).items() if k in target}
    elif fmt == ref_fmt and fmt in {"json", "resx"}:
        target = keyed(translation)
        result = {k: target[k] for k in keyed(doc) if k in target}
    else:
        raise ImportIssue("externalPair")
    if not result or any(len(text) > 16000 for text in result.values()):
        raise ImportIssue("externalPair")
    return result


def _check_bound(source, media, receipt):
    if media:
        _check(media)
    raw = _bytes(source)
    if hash_bytes(raw) != receipt["sha256"]:
        raise ValueError
    return raw


def _review(raw, receipt, selection):
    if selection is None:
        return raw, receipt
    if receipt["format"] not in PICTURES or not 1 <= len(selection) <= 64:
        raise ValueError
    rows = json.loads(raw)
    seen = set()
    reviewed = []
    corrected = 0
    for item in selection:
        if not isinstance(item, dict) or set(item) != {"index", "text"}:
            raise ValueError
        i, value = item["index"], item["text"]
        if (type(i) is not int or not 0 <= i < len(rows) or i in seen
                or not isinstance(value, str) or not value.strip() or len(value) > 1024
                or "\0" in value):
            raise ValueError
        seen.add(i)
        corrected += int(value.strip() != rows[i]["text"])
        reviewed.append(dict(rows[i], text=value.strip()))
    raw = json.dumps(reviewed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    receipt = dict(receipt, detected=len(rows), selected=len(reviewed),
                   corrected=corrected)
    return raw, receipt


class ExternalImports:
    def __init__(self):
        self.lock = Lock()
        self.reader = Lock()
        self.scans = {}
        self.previews = {}

    @staticmethod
    def _save(cache, value):
        key = uuid4().hex
        if len(cache) >= 4:
            cache.pop(next(iter(cache)))
        cache[key] = value
        return key

    def _catalog(self, ticket, locale):
        """Review the precise template pinned in this session. No private text in the report."""
        from said.core.project import canonical_locale
        from said.text.format_export import review_catalog, review_pair

        if not isinstance(ticket, str) or not isinstance(locale, str) or not 1 <= len(locale) <= 40:
            raise ValueError
        locale = canonical_locale(locale)
        with self.reader:
            with self.lock:
                source, media, receipt, _, ref = self.previews[ticket][:5]
            fmt = receipt["format"]
            if fmt in {"csv", "tsv", "po"} and not ref:
                issues = review_catalog(_check_bound(source, media, receipt), fmt, target_locale=locale)
            elif ref and fmt in {"json", "resx"} and fmt == receipt["reference"]["format"]:
                original = _check_bound(source, media, receipt)
                other = _check_bound(ref, None, receipt["reference"])
                issues = review_pair(original, other, fmt, target_locale=locale)
            else:
                raise ValueError

        # Summarize even very large tables without transmitting metadata or cell values.
        groups = {}
        for issue in issues:
            key = issue.code, issue.copy_only
            row = groups.setdefault(key, dict(code=issue.code, copy_only=issue.copy_only, hits=0, positions=[]))
            row["hits"] += 1
            if issue.index is not None and len(row["positions"]) < 5:
                pos = issue.index + 1
                row["positions"].append([pos, pos + max(1, issue.count) - 1])
        return {"format": fmt, "locale": locale, "reference": bool(ref), "issues": list(groups.values())}

    def _mod_review(self, ticket):
        """Check only the selected source pair and explicitly associated recordings."""
        from .mod_audio_check import inspect_voice, inspect_voice_bytes
        from .mod_text_check import inspect_line

        if not isinstance(ticket, str):
            raise ValueError
        with self.reader:
            with self.lock:
                source, media, receipt, raw, ref, mapping, view, imported = self.previews[ticket][:8]
            _check_bound(source, media, receipt)
            if ref:
                _check_bound(ref, None, receipt["reference"])
            rows, _ = _validated(raw)
            issues = {}
            flagged = 0
            compared = 0
            translation = bool(ref or receipt.get("embedded") or imported)
            if translation:
                for pos, (key, _, _, original) in enumerate(rows, 1):
                    target = mapping.get(key, "")
                    compared += int(bool(target.strip()))
                    codes = inspect_line(original, target)
                    flagged += int(bool(codes))
                    for code in codes:
                        item = issues.setdefault(code, {"code": code, "count": 0, "lines": []})
                        item["count"] += 1
                        if len(item["lines"]) < 100:
                            item["lines"].append(pos)

            recordings = []
            available = 0
            if imported:
                from .dubforge_import import audio
                seen = set()
                for pos, (key, *_) in enumerate(rows, 1):
                    for take in imported["activities"].get(key, {}).get("takes", ()):
                        name = take["name"]
                        if not take["selected"] or name in seen:
                            continue
                        seen.add(name)
                        available += 1
                        if len(recordings) == 16:
                            continue
                        pin = imported["recordings"][name]["sha256"]
                        content = audio(source[0].parent, name, pin)
                        recordings.append({"line": pos, **inspect_voice_bytes(content)})
                _check(source)
            elif media:
                available = 1
                path = _check(media)
                recordings.append({"line": None, **inspect_voice(path)})
                _check(media)
            # Counts and ordinal locations only. Do not copy dialogue, recordings or paths into a report.
            return {"schema": "said.mod-review.v1", "lines": len(rows), "compared": compared,
                    "paired": translation, "flagged": flagged, "issues": list(issues.values()),
                    "extra_targets": max(0, view.get("reference_count", 0) - len(mapping)),
                    "available_recordings": available, "recordings": recordings, "approved": False}

    @staticmethod
    def _game_sources(session, revision, formats, offset=0, query=""):
        from ..game.disc import stamp
        if not session or not session.lock.acquire(False):
            raise ValueError("disc_busy")
        try:
            disc = session.current
            if (not disc or not disc.folder or disc.revision != revision or
                    not any("text" in group for group in disc.finished)):
                raise ValueError("disc_changed")
            disc.verify()
            if (type(offset) is not int or offset < 0 or offset % 512 or
                    not isinstance(query,str) or len(query)>200):
                raise ValueError("invalid_source")
            needle = query.casefold()
            candidates = [(name,expected) for name,expected,_ in disc.groups.get("text", ())
                          if game_candidate(name,formats) and needle in name.casefold()]
            candidates.sort(key=lambda pair:(Path(pair[0]).suffix.lower()[1:] not in FORMATS,
                                             pair[0].casefold(),pair[0]))
            entries = {}
            for name, expected in candidates[offset:offset+512]:
                path = disc.path / name
                meta = plain(Path(_local_path(str(path)))).lstat()
                if stamp(meta) != expected or _hidden(meta):
                    raise ValueError("disc_changed")
                entries[uuid4().hex] = (path, _identity(meta))
            if not entries and (not needle or offset):
                raise ValueError("invalid_source")
            return disc.path, entries, len(candidates)
        finally:
            session.lock.release()

    def action(self, data, *, disc_session=None):
        if set(data) == {"action", "ticket"} and data["action"] == "mod_review":
            return self._mod_review(data["ticket"])
        if set(data) == {"action", "ticket", "locale"} and data["action"] == "catalog":
            return self._catalog(data["ticket"], data["locale"])
        game = set(data) in ({"action","revision"},{"action","revision","offset","query"}) and data["action"] in ("game_captions", "game_text")
        if game or data == {"action": "pick"} or (set(data) == {"action", "path"} and data["action"] == "path"):
            if game:
                root, entries, total = self._game_sources(disc_session, data["revision"],
                    CUES if data["action"] == "game_captions" else GAME_TEXT,
                    data.get("offset",0),data.get("query",""))
                partial, skipped = False, 0
            else:
                from .disc_session import choose, confirm_folder
                selected = confirm_folder(data["path"]) if "path" in data else choose("folder")
                if not selected:
                    return {"cancelled": True}
                root = plain(Path(_local_path(selected)))
                entries, partial, skipped = _inventory(root)
            items = []
            for key, (path, pin) in entries.items():
                fmt = path.suffix.lower()[1:]
                name = path.relative_to(root).as_posix()
                items.append({"id": key, "name": name, "bytes": pin[2], "folder_language": folder_language(name),
                              "kind": "media" if fmt in MEDIA else "ocr" if fmt in PICTURES else "text",
                              "format": fmt, **_suggest(path)})
                if fmt == "fcproj":
                    items[-1].update(work=root.name[:160], kind="workspace", modified=pin[3] // 1_000_000)
            items.sort(key=lambda row: (row["kind"] != "workspace", -row.get("modified", 0),
                                        row["format"] not in CUES, row["kind"] == "ocr",
                                        game and row["format"] not in FORMATS, row["name"].casefold()))
            with self.lock:
                scan = self._save(self.scans, (root, entries))
            return {"scan": scan, "items": items, "partial": partial, "skipped": skipped,
                    **({"total":total} if game else {})}
        if set(data) == {"action", "scan", "source"} and data["action"] == "group":
            from .project_pairs import propose
            with self.lock:
                root, entries = self.scans[data["scan"]]
            keys = [k for k, (p, _) in entries.items() if p.suffix.lower()[1:] in SOURCES]
            names = [entries[k][0].relative_to(root).as_posix() for k in keys]
            return {k: [keys[i] for i in indices]
                    for k, indices in propose(names, keys.index(data["source"])).items()}
        if (set(data) - {"reference"} != {"action", "scan", "source", "media"}
                or data["action"] != "preview" or not all(isinstance(v, str) for v in data.values())):
            raise ValueError
        with self.lock:
            root, entries = self.scans[data["scan"]]
        source = entries[data["source"]]
        media = entries[data["media"]] if data["media"] else None
        embedded = data.get("reference") == "embedded"
        ref = entries[data["reference"]] if data.get("reference") and not embedded else None
        # Run the local reader once per unchanged selection. Even a cache hit
        # checks the original content, including the optional reference.
        with self.reader:
            return self._preview(root, source, media, ref, embedded)

    def _preview(self, root, source, media, ref, embedded):
        path = _check(source)
        fmt = path.suffix.lower()[1:]
        if fmt not in SOURCES:
            raise ValueError
        original = _bytes(source)
        receipt = {"source": path.relative_to(root).as_posix(), "format": fmt,
                   "sha256": hash_bytes(original)}
        if media:
            asset = _check(media)
            if asset.suffix.lower()[1:] not in MEDIA:
                raise ValueError
            receipt["media"] = {"name": asset.relative_to(root).as_posix(), "bytes": media[1][2],
                                "revision": hash_json([str(asset), media[1]])}
        if fmt == "fcproj" and (media or ref or embedded or path.parent != root):
            raise ImportIssue("externalPair")
        if embedded:
            if fmt not in FORMATS - {"resx"}:
                raise ImportIssue("externalPair")
            receipt["embedded"] = True
        if ref:
            target = _check(ref)
            rf = target.suffix.lower()[1:]
            if rf not in SOURCES - PICTURES or fmt in PICTURES or source == ref:
                raise ImportIssue("externalPair")
            other = _bytes(ref)
            receipt["reference"] = {"source": target.relative_to(root).as_posix(),
                                    "format": rf, "sha256": hash_bytes(other)}
        with self.lock:
            for key, cached in list(self.previews.items()):
                if (fmt != "fcproj" and len(cached) > 4 and cached[:2] == (source, media) and cached[4] == ref
                        and {k:v for k,v in cached[2].items() if k != "xliff_inline"} == receipt):
                    self.previews[key] = self.previews.pop(key)
                    return {**cached[6], "ticket": key}
        imported = inline = None
        declarations = set()
        if fmt == "fcproj":
            from .dubforge_import import parse
            try:
                raw, mapping, imported = parse(root, original)
            except ValueError as exc:
                raise ImportIssue("externalWorkspace") from exc
            reference = mapping
        elif embedded:
            try:
                raw, mapping = convert_with_references(original, fmt, declarations=declarations)
            except ValueError:
                if fmt not in ("xlf", "xliff"):
                    raise
                from said.text.xliff_inline import PairIssue, WorkflowError, read_declared
                declarations.clear()
                try:
                    inline = read_declared(original, fmt, declarations=declarations)
                except (WorkflowError,PairIssue) as exc:
                    line = exc.flag.line if isinstance(exc,WorkflowError) else exc.line
                    raise ImportIssue("externalInline",reason=exc.code,line=line) from exc
                except ValueError as exc:
                    raise ImportIssue("externalInline") from exc
                raw, mapping = inline.source, inline.references
                receipt.update(inline.origin)
            if not mapping or any(len(text) > 16000 for text in mapping.values()):
                raise ImportIssue("externalPair")
            reference = mapping
        elif fmt in ("xlf", "xliff"):
            raw, _ = convert_with_references(original, fmt, declarations=declarations)
            mapping = {}
        else:
            raw, mapping = _convert(original, fmt), {}
        rows, doc = _validated(raw)
        if ref:
            _, reference = _validated(_convert(other, rf))
            mapping = _reference(doc, fmt, reference, rf)
            if fmt in CUES:
                from said.text.subtitle_export import pair_keys
                try:
                    pair_keys(original, fmt, doc, other, rf, reference)
                except ValueError as exc:
                    raise ImportIssue("externalCueIdentity") from exc
        from .project_language import assess
        sample = [r[-1] for r in rows] if fmt in PICTURES else [r[-1][:240] for r in rows[:5]]
        evidence = {"source": {}, "target": {}}
        view = {"count": len(rows), "sample": sample, "bytes": len(raw), "origin": receipt,
                "language": assess([r[-1] for r in rows], evidence=evidence["source"])}
        if fmt in CUES:
            # Timestamps describe the imported cue, not measured speech.
            view["cues"] = [{k: row.get(k) for k in ("start_ms", "end_ms", "speaker")}
                            for row in doc[:5]]
        if mapping:
            view.update(matched=len(mapping), reference_count=len(reference),
                        reference_sample=[v[:240] for v in list(mapping.values())[:3]],
                        reference_language=assess(list(mapping.values()), evidence=evidence["target"]))
        if any(evidence.values()):
            view["language_samples"] = evidence
        if mapping and declarations:
            from .project_language import advise_direction
            view["direction"] = advise_direction(
                sorted(declarations), source=view["language"], target=view["reference_language"], explain=True)
        preserve = ()
        if inline:
            if inline.unchanged_keys:
                protected = set(inline.unchanged_keys)
                if not protected.issubset(mapping):
                    raise ImportIssue("externalInline")
                preserve = tuple(i for i, row in enumerate(rows) if row[0] in protected)
                if len(preserve) != len(protected):
                    raise ImportIssue("externalInline")
            view["placeholders"] = sum(len(codes) for codes in inline.placeholders.values())
        elif fmt in ("xlf", "xliff"):
            workflow, preserve = _flat_workflow(original, fmt, declarations, embedded=embedded)
            if workflow:
                view["xliff_workflow"] = workflow
        if preserve:
            view["preserve_count"] = len(preserve)
        units = _notes(original, fmt, raw)
        if units is None:
            view["notes_unavailable"] = True
        elif units:
            view["note_count"] = sum(len(u["notes"]) for u in units)
        cost = len(raw) + (len(_compact(mapping)) if mapping else 0)
        cost += 40 * len(preserve)
        if imported:
            cost += len(_compact(imported))
            view["workspace"] = imported["summary"]
        with self.lock:
            ticket = uuid4().hex
            while self.previews and (len(self.previews) >= 32 or
                    sum(c[-1] for c in self.previews.values() if len(c) > 4) + cost > 32 << 20):
                self.previews.pop(next(iter(self.previews)))
            self.previews[ticket] = (source, media, receipt, raw, ref, mapping, view, imported, preserve, cost)
        return {**view, "ticket": ticket}

    def consume(self, ticket):
        raw, receipt, _, _ = self.prepare(ticket)
        return raw, receipt

    def prepare(self, ticket):
        from said.core.project import canonical_locale
        plan = isinstance(ticket, dict) and "parts" in ticket
        if plan and set(ticket) - {"parts", "locale"}:
            raise ValueError
        parts = ticket["parts"] if plan else [ticket]
        if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
            raise ImportIssue("externalLimit")
        batch = len(parts) > 1
        used, records, output, refs, origin = set(), [], [], {}, None
        units = []
        incomplete_notes = False
        total = count = amount = 0
        preserve = []
        episode = None
        for number, item in enumerate(parts, 1):
            selection = None
            if isinstance(item, dict):
                if set(item) != {"ticket", "lines"} or not isinstance(item["lines"], list):
                    raise ValueError
                selection = item["lines"]
                item = item["ticket"]
            if not isinstance(item, str):
                raise ValueError
            with self.lock:
                current = self.previews[item]
            source, media, receipt, raw = current[:4]
            ref, mapping = current[4:6] if len(current) > 4 else (None, {})
            if receipt["sha256"] in used:
                raise ImportIssue("externalDuplicate")
            used.add(receipt["sha256"])
            total += source[1][2] + (ref[1][2] if ref else 0)
            amount += len(raw)
            if total > 64 << 20 or amount > MAX_NORMALIZED:
                raise ImportIssue("externalLimit")
            folder = source[0].parents[len(Path(receipt.get("source", source[0].name)).parts) - 1]
            if origin is not None and folder != origin:
                raise ValueError
            info = _suggest(source[0])
            identity = (info["work"], info["season"], info["episode"]) if info["episode"] else ()
            if episode is not None and episode != identity:
                raise ImportIssue("externalEpisode")
            episode = identity
            origin = folder
            original = _check_bound(source, media, receipt)
            if receipt["format"] == "fcproj":
                if not plan or batch or ticket.get("locale") != current[7]["summary"]["target"]:
                    raise ImportIssue("externalPair")
                from .dubforge_import import audio
                try:
                    for name, info in current[7]["recordings"].items():
                        audio(folder, name, info["sha256"])
                except (OSError, ValueError) as exc:
                    raise ImportIssue("externalChanged") from exc
                receipt = dict(receipt, dubforge=current[7])
            if ref:
                other_info = _suggest(ref[0])
                other_id = (other_info["work"], other_info["season"], other_info["episode"]) if other_info["episode"] else ()
                if other_id != episode:
                    raise ImportIssue("externalEpisode")
                _check_bound(ref, None, receipt["reference"])
            raw, receipt = _review(raw, receipt, selection)
            rows, doc = _validated(raw)
            if len(current) == 10:
                workflow = current[6].get("xliff_workflow")
                if workflow:
                    receipt = dict(receipt, xliff_workflow=workflow)
                if current[-2]:
                    if workflow and (not plan or not isinstance(ticket.get("locale"), str)
                                     or canonical_locale(ticket["locale"]) != workflow["target"]):
                        raise ImportIssue("externalLocale")
                    preserve.extend(count + i for i in current[-2])
            count += len(rows)
            if count > 20000:
                raise ImportIssue("externalLimit")
            records.append(dict(receipt, count=len(rows), part=number))
            prefix = f"part{number:02d}/" if batch else ""
            if "xliff_inline" in receipt:
                if not plan or not ticket.get("locale") or canonical_locale(ticket["locale"]) != receipt["xliff_inline"]["target_locale"]:
                    raise ImportIssue("externalLocale")
            extracted = _notes(original, receipt["format"], raw)
            if extracted is None:
                incomplete_notes = True
            for unit in extracted or []:
                units.append(dict(unit, unit=prefix + unit["unit"],
                                  entries=[prefix + key for key in unit["entries"]]))
            if batch:
                for i, (identifier, _, _, text) in enumerate(rows):
                    source_row = doc[i] if isinstance(doc, list) else {"text": text}
                    output.append(dict(source_row, id=prefix + identifier))
            refs.update((prefix + k, t) for k, t in mapping.items())
        if batch:
            raw = _compact(output)
            if len(raw) > MAX_NORMALIZED:
                raise ImportIssue("externalLimit")
            receipt = {"format": "collection", "parts": records, "count": count}
        locale = ticket.get("locale") if plan else None
        if refs:
            if not isinstance(locale, str) or not locale.strip():
                raise ImportIssue("externalPair")
            locale = canonical_locale(locale)
            receipt = dict(receipt, reference_locale=locale, matches=len(refs))
        elif locale is not None:
            raise ValueError
        if preserve:
            # Offsets refer to the full ordered source, never to a filtered UI page.
            receipt = dict(receipt, unchanged_targets=preserve)
        if incomplete_notes:
            receipt = dict(receipt, notes_incomplete=True)
        if units:
            payload = _compact({"schema": "said.xliff-notes.v1", "units": units})
            if len(payload) > MAX_NORMALIZED:
                raise ImportIssue("externalLimit")
            receipt = dict(receipt, unit_notes=payload.decode("utf8"))
        # Only the host session remembers the selected original directory.
        # Persistent records keep relative file names and verified hashes.
        return raw, receipt, _compact(refs) if refs else None, (origin, plain(origin).lstat())
