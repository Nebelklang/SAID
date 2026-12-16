"""Lossless structural SRT/WebVTT export for the BrowserProjects text projection."""
from __future__ import annotations

import html
import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from . import format_export as shared

FORMATS = frozenset({"srt", "vtt", "webvtt"})
_BOUNDARY = re.compile(r"\r\n|\n|<br[ \t]*/?>", re.I)
_TOKEN = re.compile(r"\r\n|\n|<[^<>\r\n]{1,512}>|\\[nN]")
_VOICE = re.compile(r"<v(?:\.[\w-]+){0,8}[ \t]+([^<>\r\n]+)>", re.I)
_CLOCK = re.compile(r"<(?:[0-9]{2,6}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}>")
_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ufeff]|"
                      r"\r(?!\n)|[\u202a-\u202e\u2066-\u2069\ufffd-\uffff\ud800-\udfff]")
_CONTROL = re.compile(r"[\[\]{}<>\\]|%(?:[0-9.$#+-]*[sdifuxXcegEG]|%)|[\u200b-\u200f\u2060-\u206f]")
_require = shared._require


@dataclass(frozen=True)
class _Slot:
    start: int
    end: int
    group: int


def _blocks(text):
    """Yield physical lines and original offsets without blank delimiters."""
    lines = []
    offset = 0
    for raw in text.splitlines(keepends=True):
        body = raw.rstrip("\r\n")
        if body.strip():
            lines.append((offset, body))
        elif lines:
            yield lines
            lines = []
        offset += len(raw)
    if lines:
        yield lines


def _bodies(text, fmt):
    blocks = _blocks(text)
    vtt = fmt != "srt"
    if vtt:
        header = next(blocks, [])
        _require(header and re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0][1])
                 and all("-->" not in line for _, line in header), "Invalid WebVTT header")
    for block in blocks:
        marker = block[0][1].strip().upper()
        if vtt and (marker in {"STYLE", "REGION", "NOTE"} or re.match(r"NOTE[ \t]", marker)):
            _require(all("-->" not in line for _, line in block), "Possible cue hidden in metadata")
            continue
        index = 0 if "-->" in marker else 1
        _require(not index or vtt or re.fullmatch(r"[0-9]+", marker), "Invalid cue ID")
        _require(len(block) > index + 1 and block[index][1].count("-->") == 1
                 and len(block[index][1]) <= 2048, "Missing or ambiguous cue timing")
        start = block[index + 1][0]
        end = block[-1][0] + len(block[-1][1])
        _require(end - start <= 65536 and "-->" not in text[start:end], "Unsafe cue body")
        yield start, end


def _markup(token, stack, vtt):
    closing = re.fullmatch(r"</([a-z]+)>", token, re.I)
    if closing:
        _require(stack and stack.pop() == closing[1].lower(), "Unbalanced cue formatting")
        return
    if vtt:
        match = re.fullmatch(r"<(b|i|u|c)(?:\.[\w-]+)*>|<(v|lang)(?:\.[\w-]+)*[ \t]+[^<>]+>", token)
    else:
        match = re.fullmatch(r"""<(b|i|u|s)>|<(font)[ \t]+color=(?:"[#\w]+"|'[#\w]+'|[#\w]+)>""", token, re.I)
    _require(match and len(stack) < 32, "Unsupported cue markup")
    stack.append((match[1] or match[2]).lower())


def _add(slots, text, a, b, group):
    raw = text[a:b]
    _require("<" not in raw and ">" not in raw, "Unsupported angle bracket")
    if raw.strip():
        slots.append(_Slot(a + len(raw) - len(raw.lstrip()), a + len(raw.rstrip()), group))


