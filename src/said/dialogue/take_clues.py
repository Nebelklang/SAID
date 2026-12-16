"""Lexical evidence between translated subtitle clues and selected dialogue.

Pure comparison on a shared millisecond clock. No take approval, ASR or edits.
"""
from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
import re
from unicodedata import category, normalize


_NUMBER = re.compile(r"[+\-−]?\d+(?:[.,:/\-]\d+|[ \u00a0\u2009\u202f'’]\d{3}(?!\d))*(?:[%‰])?")
_BROKEN = re.compile(r"(?<=[^\W_])(?:[-‐][ \t]*(?:[\r\n\u2028\u2029]|$)|\u00ad)")
_MAX_CELLS = 250_000


def _character(c):
    return ("\u3400" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff"
            or "\U00020000" <= c <= "\U000323af" or "\u3040" <= c <= "\u30ff"
            or "\uac00" <= c <= "\ud7a3" or "\u1100" <= c <= "\u11ff")


@dataclass(frozen=True, slots=True)
class _Unit:
    row: dict
    start: int
    end: int
    kind: str
    key: str

    def ref(self):
        return {"id": self.row["id"], "start": self.start, "end": self.end,
                "kind": self.kind, "text": self.row["text"][self.start:self.end]}


def _units(row):
    text = row["text"]
    i = 0
    while i < len(text):
        start = i
        if number := _NUMBER.match(text, i):
            kind, i = "number", number.end()
        elif text[i].isalpha():
            char = _character(text[i])
            kind = "character" if char else "word"
            i += 1
            while i < len(text):
                c = text[i]
                if category(c).startswith("M"):
                    i += 1
                elif not char and c.isalpha() and not _character(c):
                    i += 1
                elif (not char and c in "'’‐-" and i + 1 < len(text)
                      and text[i + 1].isalpha() and not _character(text[i + 1])):
                    i += 1
                else:
                    break
        else:
            i += 1
            continue
        yield _Unit(row, start, i, kind, normalize("NFC", text[start:i]).lower())


def _validate_row(r):
    if not isinstance(r, dict):
        raise ValueError("invalid row")
    key, start, end, text = (r.get(k) for k in ("id", "start_ms", "end_ms", "text"))
    if (not isinstance(key, str) or not key.strip()
            or type(start) is not int or type(end) is not int or not 0 <= start < end
            or not isinstance(text, str) or not text.strip()):
        raise ValueError("invalid or duplicate row")


def _rows(rows, side):
    seen = set()
    for r in rows:
        _validate_row(r)
        if r["id"] in seen:
            raise ValueError("invalid or duplicate row")
        seen.add(r["id"])
        yield r["start_ms"], side, r


def _overlap(a, b):
    return a["start_ms"] < b["end_ms"] and b["start_ms"] < a["end_ms"]


def _forced(left, right):
    """Edges common to every longest chronological sequence of exact matches.

    A viable edge has rank 1 + the optimum before it. If two viable edges
    have the same rank, neither is forced. No optimal path enumeration.
    """
    n = len(right)
    prefix = [array("I", [0]) * (n + 1)]
    for a in left:
        prev = prefix[-1]
        line = array("I", [0])
        for j, b in enumerate(right):
            if a.key == b.key and _overlap(a.row, b.row):
                line.append(prev[j] + 1)
            else:
                line.append(max(line[-1], prev[j + 1]))
        prefix.append(line)

    optimum = prefix[-1][-1]
    viable = {}
    following = [0] * (n + 1)
    for i in reversed(range(len(left))):
        line = [0] * (n + 1)
        a = left[i]
        for j in reversed(range(n)):
            b = right[j]
            if a.key == b.key and _overlap(a.row, b.row):
                rank = prefix[i][j] + 1
                if rank + following[j + 1] == optimum:
                    viable[rank] = (i, j) if rank not in viable else None
                line[j] = following[j + 1] + 1
            else:
                line[j] = max(line[j + 1], following[j])
        following = line
    return [viable[k] for k in range(1, optimum + 1) if viable[k] is not None]


def _mutual(left, right):
    """No reading order between simultaneous speakers. Compare lexical identity only."""
    first = {}
    second = {}
    for i, a in enumerate(left):
        for j, b in enumerate(right):
            if a.key == b.key and _overlap(a.row, b.row):
                first[i] = j if i not in first else None
                second[j] = i if j not in second else None
    return [(i, j) for i, j in first.items() if j is not None and second[j] == i]


def _covered(row, peers):
    cursor = row["start_ms"]
    for peer in peers:
        if peer["start_ms"] > cursor:
            return False
        cursor = max(cursor, peer["end_ms"])
    return cursor >= row["end_ms"]


