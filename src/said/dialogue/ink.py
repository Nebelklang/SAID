"""Static extraction of dialogue from compiled Ink runtime JSON (inkVersion 19-21).

The story is never executed: containers are walked in document order and the
text, tag and evaluation-string tokens are regrouped into output lines.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

SCHEMA = "said.dialogue.ink.v1"
VERSIONS = range(19, 22)
DEFAULT_SPEAKER = re.compile(r"(?P<speaker>[^:\n]{1,40})::\s*(?P<text>.+)", re.DOTALL)
# Compiler-generated container names directly inside a knot (gathers, choices, branches).
_GENERATED = re.compile(r"(?:[gcbs](?:-\d+)?|\d+)")
_FLUSHING = {"done", "end"}


def _walk(container, path, knot, stitch, is_knot):
    """Yield (item, path, knot, stitch) for every token, nested containers in place."""
    if not container:
        return
    *content, named = container
    if named is not None and not isinstance(named, dict):
        content.append(named)
        named = None
    for position, item in enumerate(content):
        if isinstance(item, list):
            yield from _walk(item, _join(path, str(position)), knot, stitch, False)
        else:
            yield item, path, knot, stitch
    for name, child in (named or {}).items():
        if name.startswith("#") or not isinstance(child, list):
            continue
        if path == "" and not is_knot:
            yield from _walk(child, name, name, None, True)
        elif is_knot and not _GENERATED.fullmatch(name):
            yield from _walk(child, _join(path, name), knot, name, False)
        else:
            yield from _walk(child, _join(path, name), knot, stitch, False)


def _join(path, name):
    return f"{path}.{name}" if path else name


def _names(root):
    """Return {knot: [stitch, ...]} for the named containers of the root."""
    knots = {}
    named = root[-1] if root and isinstance(root[-1], dict) else {}
    for name, child in named.items():
        if name.startswith("#") or not isinstance(child, list):
            continue
        inner = child[-1] if child and isinstance(child[-1], dict) else {}
        knots[name] = [key for key, value in inner.items()
                       if not key.startswith("#") and isinstance(value, list) and not _GENERATED.fullmatch(key)]
    return knots


def _identifier(path, index, text):
    return hashlib.sha256(f"{path}\0{index}\0{text}".encode("utf-8")).hexdigest()[:32]


def parse(text, *, speaker_pattern=DEFAULT_SPEAKER, command_prefix=">>>>"):
    """Extract structured dialogue records from Ink runtime JSON text."""
    try:
        story = json.loads(text.lstrip("\ufeff"))
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("Invalid Ink JSON") from error
    if not isinstance(story, dict) or not isinstance(story.get("root"), list):
        raise ValueError("Ink JSON has no root container")
    version = story.get("inkVersion")
    if type(version) is not int or version not in VERSIONS:
        raise ValueError("Unsupported inkVersion")
    pattern = re.compile(speaker_pattern) if isinstance(speaker_pattern, str) else speaker_pattern

    records, counters = [], Counter()
    parts, origin = [], None
    pending, tag, in_string = [], None, False

    def emit(kind_hint):
        nonlocal parts, origin, pending
        line = "".join(parts).strip()
        where, parts = origin, []
        origin = None
        if not line:
            return  # tag-only breaks keep their tags for the next line
        path, knot, stitch = where
        speaker = None
        kind = kind_hint
        if kind == "narration":
            if command_prefix and line.startswith(command_prefix):
                kind = "command"
            elif pattern is not None:
                match = pattern.fullmatch(line)
                if match:
                    kind, speaker, line = "line", match["speaker"].strip(), match["text"].strip()
        index = counters[path]
        counters[path] += 1
        records.append({"id": _identifier(path, index, line), "knot": knot, "stitch": stitch,
                        "path": path, "index": index, "kind": kind, "speaker": speaker,
                        "text": line, "tags": pending})
        pending = []

    previous = None
    try:
        for item, path, knot, stitch in _walk(story["root"], "", "", None, False):
            if previous is not None and previous != (knot, stitch):
                emit("narration")
            previous = (knot, stitch)
            if isinstance(item, str):
                if item.startswith("^"):
                    if tag is not None:
                        tag.append(item[1:])
                    else:
                        if not parts:
                            origin = (path, knot, stitch)
                        parts.append(item[1:])
                elif item == "\n" and tag is None:
                    emit("narration")
                elif item == "#" and tag is None:
                    tag = []
                elif item == "/#" and tag is not None:
                    value = "".join(tag).strip()
                    tag = None
                    if value:
                        pending.append(value)
                elif item == "str" and tag is None:
                    emit("narration")
                    in_string = True
                elif item == "/str":
                    emit("choice_text")
                    in_string = False
                elif item in _FLUSHING and not in_string:
                    emit("narration")
            elif isinstance(item, dict):
                if isinstance(item.get("#"), str):
                    if item["#"].strip():
                        pending.append(item["#"].strip())
                elif "*" in item or (isinstance(item.get("->"), str) and "c" not in item
                                     and not item["->"].startswith(".")):
                    emit("narration")
        emit("narration")
    except RecursionError as error:
        raise ValueError("Ink JSON is nested too deeply") from error

    ids = [record["id"] for record in records]
    if len(set(ids)) != len(ids):
        raise ValueError("Ambiguous Ink line")
    knots = _names(story["root"])
    totals = Counter(record["knot"] for record in records)
    summary = [{"knot": name, "stitches": stitches, "lines": totals.pop(name, 0)}
               for name, stitches in knots.items()]
    if totals.get(""):
        summary.append({"knot": "", "stitches": [], "lines": totals[""]})
    speakers = Counter(record["speaker"] for record in records if record["speaker"] is not None)
    return {"schema": SCHEMA, "ink_version": version, "complete": True, "knots": summary,
            "speakers": [{"speaker": name, "lines": count} for name, count in speakers.items()],
            "records": records}