def _slots(text, start, end, row, vtt):
    stack, slots = [], []
    cursor = start
    line = group = 0
    previous = row["start_ms"]
    for token in _TOKEN.finditer(text, start, end):
        _add(slots, text, cursor, token.start(), group)
        mark = token[0]
        if _BOUNDARY.fullmatch(mark):
            line += 1
            group += 1
        elif mark.startswith("\\"):
            group += 1
        elif vtt and _CLOCK.fullmatch(mark):
            from said.dialogue.subtitles import _parse_clock_time
            clock = _parse_clock_time(mark[1:-1], comma=False)
            _require(previous < clock < row["end_ms"], "Invalid inline timestamp")
            previous = clock
        else:
            _markup(mark, stack, vtt)
        cursor = token.end()
    _add(slots, text, cursor, end, group)
    _require(not stack or vtt and stack == ["v"], "Unclosed cue formatting")
    _require(len(slots) <= 1024 and {s.group for s in slots} == set(range(group + 1)),
             "Empty or unsupported cue segment")
    _require(line + 1 == len(row["text"].split("\n")), "Imported line structure differs")
    return slots


def _layout(raw, fmt, rows):
    text = raw.decode("utf-8-sig")
    bodies = list(_bodies(text, fmt))
    _require(0 < len(bodies) == len(rows) <= 20000, "Cue count mismatch")
    groups = [_slots(text, a, b, row, fmt != "srt") for (a, b), row in zip(bodies, rows)]
    return text, groups


def _plain(value):
    _require(isinstance(value, str) and value and not _INVALID.search(value)
             and not _CONTROL.search(value) and value == " ".join(value.split()),
             "Use plain normalized text for each editable span")


def _wording(raw, replacement):
    _plain(replacement)
    visible = html.unescape(raw)
    if " ".join(visible.split()) == replacement:
        return raw
    _require(not _CONTROL.search(visible) and not _INVALID.search(visible), "Protected source control")
    pieces = re.split(r"(\s+|&nbsp;|&#160;|&#[xX]0*[aA]0;)", raw)
    _require(all(not any(c.isspace() for c in html.unescape(piece)) for piece in pieces[::2]),
             "Unsupported encoded whitespace")
    gaps = pieces[1::2]
    if any(gap != " " for gap in gaps):
        words = replacement.split(" ")
        _require(len(words) == len(gaps) + 1 and all(pieces[::2]), "Ambiguous spacing")
        return "".join(html.escape(word, quote=False) + gap for word, gap in zip(words, gaps + [""]))
    return html.escape(replacement, quote=False)


def _pieces(source, target, slots, explicit):
    if explicit is not None:
        _require(isinstance(explicit, (list, tuple)) and len(explicit) == len(slots),
                 "Supply one reviewed value per span")
        return explicit
    _require(len({s.group for s in slots}) == len(slots), "Inline formatting requires explicit spans")
    marks = r"\n|\\[nN]"
    _require(re.findall(marks, source) == re.findall(marks, target), "Line markers changed")
    parts = re.split(marks, target)
    _require(len(parts) == len(slots), "Ambiguous subtitle split")
    return [part.strip(" ") for part in parts]


def _projection(raw, fmt):
    from said.ui.project_external import _convert

    _require(isinstance(fmt, str) and fmt in FORMATS and isinstance(raw, bytes)
             and 0 < len(raw) <= 4 << 20, "Invalid subtitle template")
    # Check before asking the shared importer to strip tags or normalize whitespace.
    text = raw.decode("utf-8-sig")
    _require(not _INVALID.search(text) and text.count("\n") <= 100000, "Unsupported subtitle controls")
    _require(text.count("<") + text.count("\\") <= 100000, "Too many subtitle controls")
    count = 0
    for start, end in _bodies(text, fmt):
        count += 1
        _require(count <= 20000 and text.count("<", start, end) <= 1024, "Subtitle complexity limit")
        if fmt != "srt":
            # Bound voice annotations before the imported speaker extraction.
            for voice in re.finditer(r"<v(?=[.\s])", text[start:end], re.I):
                part = text[start + voice.start():min(end, start + voice.start() + 512)]
                tag, sep, _ = part.partition(">")
                _require(sep and _VOICE.fullmatch(tag + ">"),
                         "Unsupported WebVTT voice annotation")
    _require(count, "No cues")
    source = _convert(raw, fmt)
    _require(len(source) <= 8 << 20, "Normalized subtitle size limit")
    return source


