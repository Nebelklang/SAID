"""Read-only evidence from dialogue.spoken_reference.show, never an ASR runner."""
from math import ceil, floor
import re

from .take_clues import compare_take_clues
from .take_timing import assess_take_timing


_IDS = ("line", "occurrence", "take", "locale")
_PINS = ("file_sha256", "window_pcm_sha256", "model_binding")
_CLOCK = ("frames", "sample_rate", "source_start_sample", "source_end_sample")


def _require(ok, reason="unbound spoken reference"):
    if not ok:
        raise ValueError(reason)


def _scope(s):
    _require(type(s) is dict and set(s) == set(_IDS + _PINS + _CLOCK))
    _require(all(type(s[k]) is str and s[k].strip() for k in _IDS))
    _require(all(type(s[k]) is str and re.fullmatch("[0-9a-f]{64}", s[k]) for k in _PINS))
    _require(all(type(s[k]) is int for k in _CLOCK))
    _require(s["sample_rate"] > 0 and 0 <= s["source_start_sample"] <
             s["source_end_sample"] <= s["frames"])


def _one(rows, **ids):
    _require(type(rows) is list and all(type(row) is dict for row in rows))
    matches = [row for row in rows if all(row.get(k) == v for k, v in ids.items())]
    _require(len(matches) == 1)
    return matches[0]


