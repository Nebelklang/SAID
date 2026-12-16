"""Shared SubRip, WebVTT and ASS readers for SAID and GameDub."""

import html
import re


_SRT_SEPARATOR = re.compile(r"\r?\n\s*\r?\n")
_SRT_NONSTANDARD_BREAK = re.compile(r"\r(?!\n)|[\v\f\x1c-\x1e\x85\u2028\u2029]")
_SRT_TRAILING_PAYLOAD_SPACE = re.compile(r"[^\S\r\n\v\f\x1c-\x1e\x85\u2028\u2029]*")


def _parse_srt(text: str, *, payloads: list[str] | None = None) -> list[dict[str, object]]:
    if payloads is None:
        blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip())
    else:
        if _SRT_NONSTANDARD_BREAK.search(text):
            raise ValueError("Lossless SRT requires LF or CRLF line boundaries")
        blocks = _SRT_SEPARATOR.split(text.strip())
    rows: list[dict[str, object]] = []
    payloads_requested = payloads is not None
    for ordinal, block in enumerate(blocks, 1):
        lines = block.splitlines(keepends=payloads_requested)
        if not lines:
            continue
        source_id = None
        if re.fullmatch(r"\d+", lines[0].strip()):
            source_id = lines.pop(0).strip()
        if not lines or "-->" not in lines[0]:
            raise ValueError("SRT cue lacks a timing line")
        start, end, settings = _parse_timing_line(lines.pop(0), comma=True)
        body = ("" if payloads_requested else "\n").join(lines)
        cue_text, speaker = _clean_text(body)
        rows.append(_row(start, end, cue_text, speaker, source_id, settings))
        if payloads is not None:
            payload = body
            if ordinal == len(blocks):
                # The document trim removes final payload padding along with the separator.
                payload += _SRT_TRAILING_PAYLOAD_SPACE.match(text, len(text.rstrip())).group()
            payloads.append(payload)
    return _ordered_rows(rows)


def _parse_webvtt(text: str) -> list[dict[str, object]]:
    normalized = text.replace("\r\n", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", normalized.strip())
    header = blocks.pop(0).splitlines() if blocks else []
    if not header or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0]):
        raise ValueError("WebVTT source lacks the WEBVTT signature")
    rows: list[dict[str, object]] = []
    for block in blocks:
        cue_lines = block.splitlines()
        if not cue_lines:
            continue
        marker = cue_lines[0].strip().upper()
        if marker in {"NOTE", "STYLE", "REGION"} or re.match(r"NOTE[ \t]", marker):
            continue
        source_id = None
        if "-->" not in cue_lines[0]:
            source_id = cue_lines.pop(0).strip() or None
        if not cue_lines or "-->" not in cue_lines[0]:
            raise ValueError("WebVTT cue lacks a timing line")
        start, end, settings = _parse_timing_line(cue_lines.pop(0), comma=False)
        cue_text, speaker = _clean_text("\n".join(cue_lines), webvtt=True)
        rows.append(_row(start, end, cue_text, speaker, source_id, settings))
    return _ordered_rows(rows)

def _parse_ass(text: str) -> list[dict[str, object]]:
    in_events = False
    fields: list[str] | None = None
    rows: list[dict[str, object]] = []
    for raw_line in text.replace("\r\n", "\n").splitlines():
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            in_events = line.casefold() == "[events]"
            continue
        if not in_events or not line or line.startswith(";"):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            continue
        if key.casefold() == "format":
            fields = [part.strip().casefold() for part in value.split(",")]
            required = {"start", "end", "text"}
            if not required.issubset(fields) or len(fields) != len(set(fields)):
                raise ValueError("ASS Events format lacks unique Start, End and Text")
            continue
        if key.casefold() != "dialogue":
            continue
        if fields is None:
            raise ValueError("ASS Dialogue appears before its Events format")
        values = [part.strip() for part in value.split(",", len(fields) - 1)]
        if len(values) != len(fields):
            raise ValueError("ASS Dialogue column count differs from Events format")
        record = dict(zip(fields, values))
        start = _parse_ass_time(record["start"])
        end = _parse_ass_time(record["end"])
        cue_text, _ = _clean_text(record["text"], ass=True)
        speaker = record.get("name", "").strip() or None
        settings = {
            key: record[key]
            for key in ("style", "effect")
            if record.get(key, "").strip()
        }
        rows.append(_row(start, end, cue_text, speaker, None, settings))
    return _ordered_rows(rows)