def _label_issue(rows):
    from .subtitle_alignment import _identity_issue

    locales = [r["locale"] for r in rows if "locale" in r]
    if any(not isinstance(v, str) or not v.strip() for v in locales):
        return "invalid_locale"
    if len(set(locales)) > 1:
        return "locale_mismatch"
    return _identity_issue(rows)


def _pair_issue(a, b):
    """Test evidence after alignment, never resolve a tie by removing a rival."""
    conflict = _label_issue([a, b])
    if conflict:
        return conflict
    overlap = min(a["end_ms"], b["end_ms"]) - max(a["start_ms"], b["start_ms"])
    shorter = min(a["end_ms"] - a["start_ms"], b["end_ms"] - b["start_ms"])
    if 2 * overlap <= shorter:
        return "edge_overlap"
    return None


def _compare(groups):
    result = {"clue_ids": [r["id"] for r in groups[0]],
              "dialogue_ids": [r["id"] for r in groups[1]],
              "equal": [], "missing": [], "extra": [], "review": [], "issue": None,
              "basis": None, "count_differences": []}
    if not all(groups):
        result["issue"] = "no_overlap"
        return result

    sides = [[], []]
    for side, rows in enumerate(groups):
        for row in rows:
            if _BROKEN.search(row["text"]):
                result["issue"] = "possible_word_break"
                return result
            before = len(sides[side])
            for unit in _units(row):
                sides[side].append(unit)
                if (len(sides[0]) + 1) * (len(sides[1]) + 1) > _MAX_CELLS:
                    result["issue"] = "comparison_limit"
                    return result
            if len(sides[side]) == before:
                result["issue"] = "no_lexical_content"
                return result

    concurrent = any(_overlap(a, b) for rows in groups for a, b in zip(rows, rows[1:]))
    matched = [set(), set()]
    withheld = [{}, {}]
    anchored = [set(), set()]
    bounds = [{}, {}]
    result["basis"] = "mutual_lexical" if concurrent else "ordered"
    if not concurrent and not _label_issue(groups[0] + groups[1]) and all(
        rows[0]["start_ms"] == groups[0][0]["start_ms"]
        and rows[-1]["end_ms"] == groups[0][-1]["end_ms"]
        and all(a["end_ms"] == b["start_ms"] for a, b in zip(rows, rows[1:]))
        for rows in groups
    ):
        # A count can be certain even when the missing occurrence cannot be localized.
        a_counts, b_counts = (Counter(u.key for u in units) for units in sides)
        for key in sorted(a_counts.keys() & b_counts.keys()):
            if a_counts[key] != b_counts[key]:
                result["count_differences"].append(
                    {"key": key, "clue": a_counts[key], "dialogue": b_counts[key]}
                )
    pairs = _mutual if concurrent else _forced
    for i, j in pairs(*sides):
        a, b = sides[0][i], sides[1][j]
        issue = _pair_issue(a.row, b.row)
        if issue:
            withheld[0][i] = withheld[1][j] = issue
            continue
        matched[0].add(i)
        matched[1].add(j)
        anchored[0].add(a.row["id"])
        anchored[1].add(b.row["id"])
        if not concurrent:
            for side, pos, peer in ((0, i, b), (1, j, a)):
                interval = bounds[side].setdefault(peer.row["id"], [pos, pos])
                interval[1] = pos
        result["equal"].append({"clue": a.ref(), "dialogue": b.ref()})

    for side, label in enumerate(("clue", "dialogue")):
        opposite = groups[1 - side]
        keys = {u.key for u in sides[1 - side]}
        for i, unit in enumerate(sides[side]):
            if i in matched[side]:
                continue
            row = unit.row
            peers = [r for r in opposite if _overlap(row, r)]
            lo, hi = bounds[side].get(peers[0]["id"], (-1, -1)) if len(peers) == 1 else (-1, -1)
            if i in withheld[side]:
                reason = withheld[side][i]
            elif not peers:
                reason = "no_overlap"
            elif len(peers) == 1 and (conflict := _pair_issue(row, peers[0])):
                reason = conflict
            elif len(peers) > 1 and (conflict := _label_issue([row, *peers])):
                reason = conflict
            elif unit.key in keys:
                reason = "ambiguous_order_or_time"
            elif not _covered(row, peers):
                reason = "partial_window"
            # Whole rows can disappear between two words of the same longer peer.
            elif row["id"] not in anchored[side] and not lo < i < hi and not (
                len(groups[0]) == len(groups[1]) == 1
                and row["start_ms"] == peers[0]["start_ms"]
                and row["end_ms"] == peers[0]["end_ms"]
            ):
                reason = "unanchored"
            else:
                result[("missing", "extra")[side]].append(unit.ref())
                continue
            result["review"].append({"side": label, "reason": reason, "unit": unit.ref()})
    return result


