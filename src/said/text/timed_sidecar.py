"""Plain subtitle sidecars for a bound media transcript or its verified translation."""
import html
import json
import unicodedata

from said.dialogue.subtitles import parse_cues


def _clock(ms, separator):
    sec, frac = divmod(ms, 1000)
    minutes, sec = divmod(sec, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{sec:02}{separator}{frac:03}"


def _width(text):
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def lines(text, width=42):
    """Preserve intentional breaks. Prefer a phrase boundary near the midpoint."""
    original = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not original or len(text) > 16384 or "\x00" in text or "-->" in text:
        raise ValueError("Check subtitle wording")
    if len(original) != 1 or _width(original[0]) <= width:
        return original
    line = original[0]
    total = _width(line)
    candidates = []
    left = 0
    for i, c in enumerate(line[:-1], 1):
        left += _width(c)
        nxt = line[i]
        if not (nxt == " " or (ord(c) >= 0x3000 and ord(nxt) >= 0x3000)):
            continue
        if nxt in "。、！？）」』" or c in "（「『":
            continue
        right = total-left-int(nxt == " ")
        penalty = 10*max(0, max(left,right)-width) + abs(left-right)
        candidates.append((penalty - 5*(c in ".,!?…。、！？"), i))
    if not candidates:
        return original
    i = min(candidates)[1]
    return [line[:i], line[i:].lstrip()]


def render(payload, fmt):
    if fmt not in ("srt", "vtt"):
        raise ValueError("Unknown format")
    rows = json.loads(payload)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing cues")
    sep = "," if fmt == "srt" else "."
    blocks, check = [], []
    warnings = {"wide":0, "fast":0, "overlap":0}
    last = 0
    for i, row in enumerate(rows, 1):
        a,b = row["start_ms"],row["end_ms"]
        if type(a) is not int or type(b) is not int or not 0 <= a < b or not isinstance(row["text"], str):
            raise ValueError("Invalid timed cue")
        body = lines(row["text"])
        warnings["wide"] += int(len(body)>2 or any(_width(s)>42 for s in body))
        warnings["fast"] += int(len(" ".join(body))*1000 > 17*(b-a))
        warnings["overlap"] += int(a < last)
        last = max(last,b)
        wording = "\n".join(body)
        check.append((a,b,wording))
        blocks.append(f"{i}\n{_clock(a,sep)} --> {_clock(b,sep)}\n{html.escape(wording,quote=False)}")
    data = (("WEBVTT\n\n" if fmt=="vtt" else "")+"\n\n".join(blocks)+"\n").encode()
    parsed = parse_cues(data, "webvtt" if fmt=="vtt" else "srt")
    if [(r["start_ms"],r["end_ms"],r["text"]) for r in parsed] != check:
        raise ValueError("Cue round trip failed")
    return data, warnings