def _parse_timing_line(value: str, *, comma: bool) -> tuple[int, int, dict[str, str]]:
    left, separator, right = value.partition("-->")
    if not separator:
        raise ValueError("subtitle timing line lacks an arrow")
    right_parts = right.strip().split()
    if not right_parts:
        raise ValueError("subtitle timing line lacks an end time")
    start = _parse_clock_time(left.strip(), comma=comma)
    end = _parse_clock_time(right_parts[0], comma=comma)
    settings: dict[str, str] = {}
    for token in right_parts[1:]:
        key, marker, setting = token.partition(":")
        if not marker or not key or not setting or key in settings:
            raise ValueError("subtitle timing settings are malformed")
        settings[key] = setting
    return start, end, settings

def _parse_clock_time(value: str, *, comma: bool) -> int:
    separator = "," if comma else "."
    other = "." if comma else ","
    if other in value:
        raise ValueError("subtitle timestamp uses the wrong decimal separator")
    parts = value.split(":")
    if len(parts) not in {2, 3}:
        raise ValueError("subtitle timestamp has an unsupported clock shape")
    if len(parts) == 2:
        hours = 0
        minutes, seconds_value = parts
    else:
        hours, minutes, seconds_value = parts
    seconds, marker, millis = seconds_value.partition(separator)
    if not marker or len(millis) != 3:
        raise ValueError("subtitle timestamp requires millisecond precision")
    numbers = (hours, minutes, seconds, millis)
    if any(not str(item).isdigit() for item in numbers):
        raise ValueError("subtitle timestamp contains non-digits")
    hour_value, minute_value, second_value, millisecond_value = map(int, numbers)
    if minute_value >= 60 or second_value >= 60:
        raise ValueError("subtitle timestamp clock component is out of range")
    return ((hour_value * 60 + minute_value) * 60 + second_value) * 1000 + millisecond_value

def _parse_ass_time(value: str) -> int:
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})\.(\d{2})", value.strip())
    if match is None:
        raise ValueError("ASS timestamp is invalid")
    hours, minutes, seconds, centiseconds = map(int, match.groups())
    if minutes >= 60 or seconds >= 60:
        raise ValueError("ASS timestamp component is out of range")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + centiseconds * 10

def _clean_text(value: str, *, ass: bool = False, webvtt: bool = False) -> tuple[str, str | None]:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    speaker = None
    if webvtt:
        match = re.search(r"<v(?:\.[^ >]+)*\s+([^>]+)>", text, re.IGNORECASE)
        if match:
            speaker = html.unescape(match.group(1)).strip() or None
    if ass:
        text = text.replace(r"\N", "\n").replace(r"\n", "\n").replace(r"\h", " ")
        text = re.sub(r"\{[^{}]*\}", "", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line).strip()
    if not cleaned:
        raise ValueError("subtitle cue contains no text after markup removal")
    return cleaned, speaker

def _row(
    start_ms: int,
    end_ms: int,
    text: str,
    speaker: str | None,
    source_cue_id: str | None,
    settings: dict[str, str],
) -> dict[str, object]:
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError("subtitle cue timing is invalid")
    return {
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text,
        "speaker": speaker,
        "source_cue_id": source_cue_id,
        "settings": dict(sorted(settings.items())),
    }

def _ordered_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    starts = [int(row["start_ms"]) for row in rows]
    if starts != sorted(starts):
        raise ValueError("subtitle source cues are not ordered by start time")
    return rows


MAX_SUBTITLE_BYTES = 64 * 1024 * 1024
MAX_SUBTITLE_CUES = 250_000
PARSERS = {"srt": _parse_srt, "webvtt": _parse_webvtt, "ass": _parse_ass}


def _parse_cues(raw, kind, *, srt_payloads=None):
    if not raw or len(raw) > MAX_SUBTITLE_BYTES:
        raise ValueError("Subtitle source size is outside the supported range")
    text = raw.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("Subtitle source contains NUL bytes")
    rows = (_parse_srt(text, payloads=srt_payloads) if srt_payloads is not None else PARSERS[kind](text))
    if not rows or len(rows) > MAX_SUBTITLE_CUES:
        raise ValueError("Subtitle source cue count is outside the supported range")
    return rows


def parse_cues(raw, kind):
    return _parse_cues(raw, kind)


def read_srt_payloads(path):
    """Read the normal cue projection and exact UTF-8 payloads in ordinal order."""
    payloads = []
    with path.open("rb") as stream:
        rows = _parse_cues(stream.read(MAX_SUBTITLE_BYTES + 1), "srt", srt_payloads=payloads)
    return rows, payloads


def read_cues(path, kind):
    with path.open("rb") as stream:
        return parse_cues(stream.read(MAX_SUBTITLE_BYTES + 1), kind)