def _bind(origin, prefix, template, normalized):
    """Match the full import projection, including the native IDs, settings and times."""
    _require(isinstance(normalized, bytes) and len(normalized) <= 8 << 20, "Invalid project source")
    _require(isinstance(origin, dict) and isinstance(prefix, str), "Invalid subtitle binding")
    _require(isinstance(template, bytes) and len(template) <= 4 << 20 and
             shared._sha(template) == origin["sha256"], "Subtitle template changed")
    source = _projection(template, origin["format"])
    rows = json.loads(source)
    if prefix:
        _require(type(origin.get("part")) is int and 1 <= origin["part"] <= 16
                 and prefix == f"part{origin['part']:02d}/", "Wrong subtitle part")
        selected = [row for row in json.loads(normalized, object_pairs_hook=shared._unique)
                    if row["id"].startswith(prefix)]
        expected = [dict(row, id=prefix + row["id"]) for row in rows]
        _require(len(selected) == origin["count"] and
                 json.dumps(selected, sort_keys=True) == json.dumps(expected, sort_keys=True),
                 "Subtitle part differs from import")
    else:
        _require(normalized == source and "part" not in origin, "Subtitle source differs from import")
    return rows


def _fixed(text, groups):
    cursor = 0
    for slots in groups:
        for slot in slots:
            yield text[cursor:slot.start]
            cursor = slot.end
    yield text[cursor:]


def _render(raw, fmt, rows, texts, locale=None, *, spans=None, limits=None):
    """Render one selected source. No inference of inline translation boundaries."""
    if limits is not None:
        from .subtitle_conform import Run, measurements
        _require(type(limits.max_line_chars) is int and limits.max_line_chars > 0
                 and type(limits.max_cps) in (float, int) and 0 < limits.max_cps < math.inf,
                 "Invalid subtitle reading limits")

    spans = {} if spans is None else spans
    _require(isinstance(spans, dict) and set(spans) <= set(texts)
             and set(texts) == {row["id"] for row in rows}, "Unknown or missing cue")
    text, groups = _layout(raw, fmt, rows)
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    result = bytearray(bom)
    cursor = 0
    for row, slots in zip(rows, groups):
        key = row["id"]
        target = texts[key]
        _require(isinstance(target, str) and 0 < len(target) <= 65536 and target.strip()
                 and not _INVALID.search(target) and "\r" not in target, "Invalid accepted text")
        if limits is not None:
            runs = [Run("break" if s == "\n" else "text", s) for s in re.split("(\n)", target)]
            width, length = measurements(runs)
            duration = row["end_ms"] - row["start_ms"]
            _require(width <= limits.max_line_chars and limits.max_cps is not None
                     and length * 1000 <= limits.max_cps * duration, "Subtitle reading limits exceeded")
        if target == row["text"] and key not in spans:
            continue
        _require(key not in spans or spans[key] is not None, "Invalid span list")
        parts = _pieces(row["text"], target, slots, spans.get(key))
        for slot, part in zip(slots, parts, strict=True):
            _require(isinstance(part, str) and len(part) <= 65536, "Invalid subtitle span")
            result.extend(text[cursor:slot.start].encode())
            result.extend(_wording(text[slot.start:slot.end], part).encode())
            _require(len(result) <= 4 << 20, "Subtitle output size limit")
            cursor = slot.end
    result.extend(text[cursor:].encode())
    revised = bytes(result)
    after = json.loads(_projection(revised, fmt))
    _require(after == [dict(row, text=texts[row["id"]]) for row in rows], "Subtitle reimport mismatch")
    new_text, new_groups = _layout(revised, fmt, after)
    _require(revised.startswith(b"\xef\xbb\xbf") == bool(bom) and
             list(_fixed(text, groups)) == list(_fixed(new_text, new_groups)),
             "Subtitle structure changed")
    return revised


def _timebase(raw, fmt):
    if fmt == "srt":
        return ()
    header = next(_blocks(raw.decode("utf-8-sig")))
    mappings = tuple(line.strip() for _, line in header[1:]
                     if line.lstrip().upper().startswith("X-TIMESTAMP-MAP"))
    _require(len(mappings) <= 1, "Ambiguous WebVTT timebase")
    return mappings