def compare_take_clues(clues: list[dict], dialogue: list[dict]) -> list[dict]:
    """Return one report per connected time window, retaining original IDs.

    Indices in references are half-open Python string offsets in the original
    row. Missing means lexically absent from the dialogue window, not unheard.
    Equal pairs require strict majority overlap of the shorter interval and
    no conflict between explicit labels. Timings alone never identify a speaker.
    """
    events = [*_rows(clues, 0), *_rows(dialogue, 1)]
    events.sort(key=lambda event: event[0])
    groups = [[], []]
    reports = []
    end = -1
    for start, side, row in events:
        if start >= end and end >= 0:
            reports.append(_compare(groups))
            groups = [[], []]
        groups[side].append(row)
        end = max(row["end_ms"], end)
    if events:
        reports.append(_compare(groups))
    return reports


_SPEAKER_MARKER = re.compile(r"^(?:[-–—]\s+|[^\W\d_][^:：\n]{0,40}(?:(?<!\d)[:：]|[:：](?!\d))|<v[ .])", re.I)


class _TakeTrack:
    """Snapshot for repeated queries. Store subtree ends, never all overlap pairs."""

    def __init__(self, rows):
        from copy import deepcopy

        if not isinstance(rows, list) or len(rows) > 250_000:
            raise ValueError("invalid track or track_limit")
        self.by_id = {}
        for row in rows:
            _validate_row(row)
        self.rows = sorted(deepcopy(rows), key=lambda r: (r["start_ms"], r["end_ms"], r["id"]))
        self.starts = [r["start_ms"] for r in self.rows]
        self.ends = sorted(r["end_ms"] for r in self.rows)
        self.base = 1 << (max(1, len(rows)) - 1).bit_length()
        self.latest = [0] * (2 * self.base)
        for i, row in enumerate(self.rows):
            key = row["id"]
            self.by_id[key] = row if key not in self.by_id else None
            self.latest[self.base + i] = row["end_ms"]
        for i in range(self.base - 1, 0, -1):
            self.latest[i] = max(self.latest[2*i], self.latest[2*i + 1])

    def count(self, row):
        return bisect_left(self.starts, row["end_ms"]) - bisect_right(self.ends, row["start_ms"])

    def hits(self, row):
        limit = bisect_left(self.starts, row["end_ms"])
        stack = [(1, 0, self.base)]
        while stack:
            node, start, end = stack.pop()
            if start >= limit or self.latest[node] <= row["start_ms"]:
                continue
            if node >= self.base:
                yield self.rows[start]
            else:
                mid = (start + end) // 2
                stack.extend(((2*node + 1, mid, end), (2*node, start, mid)))


def prepare_take_track(rows: list[dict]):
    """Index one complete track for suggest_take_text. Rebuild after edits.

    The indexed other_dialogues track may include the selected row once
    if it is identical. No index is retained outside the returned object.
    """
    return _TakeTrack(rows)