def _bound(view, s):
    line = view["line"]
    locale, take, occurrence = s["locale"], s["take"], s["occurrence"]
    _require(line["id"] == s["line"])
    use = _one(line["occurrences"], id=occurrence)
    audio = line["languages"][locale]["audio"]
    ref = _one(audio, id=take)
    selected = use.get("take", {}).get(locale)
    if selected is None:
        _require([r for r in audio if r.get("alternate", False) is False] == [ref])
    else:
        _require(selected == take)
    _require(ref["sha256"] == s["file_sha256"] and "timing_state" not in ref)
    item = _one(view["spoken_references"], locale=locale, take=take)
    uses = item["occurrences"]
    _require(type(uses) is list and all(type(v) is str for v in uses)
             and len(set(uses)) == len(uses) and occurrence in uses)
    source = item["source"]
    _require(source["sha256"] == s["file_sha256"] and "container" not in source
             and source["audio_content"] == "unclassified")
    _require(all(source[k] == s[k] for k in _PINS[1:]))
    _require(all(type(source[k]) is int and source[k] == s[k] for k in _CLOCK[1:]))
    _require(source["word_coordinates"] == "window_relative_samples")
    hz, start, end = (s[k] for k in _CLOCK[1:])
    if "speech_samples" in ref:
        method = "native_pcm_samples"
        native = ref["speech_samples"]
        _require("speech" not in ref and "clip" not in ref and type(native) is dict
                 and all(type(x) is int for x in native.values())
                 and native == dict(sample_rate=hz, start_sample=start, end_sample=end))
    else:
        method = "declared_pcm_sample_range"
        lo, hi = ref["speech"]["start_ms"], ref["speech"]["end_ms"]
        _require(type(lo) is int and type(hi) is int and 0 <= lo < hi)
        origin = 0
        if "clip" in ref:
            origin, stop = ref["clip"]["start_ms"], ref["clip"]["end_ms"]
            _require(type(origin) is int and type(stop) is int and 0 <= origin <= stop - hi)
        _require((origin + lo) * hz // 1000 == start and ((origin + hi) * hz + 999) // 1000 == end)
    _require(source["methods"] == {"window": method, "words": "asr_estimated"})
    return item


def _word(row, length):
    _require(type(row) is dict and set(row) == {"start_sample", "end_sample", "text"},
             "invalid word fields")
    a, b, text = row["start_sample"], row["end_sample"], row["text"]
    _require(type(a) is int and type(b) is int and 0 <= a < b <= length
             and type(text) is str and text.strip(), "invalid word interval or text")
    return a, b, text


def _words(rows, length):
    _require(type(rows) is list, "expected word list")
    return [_word(row, length) for row in rows]


def _evidence(view, current, confirmed):
    _scope(current)
    item = _bound(view, current)
    origin = current["source_start_sample"]
    words = _words(item["words"], current["source_end_sample"] - origin)
    absolute = [(origin + a, origin + b, text) for a, b, text in words]
    trusted = set()
    if confirmed is not None:
        _require(type(confirmed) is dict and set(confirmed) == {"scope", "words"})
        _scope(confirmed["scope"])
        _require(confirmed["scope"] == current, "stale confirmation")
        checked = _words(confirmed["words"], current["frames"])
        trusted = set(checked)
        _require(len(trusted) == len(checked) and trusted.issubset(absolute),
                 "stale or duplicate confirmation")
    issue = None
    if item.get("review_required", False) is not False or item.get("reason"):
        issue = "upstream_review"
    elif not words:
        issue = "no_word_times"
    elif any(a[1] > b[0] for a, b in zip(words, words[1:])):
        issue = "overlap_or_order"
    else:
        texts = [w[2] for w in words]
        _require(type(item["text"]) is str)
        forms = {" ".join(texts)}
        if current["locale"].split("-")[0].lower() in {"ja", "zh", "ko"}:
            forms.add("".join(texts))
        if any(len(text.split()) != 1 for text in texts):
            issue = "multiple_tokens"
        elif item["text"].strip() not in forms:
            issue = "transcript_mismatch"
        elif any(a == b == c == d for a, b, c, d in zip(texts, texts[1:], texts[2:], texts[3:])):
            issue = "repetition"
    return absolute, trusted, issue


def inspect_take_words(view, current, *, offset_s, rate, cut_ms, confirmed=None, clues=None):
    """Use separate trusted confirmations in absolute source samples, never ASR flags.

    current pins the selected recording and recognition window independently.
    The caller must authenticate the confirmation source. No record is written.
    """
    return _inspect(view, current, offset_s, rate, cut_ms, confirmed, clues, False)


def _inspect(view, current, offset_s, rate, cut_ms, confirmed, clues, cut_details, rounded_fps=None, source_seek_s=None):
    try:
        words, trusted, issue = _evidence(view, current, confirmed)
    except (KeyError, AttributeError, TypeError, IndexError) as exc:
        raise ValueError("malformed spoken reference") from exc
    hz = current["sample_rate"]
    placement = dict(offset_s=offset_s, rate=rate, cut_ms=cut_ms,
                     frames=current["frames"], sample_rate=hz, rounded_fps=rounded_fps,
                     source_seek_s=source_seek_s)
    source = assess_take_timing(**placement)["source"]
    report = {"source": source, "issue": issue, "confirmed": [], "weak": [], "equal": []}
    dialogue = []
    for i, word in enumerate(words):
        start, end, text = word
        key = str(i)
        entry = dict(id=key, start_sample=start, end_sample=end, text=text)
        weak = bool(issue) or word not in trusted
        if not weak or cut_details:
            span = dict(start_sample=start, end_sample=end, sample_rate=hz)
            entry["timing"] = assess_take_timing(
                **placement, speech_samples=span, sample_margins=cut_details
            )["speech"]
        if weak:
            report["weak"].append({**entry, "reason": issue or "asr_estimated"})
            continue
        report["confirmed"].append(entry)
        if clues is None:
            continue
        timing = entry["timing"]
        # Contract inward, never enlarge a word to fabricate a millisecond overlap.
        lo, hi = ceil(timing["start_ms"]), floor(timing["end_ms"])
        if timing["state"] == "contained" and lo < hi:
            dialogue.append(dict(id=key, start_ms=lo, end_ms=hi, text=text))
    # Omitting even one candidate can turn a repetition into a false unique match.
    report["lexical_issue"] = None
    if clues is not None:
        # Legacy untagged clues use the caller's single-language contract.
        # Dropping conflicting rows would manufacture unique word matches.
        _require(isinstance(clues, list) and all(isinstance(row, dict) for row in clues),
                 "expected a list of clues")
        if any(row.get("locale", current["locale"]) != current["locale"] for row in clues):
            report["lexical_issue"] = "locale_mismatch"
        elif not words or len(dialogue) != len(words):
            report["lexical_issue"] = "incomplete_word_evidence"
        else:
            for window in compare_take_clues(clues, dialogue):
                if window["issue"]:
                    report["lexical_issue"] = "unresolved_window"
                report["equal"].extend(window["equal"])
    return report



def summarize_take_cut(view, current, *, offset_s=None, rate, cut_ms, confirmed=None,
                       rounded_fps=None, source_seek_s=None):
    """Report only affected words, bound to this exact placement and source.

    Confirmation is external. An ASR-only interval can never prove a cut.
    Missing ASR is distinct from an examined window with no detected cuts.
    """
    placement = dict(offset_s=offset_s, rate=rate, cut_ms=cut_ms)
    if source_seek_s is not None:
        placement = dict(source_seek_s=source_seek_s, rate=rate, cut_ms=cut_ms)
    if rounded_fps is not None:
        placement["rounded_fps"] = rounded_fps
    summary = dict(scope=None, placement=None, issue=None, confirmed_count=0,
                   estimated_count=0, confirmed_cuts=[], possible_cuts=[])
    if view is None or (isinstance(view, dict) and view.get("spoken_references", []) == []):
        _require(confirmed is None, "confirmation without spoken reference")
        summary["issue"] = "no_spoken_reference"
        return summary
    report = _inspect(view, current, offset_s, rate, cut_ms, confirmed, None, True, rounded_fps, source_seek_s)
    summary.update(scope=current.copy(), placement=placement, issue=report["issue"],
                   confirmed_count=len(report["confirmed"]), estimated_count=len(report["weak"]))
    for group in ("confirmed", "weak"):
        for word in report[group]:
            timing = word["timing"]
            state = timing["state"]
            if state == "contained":
                continue
            row = {k: word[k] for k in ("id", "text", "start_sample", "end_sample")}
            row.update(state=state, head_margin_samples=timing["head_margin_samples"],
                       tail_margin_samples=timing["tail_margin_samples"])
            if group == "weak" or state == "boundary_review":
                row["reason"] = word.get("reason", "boundary_review")
                summary["possible_cuts"].append(row)
            else:
                summary["confirmed_cuts"].append(row)
    summary["possible_cuts"].sort(key=lambda row: int(row["id"]))
    return summary