def _voices(raw, fmt, rows):
    """Include voices after the first one, which the text projection omits."""
    text = raw.decode("utf-8-sig")
    for row, (start, end) in zip(rows, _bodies(text, fmt), strict=True):
        names = []
        for mark in _TOKEN.finditer(text, start, end):
            match = _VOICE.fullmatch(mark[0])
            if match:
                name = unicodedata.normalize("NFC", " ".join(html.unescape(match[1]).split()))
                _require(name and not _INVALID.search(name), "Invalid subtitle voice")
                if not names or names[-1] != name:
                    names.append(name)
        yield row, tuple(names)


def _check_identity(template, fmt, rows, reference, other, translated, keys):
    """Veto conflicting labels. Only the importer's windows can establish a match."""
    if fmt == "srt" or other == "srt":
        return
    positions = {}
    original = {}
    labels = {}
    for row, speakers in _voices(template, fmt, rows):
        key = row["id"]
        original[key] = speakers
        for name in speakers:
            positions.setdefault((row["start_ms"], name), set()).add(key)
        label = row.get("source_cue_id")
        # Numeric ordinals may be regenerated in presentation order.
        if label and not label.isdecimal():
            labels[label] = None if label in labels else key
    seen = Counter(row.get("source_cue_id") for row in translated)
    for key, (row, speakers) in zip(keys, _voices(reference, other, translated), strict=True):
        label = row.get("source_cue_id")
        if labels.get(label) and seen[label] == 1:
            _require(labels[label] == key, "WebVTT cue ID contradicts the matched time window")
        if key is None:
            continue  # Unlinked comparison subtitle. No text was assigned.
        for name in speakers:
            matches = positions.get((row["start_ms"], name))
            _require(not matches or key in matches, "WebVTT speaker moved between simultaneous cues")
        if original[key] and speakers:
            _require(original[key] == speakers, "WebVTT speaker order differs across matched cues")


def pair_keys(template, fmt, rows, reference, other, translated):
    """Check timebase and identity for the same unique intervals at import and return."""
    _require(_timebase(template, fmt) == _timebase(reference, other), "Different subtitle timebases")
    ids = {(r["start_ms"], r["end_ms"]): r["id"] for r in rows}
    keys = [ids.get((r["start_ms"], r["end_ms"])) for r in translated]
    _check_identity(template, fmt, rows, reference, other, translated, keys)
    return keys


def _destination(template, origin, rows, reference_template):
    """Select a complete imported reference layout only when explicitly supplied."""
    if reference_template is None:
        return template, origin["format"], rows, None
    from said.ui.project_external import _reference

    ref = origin.get("reference")
    _require(isinstance(ref, dict) and isinstance(reference_template, bytes)
             and 0 < len(reference_template) <= 4 << 20
             and shared._sha(reference_template) == ref.get("sha256"), "Subtitle reference changed")
    fmt = ref.get("format")
    translated = json.loads(_projection(reference_template, fmt))
    # Use the importer's own exact, unique window contract. Partial matches
    # are useful hints at import time but cannot back an entire attachment.
    mapping = _reference(rows, origin["format"], translated, fmt)
    _require(len(mapping) == len(rows) == len(translated), "Incomplete subtitle pair")
    keys = pair_keys(template, origin["format"], rows, reference_template, fmt, translated)
    return reference_template, fmt, translated, (keys, mapping)


def _translated_keys(rows, alignment):
    return [row["id"] for row in rows] if alignment is None else alignment[0]


def span_sources(template: bytes, origin: dict, normalized: bytes, *, prefix="", reference_template=None) -> dict:
    """Expose visible source spans only where automatic placement would be ambiguous."""
    rows = _bind(origin, prefix, template, normalized)
    raw, fmt, layout, alignment = _destination(template, origin, rows, reference_template)
    text, groups = _layout(raw, fmt, layout)
    return {
        prefix + key: [" ".join(html.unescape(text[s.start:s.end]).split()) for s in slots]
        for key, slots in zip(_translated_keys(layout, alignment), groups, strict=True)
        if len({s.group for s in slots}) != len(slots)
    }