def suggest_take_text(dialogue: dict, cues: list[dict] | _TakeTrack, *, other_dialogues=None) -> dict:
    """One review candidate from a single-language cue track on the same clock.

    Never skip a competing cue inside the selected window. IDs refer to the
    original rows, and offsets in the evidence refer to their original text.
    Supply competing dialogue rows (excluding this one) to check shared cues.
    Either track can also be a snapshot returned by prepare_take_track.
    """
    from .subtitle_alignment import _identity_issue, _roll

    _validate_row(dialogue)
    start, end = dialogue["start_ms"], dialogue["end_ms"]
    duration = end - start
    report = {"dialogue_id": dialogue["id"], "proposal": None, "issue": None,
              "timing": {"start_ms": start, "end_ms": end}, "candidates": [],
              "comparison": None, "notes": []}

    def reject(reason):
        report["issue"] = reason
        return report

    if duration > 12000 or len(dialogue["text"]) > 2048:
        return reject("dialogue_limit")
    if isinstance(cues, _TakeTrack):
        if cues.count(dialogue) > 8:
            return reject("cue_limit")
        hits = list(cues.hits(dialogue))
        duplicates = {r["id"] for r in hits if cues.by_id[r["id"]] is None}
    else:
        if not isinstance(cues, list) or len(cues) > 250_000:
            return reject("track_limit")
        hits = []
        seen = set()
        duplicates = set()
        for row in cues:
            _validate_row(row)
            key = row["id"]
            if key in seen:
                duplicates.add(key)
            seen.add(key)
            if _overlap(row, dialogue):
                if len(hits) == 8:
                    return reject("cue_limit")
                hits.append(row)
    if not hits:
        return reject("no_overlap")
    hits.sort(key=lambda r: (r["start_ms"], r["end_ms"], r["id"]))
    candidates = report["candidates"]
    for row in hits:
        lo, hi = row["start_ms"], row["end_ms"]
        candidates.append({"id": row["id"], "start_ms": lo, "end_ms": hi,
                           "overlap_ms": min(end, hi) - max(start, lo)})
    if any(row["id"] in duplicates for row in hits):
        return reject("duplicate_id")
    if other_dialogues is not None:
        if isinstance(other_dialogues, _TakeTrack):
            indexed = other_dialogues.by_id
            included = dialogue["id"] in indexed
            if included and indexed[dialogue["id"]] != dialogue:
                return reject("duplicate_dialogue")
            shared = {r["id"] for r in hits if other_dialogues.count(r) > int(included)}
        else:
            if not isinstance(other_dialogues, list) or len(other_dialogues) > 250_000:
                return reject("track_limit")
            shared = set()
            for peer in other_dialogues:
                _validate_row(peer)
                if peer["id"] == dialogue["id"]:
                    return reject("duplicate_dialogue")
                shared.update(r["id"] for r in hits if _overlap(peer, r))
        if shared:
            report["shared_cue_ids"] = [r["id"] for r in hits if r["id"] in shared]
            return reject("competing_dialogue")
    if sum(len(r["text"]) for r in hits) + len(hits) - 1 > 2048:
        return reject("text_limit")
    if any(r["start_ms"] < start or r["end_ms"] > end for r in hits):
        return reject("crosses_dialogue")
    gaps = [b["start_ms"] - a["end_ms"] for a, b in zip(hits, hits[1:])]
    report["timing"].update(head_ms=hits[0]["start_ms"] - start,
                            tail_ms=end - max(r["end_ms"] for r in hits), gaps_ms=gaps)
    if any(gap < 0 for gap in gaps):
        return reject("overlap")
    covered = sum(c["overlap_ms"] for c in candidates)
    report["timing"]["covered_ms"] = covered
    if any(gap > 200 for gap in gaps):
        return reject("gap")
    if (covered * 5 < duration * 4 or report["timing"]["head_ms"] > 250
            or report["timing"]["tail_ms"] > 250):
        return reject("partial_window")

    conflict = _identity_issue([dialogue, *hits], clues=True)
    if conflict:
        return reject(conflict)
    if any(r.get("settings") != hits[0].get("settings") for r in hits):
        return reject("display_lane")
    if any(_SPEAKER_MARKER.match(line.strip()) for r in [dialogue, *hits]
           for line in r["text"].splitlines()):
        return reject("speaker_marker")
    if any(_roll(a, b) for a, b in zip(hits, hits[1:])):
        return reject("rolling_text")

    comparison = report["comparison"] = _compare([hits, [dialogue]])
    if comparison["issue"]:
        return reject(comparison["issue"])
    for field, reason in (("extra", "dialogue_only"), ("missing", "cue_only")):
        if comparison[field]:
            report["notes"].append(reason)
    units = [tuple(u.key for u in _units(r)) for r in hits]
    if len(set(units)) != len(units):
        return reject("repeated_text")
    if comparison["review"] or comparison["count_differences"]:
        return reject("ambiguous_wording")
    matches = Counter(pair["clue"]["id"] for pair in comparison["equal"])
    if any(3 * matches[r["id"]] < 2 * len(tokens) for r, tokens in zip(hits, units)):
        return reject("insufficient_cue_match")
    if len(comparison["equal"]) < 2 * len(comparison["extra"]):
        return reject("insufficient_dialogue_match")
    if dialogue.get("speaker") is None and (comparison["missing"] or comparison["extra"]):
        return reject("speaker_unverified")

    # Preserve the wording, punctuation and line breaks verbatim. Keep the
    # boundary between adjacent rows visible even in scripts without spaces.
    report["proposal"] = {"cue_ids": [r["id"] for r in hits],
                          "text": "\n".join(r["text"] for r in hits)}
    return report


