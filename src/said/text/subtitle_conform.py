"""Lossless cue-payload editing against an accepted spoken wording."""
from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import re
import unicodedata

from .protection import PROFILES

_BREAK = r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]"
_ANGLE = r"<!--(?:(?!-->)[^\r\n])*-->|<(?:[^<>\r\n\"']|\"[^\"\r\n]*\"|'[^'\r\n]*')*>"
_BRACES = r"\{(?:[^{}\r\n]|\{[^{}\r\n]*\})*\}"
_BRACKETS = r"\[[^\[\]\r\n]*\]"
_ENTITY = r"&(?:[a-zA-Z][a-zA-Z0-9]*|#(?:[0-9]+|[xX][0-9a-fA-F]+));"
_UNKNOWN = r"[{}\[\]<>]|%(?:[a-zA-Z0-9$#*.+-]+)|\\[A-Za-z][A-Za-z0-9]*|&(?:#[\w]*|\w+;)"
_CHUNKS = re.compile(r"\S+")
_LAYOUT = re.compile(r"\s+|\S+")
_WORD = re.compile(r"[^\W_]+")
_DRAW = re.compile(r"\\p[1-9][0-9]*(?![0-9])", re.I)
_PLACEHOLDER = "|".join((PROFILES["unity"]["argument"], PROFILES["unreal"]["argument"],
                        f"(?:{PROFILES['printf']['argument']})(?!\\w)"))
ENCODINGS = ("utf-8", "utf-16-le", "utf-16-be", "cp1252")


@dataclass(frozen=True)
class Run:
    kind: str
    value: str


class Grammar:
    def __init__(self, *, encoding=None, breaks=None, extra_unknown=None, **controls):
        controls = {
            "break": _BREAK if breaks is None else _BREAK + "|" + breaks,
            **controls,
            "placeholder": _PLACEHOLDER,
            "markup": "|".join((_ANGLE, _BRACES, _BRACKETS, _ENTITY)),
            "literal": r"[\ufeff\u200b-\u200f\u202a-\u202e\u2060-\u206f]",
            "unknown": _UNKNOWN if extra_unknown is None else _UNKNOWN + "|" + extra_unknown,
        }
        self.pattern = re.compile("|".join(f"(?P<{kind}>{rule})" for kind, rule in controls.items()))
        self.encoding = encoding

    def tokenize(self, text):
        cursor = 0
        runs = []
        for match in self.pattern.finditer(text):
            if cursor < match.start():
                runs.append(Run("text", text[cursor:match.start()]))
            runs.append(Run(match.lastgroup, match[0]))
            cursor = match.end()
        if cursor < len(text):
            runs.append(Run("text", text[cursor:]))
        return runs


GRAMMARS = {
    "srt": Grammar(breaks=r"(?i:<br[ \t]*/?[ \t]*>)"),
    "ass": Grammar(breaks=r"\\[Nn]", hard_space=r"\\h", override=_BRACES),
    "webvtt": Grammar(encoding="utf-8", timestamp=r"<(?:\d{2,}:)?\d{2}:\d{2}\.\d{3}>",
                      annotation=r"<rt>[^<\r\n]*</rt>"),
}


def wording(text):
    """Compare wording while keeping German sharp s distinct from double s."""
    normalized = unicodedata.normalize("NFC", text).lower()
    return tuple(_WORD.findall(re.sub(r"(?<=\w)['\u2019](?=\w)", "", normalized)))


def _readable_lines(runs):
    line = []
    for run in runs:
        if run.kind == "break":
            yield "".join(line)
            line = []
        elif run.kind == "text":
            line.append(run.value)
        elif run.kind in {"hard_space", "placeholder"}:
            line.append(" ")
        elif run.kind == "markup" and run.value.startswith("&"):
            line.append(unescape(run.value))
    yield "".join(line)


def measurements(runs):
    """Return max display-line width and total visible code points."""
    widths = [len(unicodedata.normalize("NFC", line.strip())) for line in _readable_lines(runs)]
    return max(widths), sum(widths)


@dataclass(frozen=True)
class Limits:
    max_line_chars: int
    max_cps: float | None


@dataclass(frozen=True)
class Decision:
    state: str
    output: bytes
    reason: str | None = None


def _edges(value):
    return value[:len(value) - len(value.lstrip())], value[len(value.rstrip()):]


def _layout(runs):
    return [("text", _edges(run.value)) if run.kind == "text" and run.value.strip()
            else (run.kind, run.value) for run in runs]


def _gaps(value):
    return _LAYOUT.findall(value.strip())[1::2]