def render(template: bytes, origin: dict, normalized: bytes, accepted: dict, *,
           prefix="", spans=None, limits=None, reference_template=None) -> bytes:
    """Pure conversion for a caller that has already verified the accepted text map.

    Supply the whole project's accepted mapping and an optional selected part prefix.
    Passing the original reference bytes explicitly selects its format and
    layout. Span lists use full source project IDs and the chosen visual order.
    All output words still come from accepted, never from unapproved hints.
    """
    rows = _bind(origin, prefix, template, normalized)
    raw, fmt, layout, alignment = _destination(template, origin, rows, reference_template)
    return _render_selected(raw, fmt, layout, alignment, normalized, accepted, prefix, spans, limits)


def _render_selected(raw, fmt, layout, alignment, normalized, accepted, prefix, spans, limits):
    ids = {row["id"] for row in json.loads(normalized, object_pairs_hook=shared._unique)}
    _require(isinstance(accepted, dict) and set(accepted) == ids, "Incomplete project")
    keys = _translated_keys(layout, alignment)
    spans = {} if spans is None else spans
    _require(isinstance(spans, dict) and set(spans) <= {prefix + key for key in keys}, "Wrong span IDs")
    texts, local = {}, {}
    for row, key in zip(layout, keys, strict=True):
        texts[row["id"]] = accepted[prefix + key]
        if prefix + key in spans:
            local[row["id"]] = spans[prefix + key]
    return _render(raw, fmt, layout, texts, spans=local, limits=limits)


def render_reviewed(workspace, template: bytes, *, expected_revision: str, part=None,
                    spans=None, limits=None, reference_template=None) -> bytes:
    """Return one verified attachment in memory from a trusted imported locale job."""
    from pathlib import Path
    from said.core import bible
    from said.review.files import read_stable_bytes
    from said.text import job

    root = shared._path(workspace, directory=True)
    with job.project_lock(root, "subtitle-export", write_status=False):
        start = shared._path(root.parent / "start.json")
        source = shared._path(root.parent / "source.json")
        receipt = read_stable_bytes(start, limit=1 << 20)
        record = json.loads(receipt.decode("utf-8-sig"), object_pairs_hook=shared._unique)
        origin, prefix = shared._select(record, part)
        config = job._config(root)
        locale = config["target_locale"]
        _require(root.name == "job-" + locale and locale in record.get("targets", [record["target"]])
                 and config["source"]["format"] == "json" and Path(config["source"]["path"]) == source,
                 "Unexpected subtitle workspace")
        normalized = read_stable_bytes(source, limit=8 << 20)
        _require(shared._sha(normalized) == config["source"]["sha256"], "Stale subtitle inventory")
        accepted = shared._validated(root, job, bible, normalized, expected_revision)
        rows = _bind(origin, prefix, template, normalized)
        raw, fmt, layout, alignment = _destination(template, origin, rows, reference_template)
        if alignment is not None:
            external = record["external"]
            reference = config.get("reference")
            ref_path = root.parent / ("reference-" + locale + ".json")
            _require(external.get("reference_locale") == locale and isinstance(reference, dict)
                     and reference.get("format") == "json" and Path(reference["path"]) == ref_path,
                     "Reference does not belong to this target locale")
            ref_data = read_stable_bytes(shared._path(ref_path), limit=8 << 20)
            _require(shared._sha(ref_data) == reference["sha256"], "Stale reference inventory")
            saved = json.loads(ref_data, object_pairs_hook=shared._unique)
            expected = {prefix + key: text for key, text in alignment[1].items()}
            _require(isinstance(saved, dict) and len(saved) == external.get("matches")
                     and {k: v for k, v in saved.items() if k.startswith(prefix)} == expected,
                     "Reference differs from the imported comparison text")
        payload = _render_selected(raw, fmt, layout, alignment, normalized, accepted, prefix, spans, limits)
        if alignment is not None:
            _require(read_stable_bytes(shared._path(ref_path), limit=8 << 20) == ref_data,
                     "Reference inventory changed")
        _require(job.export_revision(root) == expected_revision and job._config(root) == config
                 and read_stable_bytes(shared._path(start), limit=1 << 20) == receipt
                 and read_stable_bytes(shared._path(source), limit=8 << 20) == normalized,
                 "Subtitle inputs changed")
        return payload