def suggest_shared_cue(cue: dict, dialogues: list[dict]) -> dict:
    """Preview one explicitly linked cue across 2–4 adjacent dialogue windows.

    Supply the complete group. Bind it via cue.dialogue_ids in temporal order
    or via a singleton cue_ids on every dialogue. All supplied links must agree.
    All ranges refer to the unchanged input strings (half-open Python indices).
    """
    _validate_row(cue)
    result = {"cue_id": cue["id"], "dialogue_ids": [], "proposal": None,
              "issue": None, "notes": []}

    def reject(reason):
        result["issue"] = reason
        return result

    if not isinstance(dialogues, list) or not 2 <= len(dialogues) <= 4:
        return reject("window_count")
    for row in dialogues:
        _validate_row(row)
    rows = sorted(dialogues, key=lambda r: (r["start_ms"], r["end_ms"], r["id"]))
    ids = result["dialogue_ids"] = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        return reject("duplicate_dialogue")
    if "dialogue_ids" in cue and cue["dialogue_ids"] != ids:
        return reject("link_mismatch")
    for row in rows:
        if "cue_ids" in row:
            if row["cue_ids"] != [cue["id"]]:
                return reject("link_mismatch")
        elif "dialogue_ids" not in cue:
            return reject("missing_link")

    group = [cue, *rows]
    start, end = cue["start_ms"], cue["end_ms"]
    if (max(r["end_ms"] for r in group) - min(r["start_ms"] for r in group) > 12000
            or sum(len(r["text"]) for r in group) > 4096):
        return reject("group_limit")
    gaps = [b["start_ms"] - a["end_ms"] for a, b in zip(rows, rows[1:])]
    if min(gaps) < 0:
        return reject("overlap")
    if max(gaps) > 200:
        return reject("gap")
    if abs(rows[0]["start_ms"] - start) > 250 or abs(rows[-1]["end_ms"] - end) > 250:
        return reject("partial_window")
    for row in rows:
        overlap = min(end, row["end_ms"]) - max(start, row["start_ms"])
        if 5 * overlap < 4 * (row["end_ms"] - row["start_ms"]):
            return reject("partial_window")

    from .subtitle_alignment import _identity_issue
    conflict = _identity_issue(group, clues=True)
    if conflict:
        return reject(conflict)
    if cue.get("speaker") is None:
        result["notes"].append("speaker_unverified")
    if any(_SPEAKER_MARKER.match(line.strip()) for r in group for line in r["text"].splitlines()):
        return reject("speaker_marker")

    evidence = _compare([[cue], rows])
    if evidence["issue"]:
        return reject(evidence["issue"])
    if any(evidence[k] for k in ("review", "missing", "extra", "count_differences")):
        return reject("word_sequence_mismatch")

    # Complete ordered equality above proves the same sequence on both sides.
    # Require each whole group to occur only once, including overlapping copies.
    units = list(_units(cue))
    keys = [u.key for u in units]
    if any(u.kind == "character" for u in units):
        result["notes"].append("character_units")
    if len(set(keys)) != len(keys):
        result["notes"].append("repeated_units")
    groups = {key: [] for key in ids}
    for pair in evidence["equal"]:
        groups[pair["dialogue"]["id"]].append(pair)
    cursor = 0
    parts = []
    for row in rows:
        pairs = groups[row["id"]]
        size = len(pairs)
        if not size:
            return reject("unbound_group")
        if cursor:
            previous, following = units[cursor - 1], units[cursor]
            if (previous.end == following.start
                    and "character" not in (previous.kind, following.kind)):
                return reject("inside_identifier")
        chunk = keys[cursor:cursor + size]
        if any(keys[i:i + size] == chunk for i in range(len(keys) - size + 1) if i != cursor):
            return reject("repeated_group")
        parts.append({"dialogue_id": row["id"], "start_ms": row["start_ms"],
                      "end_ms": row["end_ms"],
                      "cue_range": [pairs[0]["clue"]["start"], pairs[-1]["clue"]["end"]],
                      "dialogue_range": [pairs[0]["dialogue"]["start"], pairs[-1]["dialogue"]["end"]]})
        cursor += size
    if any(re.search(r"[.!?。！？]", cue["text"][a.end:b.start])
           for a, b in zip(units, units[1:])):
        return reject("multiple_sentences")

    # Never choose which side owns a comma, quote or line break.
    untouched = []
    pos = 0
    for part in parts:
        lo, hi = part["cue_range"]
        if pos < lo:
            untouched.append([pos, lo])
        part["text"] = cue["text"][lo:hi]
        pos = hi
    if pos < len(cue["text"]):
        untouched.append([pos, len(cue["text"])])
    result["proposal"] = {"parts": parts, "unassigned_cue_ranges": untouched}
    return result