def validate_rewrite(original, revised, grammar, encoding, accepted, limits, display_ms):
    """Return a fixed error code for a failed byte-level or editorial invariant."""
    if encoding not in ENCODINGS or grammar.encoding not in (None, encoding):
        return "unsupported_encoding"
    try:
        source, target = original.decode(encoding), revised.decode(encoding)
    except UnicodeError:
        return "encoding_changed"
    before, after = grammar.tokenize(source), grammar.tokenize(target)
    if [(r.kind, r.value) for r in before if r.kind != "text"] != [
        (r.kind, r.value) for r in after if r.kind != "text"
    ]:
        return "controls_changed"
    if _layout(before) != _layout(after) or any(
        _gaps(old.value) != _gaps(new.value)
        for old, new in zip(before, after) if old.kind == "text"
    ):
        return "spacing_changed"
    if wording(" ".join(_readable_lines(after))) != wording(accepted):
        return "wording_mismatch"
    width, length = measurements(after)
    if width > limits.max_line_chars:
        return "line_length"
    if limits.max_cps is None or display_ms is None or display_ms <= 0:
        return "display_duration_unverified"
    if length * 1000 > limits.max_cps * display_ms + 1e-9:
        return "reading_speed"
    return None


def _edit_costs(source, target):
    rows = [list(range(len(target) + 1))]
    for index, old in enumerate(source, 1):
        previous = rows[-1]
        row = [index]
        for column, new in enumerate(target, 1):
            row.append(min(row[-1] + 1, previous[column] + 1, previous[column - 1] + (old != new)))
        rows.append(row)
    return rows


def _cuts(runs, indices, source_words, dub_words):
    if len(indices) == 1:
        return [0, len(dub_words)]
    before = [wording(word) for word in source_words]
    after = [wording(word) for word in dub_words]
    if max(len(before), len(after)) > 256:
        return None
    forward = _edit_costs(before, after)
    backward = _edit_costs(before[::-1], after[::-1])
    cuts = [0]
    boundary = 0
    for left, right in zip(indices, indices[1:]):
        boundary += len(_CHUNKS.findall(runs[left].value))
        matches = [cut for cut in range(len(after) + 1)
                   if forward[boundary][cut] + backward[len(before) - boundary][len(after) - cut]
                   == forward[-1][-1]]
        if len(matches) != 1 or not cuts[-1] < matches[0] < len(after):
            return None
        cut = matches[0]
        anchors = (bool(before[boundary - 1]) and before[boundary - 1] == after[cut - 1],
                   bool(before[boundary]) and before[boundary] == after[cut])
        barrier = any(run.kind in {"timing", "timestamp", "placeholder", "rage_control"}
                      for run in runs[left + 1:right])
        if not (all(anchors) if barrier else any(anchors)):
            return None
        cuts.append(cut)
    return cuts + [len(after)]


def conform(original, accepted, grammar, encoding, limits, display_ms):
    """Rewrite a cue only when the spoken wording and all gates agree."""
    def review(reason):
        return Decision("review", original, reason)

    if encoding not in ENCODINGS or grammar.encoding not in (None, encoding):
        return review("unsupported_encoding")
    try:
        text = original.decode(encoding)
    except UnicodeError:
        return review("source_encoding")
    runs = grammar.tokenize(text)
    if not wording(accepted):
        return review("empty_wording")
    if wording(" ".join(_readable_lines(runs))) == wording(accepted):
        return Decision("unchanged", original)
    dub_words = _CHUNKS.findall(accepted)
    if any(run.kind != "text" for run in grammar.tokenize(accepted)):
        return review("wording_contains_controls")
    if any(run.kind == "unknown" or (run.kind == "override" and _DRAW.search(run.value)) for run in runs):
        return review("unsupported_control")
    indices = [index for index, run in enumerate(runs) if run.kind == "text" and run.value.strip()]
    if not indices:
        return review("no_text_run")
    for left, right in zip(indices, indices[1:]):
        end = runs[left].value[-1]
        start = runs[right].value[0]
        controls = runs[left + 1:right]
        if end.isalnum() and start.isalnum() and not any(
            run.kind in {"break", "hard_space", "placeholder"} or run.value == "&nbsp;" for run in controls
        ):
            return review("control_inside_word")
    source_words = [word for index in indices for word in _CHUNKS.findall(runs[index].value)]
    cuts = _cuts(runs, indices, source_words, dub_words)
    if cuts is None:
        return review("ambiguous_run_boundary")
    output = [run.value for run in runs]
    for index, start, end in zip(indices, cuts, cuts[1:]):
        original_run, words = output[index], dub_words[start:end]
        if wording(original_run) == wording(" ".join(words)):
            continue
        leading, trailing = _edges(original_run)
        gaps = _gaps(original_run)
        if len(gaps) != len(words) - 1:
            return review("spacing_changed")
        body = words[0] + "".join(gap + word for gap, word in zip(gaps, words[1:]))
        output[index] = leading + body + trailing
    try:
        revised = "".join(output).encode(encoding)
    except UnicodeError:
        return review("encoding_changed")
    issue = validate_rewrite(original, revised, grammar, encoding, accepted, limits, display_ms)
    return review(issue) if issue else Decision("rewritten", revised)
