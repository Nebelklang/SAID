"""Conservative, read-only timing proposals for two parse_cues projections.

Indices always refer to the unmodified input lists. No text is translated,
concatenated or returned. A timing match is not proof of semantic equivalence.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import groupby
from dataclasses import dataclass
from unicodedata import normalize


@dataclass(slots=True)
class _Span:
    first: int
    stop: int
    start: int
    end: int
    issue: str = ""

    @property
    def duration(self):
        return self.end - self.start

    def indices(self):
        return list(range(self.first, self.stop))


def _roll(previous, current):
    """Look for retained display text within one language and display lane."""
    if any(previous.get(k) != current.get(k) for k in ("speaker", "role_id", "voice_id", "locale", "settings")):
        return False
    if not (previous["start_ms"] < current["start_ms"]
            and previous["end_ms"] < current["end_ms"]
            and abs(previous["end_ms"] - current["start_ms"]) <= 80):
        return False
    old, new = (normalize("NFC", row["text"]).strip() for row in (previous, current))
    if old == new:
        return False
    # Retain exact characters, including punctuation and case. A one-word
    # interjection is poor evidence that the next speaker is continuing it.
    def substantial(value):
        return (sum(c.isalnum() for c in value) >= 3
                and sum(any(c.isalnum() for c in word) for word in value.split()) >= 2)

    if new.startswith(old) and new[len(old)].isspace() and substantial(old):
        return any(c.isalnum() for c in new[len(old):])
    left, right = old.splitlines(), new.splitlines()
    for count in range(min(2, len(left) - 1, len(right) - 1), 0, -1):
        if left[-count:] == right[:count]:
            shared = " ".join(right[:count])
            return (substantial(shared) or sum(c.isalnum() for c in shared) >= 5) and any(
                c.isalnum() for line in right[count:] for c in line
            )
    # A sliding one-line window has no explicit line boundary. Require a
    # longer verbatim phrase and actual new content on both sides.
    if len(left) == len(right) == 1:
        before, after = old.split(), new.split()
        for count in range(min(12, len(before) - 1, len(after) - 1), 2, -1):
            if before[-count:] == after[:count]:
                return (sum(c.isalnum() for word in after[:count] for c in word) >= 10
                        and any(c.isalnum() for word in before[:-count] for c in word)
                        and any(c.isalnum() for word in after[count:] for c in word))
    return False


def _spans(rows, *, takes=False):
    spans = []
    last = -1
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("invalid cue")
        start, end, text = (row.get(k) for k in ("start_ms", "end_ms", "text"))
        if (type(start) is not int or type(end) is not int or not 0 <= start < end
                or start < last or (not takes and (not isinstance(text, str) or not text.strip()))):
            raise ValueError("invalid or unordered cue")
        last = start
        # A simultaneous display group has no stable first or last line.
        # Never borrow an arbitrary neighbor as the continuation of a roll.
        if (not takes and spans and start != rows[i - 1]["start_ms"]
                and (i < 2 or rows[i - 2]["start_ms"] != rows[i - 1]["start_ms"])
                and (i + 1 == len(rows) or (isinstance(rows[i + 1], dict)
                     and rows[i + 1].get("start_ms") != start))
                and _roll(rows[i - 1], row)):
            span = spans[-1]
            span.stop = i + 1
            span.end = end
            if span.duration > 12000 or span.stop - span.first > 16:
                span.issue = "long_roll"
        else:
            spans.append(_Span(i, i + 1, start, end))

    # A running maximum also catches a long line enclosing many short ones.
    outer = None
    for span in spans:
        if outer and span.start < outer.end:
            outer.issue = span.issue = "overlap"
        if not outer or outer.end < span.end:
            outer = span
    return spans


def _anchors(spans):
    """Unique duration or local cadence landmarks, with two bin origins."""
    table = {}
    for i, span in enumerate(spans):
        if span.issue:
            continue
        shape = [span.duration]
        if (0 < i < len(spans) - 1 and not spans[i - 1].issue and not spans[i + 1].issue):
            shape += [span.start - spans[i - 1].start, spans[i + 1].start - span.start]
        for origin in (0, 100):
            bins = tuple((v + origin) // 200 for v in shape)
            for key in {(origin, bins), (origin, bins[:1])}:
                table[key] = i if key not in table else None
    return table


def _estimate(left, right):
    if not left or not right:
        return None, 0
    if len(left) == len(right) and all(
        a.start == b.start and a.end == b.end for a, b in zip(left, right)
    ):
        return 0, 0

    if (len(left) == len(right) and all(a.start == b.start for a, b in zip(left, right))
            and Counter((s.start, s.end) for s in left) == Counter((s.start, s.end) for s in right)):
        return 0, 0

    a, b = _anchors(left), _anchors(right)
    votes = set()
    for key, i in a.items():
        j = b.get(key)
        if i is not None and j is not None and abs(left[i].duration - right[j].duration) <= 100:
            votes.add((i, j))
    # One physical cue gets at most one vote, regardless of bin origins.
    sources = Counter(i for i, j in votes)
    targets = Counter(j for i, j in votes)
    deltas = sorted(right[j].start - left[i].start for i, j in votes
                    if sources[i] == targets[j] == 1)
    if len(deltas) < 4:
        return None, len(deltas)
    middle = len(deltas) // 2
    total = deltas[middle] + deltas[(len(deltas) - 1) // 2]
    offset = abs(total) // 2 * (-1 if total < 0 else 1)
    support = sum(abs(d - offset) <= 100 for d in deltas)
    # A shorter second cut or sustained drift can hide behind a large majority.
    # Three displaced landmarks within one tolerance band veto a global clock.
    outliers = [d for d in deltas if abs(d - offset) > 100]
    competing = any(b - a <= 200 for a, b in zip(outliers, outliers[2:]))
    if competing or support < 4 or support * 4 < 3 * len(deltas) or abs(offset) > 120000:
        return None, support
    return offset, support


def _pairs(left, right, offset):
    """Linear join. A small boundary error may consume at most 20% of a cue."""
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        if a.issue:
            i += 1
            continue
        if b.issue:
            j += 1
            continue
        tolerance = min(100, a.duration // 5, b.duration // 5)
        ds, de = b.start - a.start - offset, b.end - a.end - offset
        if abs(ds) <= tolerance and abs(de) <= tolerance:
            yield i, j, ds, de
            i += 1
            j += 1
        elif ds >= 0:
            i += 1
        else:
            j += 1


def _identity_issue(rows, *, clues=False):
    """Compare explicit metadata in the same namespace, never infer a voice."""
    fields = ("speaker", "role_id", "voice_id")
    for field in fields + (("locale",) if clues else ()):
        values = [r.get(field) for r in rows if r.get(field) is not None]
        if any(not isinstance(v, str) or not v.strip() for v in values):
            return "invalid_" + field
        incomplete = clues and field in ("speaker", "locale") and 0 < len(values) < len(rows)
        if incomplete or len(set(values)) > 1:
            return field + "_mismatch"
    return None


def _earliest_ends(spans):
    """Suffix minima expose short calls hidden by a longer overlapping span."""
    ends = [s.end for s in spans]
    for i in range(len(ends) - 2, -1, -1):
        ends[i] = min(ends[i], ends[i + 1])
    return ends


def _extra_inside(span, others, pos, shift, earliest):
    # A proposed peer cannot overlap another peer on its own track. All
    # preceding spans end before it, and all following ones start after it.
    return ((pos > 0 and others[pos - 1].start >= span.start + shift)
            or (pos + 1 < len(others) and earliest[pos + 1] <= span.end + shift))


def _dense_calls(spans):
    dense = set()
    furthest = None
    for i, span in enumerate(spans):
        if span.duration > 250:
            continue
        if furthest is not None and span.start - spans[furthest].end <= 80:
            dense.update((furthest, i))
        if furthest is None or span.end > spans[furthest].end:
            furthest = i
    return dense


def _counts(spans, others, shift):
    """Count half-open overlaps, without enumerating dense Cartesian products."""
    if shift is None:
        return [None] * len(spans)
    starts = [s.start for s in others]
    ends = sorted(s.end for s in others)
    return [bisect_left(starts, s.end + shift) - bisect_right(ends, s.start + shift)
            for s in spans]


def _take_notes(rows, spans, others, shift, counts, opposite):
    multiple = [s for s, n in zip(others, opposite) if n and n > 1]
    shared = _counts(spans, multiple, shift)
    simultaneous = {t for t, group in groupby(rows, key=lambda row: row["start_ms"])
                    if _identity_issue(list(group)) in ("speaker_mismatch", "role_id_mismatch")}
    dense = _dense_calls(spans)
    notes = []
    ids = set()
    for i, (row, span) in enumerate(zip(rows, spans, strict=True)):
        key = row.get("id")
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("unique take IDs required per track")
        ids.add(key)
        flags = [span.issue] if span.issue else []
        invalid = _identity_issue([row])
        if invalid:
            flags.append(invalid)
        neighbors = spans[max(0, i - 1):i] + spans[i + 1:i + 2]
        if any(s.start == span.start for s in neighbors):
            flags.append("same_start")
            if span.start in simultaneous:
                flags.append("simultaneous_roles")
        if i in dense:
            flags.append("dense_calls")
        if "source_bounds" in row:
            bounds = row["source_bounds"]
            if not isinstance(bounds, dict):
                raise ValueError("invalid source_bounds")
            lo, hi, total = (bounds.get(k) for k in ("start_frame", "end_frame", "frames"))
            if (any(type(v) is not int for v in (lo, hi, total))
                    or not 0 <= lo <= hi <= total or total <= 0):
                raise ValueError("invalid source_bounds")
            if lo == hi:
                flags.append("empty_source")
            elif lo or hi < total:
                flags.append("trimmed_source")
        count = counts[i]
        if count and count > 1:
            flags.append("multiple_peers")
        if shared[i]:
            flags.append("shared_peer")
        notes.append({"id": key, "peer_count": count, "flags": flags,
                      "bounds_checked": "source_bounds" in row})
    return notes


def align_cues(source: list[dict], target: list[dict], *,
               offset_ms: int | None = None, take_review: bool = False) -> dict:
    """Suggest timing groups for one source and one target track.

    Positive offset means the target is later. Pass 0 for a known common clock.
    With no supplied offset, require identical clocks or corroborated landmarks.
    Each input position occurs once, either in a proposal or in its review list.
    take_review requires IDs and a supplied clock for any timing proposal.
    It never selects a take or verifies a voice.
    """
    if offset_ms is not None and type(offset_ms) is not int:
        raise ValueError("offset_ms must be an integer or None")
    if type(take_review) is not bool:
        raise ValueError("take_review must be boolean")
    left, right = _spans(source, takes=take_review), _spans(target, takes=take_review)
    support = 0
    mode = "supplied"
    if offset_ms is None and not take_review:
        offset_ms, support = _estimate(left, right)
        mode = "estimated" if support else "identical"
    pairs = list(_pairs(left, right, offset_ms)) if offset_ms is not None else []
    # Take windows are already placed. A repeated cadence cannot establish
    # the edit clock or justify turning independent calls into a rolling cue.
    if take_review:
        reverse = -offset_ms if offset_ms is not None else None
        lc, rc = _counts(left, right, offset_ms), _counts(right, left, reverse)
        left_notes = _take_notes(source, left, right, offset_ms, lc, rc)
        right_notes = _take_notes(target, right, left, reverse, rc, lc)
    elif pairs:
        left_ends, right_ends = _earliest_ends(left), _earliest_ends(right)
    kept = []
    for i, j, ds, de in pairs:
        a, b = left[i], right[j]
        first, second = source[a.first], target[b.first]
        issue = _identity_issue([first, second])
        if take_review:
            x, y = left_notes[i]["flags"], right_notes[j]["flags"]
            if not issue and not any(first.get(k) and second.get(k) for k in ("role_id", "speaker")):
                issue = "role_unverified"
            if issue:
                for flags in (x, y):
                    if issue not in flags:
                        flags.append(issue)
            if x or y:
                if not x:
                    x.append("peer_review")
                if not y:
                    y.append("peer_review")
                continue
        elif not issue and (_extra_inside(a, right, j, offset_ms, right_ends)
                            or _extra_inside(b, left, i, -offset_ms, left_ends)):
            issue = "split_interval"
        if issue:
            a.issue = b.issue = issue
            continue
        kept.append((i, j, ds, de))
    pairs = kept
    if mode == "estimated" and (
        len(pairs) < 4 or 4 * len(pairs) < 3 * max(len(left), len(right))
    ):
        offset_ms, pairs = None, []
    if offset_ms is None:
        mode = "unresolved"

    def review(spans, used, notes):
        pending = []
        for k, span in enumerate(spans):
            if k in used:
                continue
            reason = span.issue or ("clock_unresolved" if offset_ms is None else "no_unique_interval")
            if notes is not None:
                flags = notes[k]["flags"]
                if offset_ms is None:
                    flags.append("clock_unresolved")
                elif notes[k]["peer_count"] == 0:
                    flags.append("no_overlap")
                if not flags:
                    flags.append(reason)
                reason = flags[0]
            pending.append({"indices": span.indices(), "reason": reason})
        return pending

    result = {
        "offset_ms": offset_ms, "mode": mode, "support": support,
        "proposals": [{"source": left[i].indices(), "target": right[j].indices(),
                       "start_error_ms": ds, "end_error_ms": de}
                      for i, j, ds, de in pairs],
        "source_review": review(left, {p[0] for p in pairs}, left_notes if take_review else None),
        "target_review": review(right, {p[1] for p in pairs}, right_notes if take_review else None),
    }
    if take_review:
        result["take_review"] = {"basis": "timing_only", "source": left_notes, "target": right_notes}
    return result
