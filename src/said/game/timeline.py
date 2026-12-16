"""Place the lines of a game on a playthrough by aligning them with an existing transcript; SAID neither downloads nor transcribes anything.
Every position it reports is a candidate that matches the transcript text, not a proven fact."""
import difflib
import heapq
import math
import re
from collections import Counter, defaultdict
from statistics import median

from said.game import spoken

SCHEMA = "said.game.timeline.v1"
SKIPPED = ("interface", "direction")
CANDIDATES = 40
_SEPARATORS = re.compile(r"[\W_]+")


def normalise(text):
    return " ".join(_SEPARATORS.sub(" ", spoken.plain(text).casefold()).split())


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _segments(transcript):
    duration = None
    if isinstance(transcript, dict):
        rows = transcript.get("segments")
        duration = transcript.get("duration")
    else:
        rows = transcript
    if not isinstance(rows, list):
        raise ValueError("Transcript must be a list of segments or an object with a segments list")
    segments = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("Transcript segment %d must be an object with a text string" % index)
        if not _number(row.get("start")) or not _number(row.get("end")):
            raise ValueError("Transcript segment %d needs numeric start and end of at least 0" % index)
        if row["end"] < row["start"]:
            raise ValueError("Transcript segment %d ends before it starts" % index)
        segments.append((float(row["start"]), float(row["end"]), row["text"], index))
    if duration is None:
        duration = max((end for _, end, _, _ in segments), default=0.0)
    elif not _number(duration):
        raise ValueError("Transcript duration must be a number of at least 0")
    if segments and not duration > 0:
        raise ValueError("Transcript duration must be greater than 0")
    return segments, float(duration)


def _slot(document, language):
    rows = document.get("languages") or []
    named = [row for row in rows if row.get("language")]
    if language is not None:
        for row in named:
            if row["language"] == language:
                return row
        raise ValueError("Unknown language %r; available: %s" % (language, ", ".join(sorted({row["language"] for row in named})) or "none"))
    return (named or rows or [{"slot": None, "language": None}])[0]


def _text(row, slot):
    if slot is None:
        return row.get("text") if row.get("texts") is None else None
    return (row.get("texts") or {}).get(slot)


def _grams(words, size):
    return {" ".join(words[i:i + size]) for i in range(len(words) - size + 1)}


def _score(matcher, shorter_words, a, b):
    blocks = matcher.get_matching_blocks()
    total = len(a) + len(b)
    ratio = 2.0 * sum(block.size for block in blocks) / total if total else 1.0
    if shorter_words >= 4:
        shorter = min(len(a), len(b))
        ratio = max(ratio, max(block.size for block in blocks) / shorter)
    return ratio


def align(lines_document, transcript, *, language=None, min_score=0.72, margin=0.06):
    segments, duration = _segments(transcript)
    entry = _slot(lines_document, language)
    rows = [row for row in lines_document.get("lines", []) if row.get("category", "dialogue") not in SKIPPED]
    texts = {}
    for position, row in enumerate(rows):
        text = _text(row, entry.get("slot"))
        norm = normalise(text) if isinstance(text, str) else ""
        if len(norm.split()) >= 2:
            texts.setdefault(norm, []).append(position)
    unique = sorted(texts)
    index = {2: defaultdict(list), 3: defaultdict(list)}
    for uid, norm in enumerate(unique):
        words = norm.split()
        size = 3 if len(words) >= 4 else 2
        for gram in _grams(words, size):
            index[size][gram].append(uid)
    found, matched_segments, ambiguous, previous = {}, 0, 0, None
    for start, end, text, _ in sorted(segments, key=lambda item: (item[0], item[1], item[3])):
        norm = normalise(text)
        words = norm.split()
        if len(words) < 2:
            continue
        shared = Counter()
        for size in (2, 3):
            for gram in _grams(words, size):
                shared.update(index[size].get(gram, ()))
        if not shared:
            continue
        matcher = difflib.SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(norm)
        scored = []
        for uid, _count in heapq.nsmallest(CANDIDATES, shared.items(), key=lambda item: (-item[1], item[0])):
            candidate = unique[uid]
            matcher.set_seq1(candidate)
            scored.append((_score(matcher, min(len(words), len(candidate.split())), candidate, norm), uid))
        scored.sort(key=lambda item: (-item[0], item[1]))
        best, uid = scored[0]
        if best < min_score:
            continue
        if len(scored) > 1 and best - scored[1][0] < margin:
            ambiguous += 1
            continue
        owners = texts[unique[uid]]
        if len(owners) > 1:
            owners = [position for position in owners if previous is not None and rows[position].get("scene") == previous]
            if len(owners) != 1:
                ambiguous += 1
                continue
        position = owners[0]
        matched_segments += 1
        previous = rows[position].get("scene")
        known = found.get(position)
        found[position] = (start, end, best) if known is None else (min(known[0], start), max(known[1], end), max(known[2], best))
    lines = [{"line": rows[position]["id"], "scene": rows[position].get("scene"), "speaker": rows[position].get("speaker"),
              "start": start, "end": end, "position": round(start / duration, 4), "score": round(score, 4)}
             for position, (start, end, score) in sorted(found.items(), key=lambda item: (item[1][0], item[0]))]
    return {"schema": SCHEMA, "language": entry.get("language"), "duration": duration, "segments": len(segments),
            "matched_segments": matched_segments, "ambiguous_segments": ambiguous, "lines": lines,
            **_scenes(rows, found, duration)}


def _scenes(rows, found, duration):
    totals = defaultdict(lambda: {"lines": 0, "starts": [], "ends": []})
    for position, row in enumerate(rows):
        slot = totals[row.get("scene")]
        slot["lines"] += 1
        if position in found:
            slot["starts"].append(found[position][0])
            slot["ends"].append(found[position][1])
    table = []
    for scene, slot in totals.items():
        matched = len(slot["starts"])
        table.append({"scene": scene, "lines": slot["lines"], "matched": matched,
                      "coverage": round(matched / slot["lines"], 4),
                      "first": min(slot["starts"]) if matched else None, "last": max(slot["ends"]) if matched else None,
                      "position": round(median(start / duration for start in slot["starts"]), 4) if matched else None,
                      "order": None})
    ranked = sorted((row for row in table if row["position"] is not None), key=lambda row: (row["position"], str(row["scene"])))
    for number, row in enumerate(ranked, 1):
        row["order"] = number
    table.sort(key=lambda row: (row["order"] is None, row["order"] or 0, str(row["scene"])))
    lines, matched = len(rows), len(found)
    return {"scenes": table, "totals": {"lines": lines, "matched": matched, "coverage": round(matched / lines, 4) if lines else 0.0,
                                        "scenes": len(table), "scenes_placed": len(ranked)}}
