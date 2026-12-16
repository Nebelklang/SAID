"""Transfer voiced target pitch using independent text alignment."""

import math

VOICED_SHARE = 0.4            # clear + breathy: below this a word has no reliable pitch
SHIFT_LIMIT_ST = 8.0          # beyond this the target is more likely a measurement error than acting


def check(alignment, n_en, n_de):
    problems = []
    for key, value in alignment.items():
        if not str(key).isdigit() or not 0 <= int(key) < n_de:
            problems.append(f"German index out of range: {key}")
        if not isinstance(value, list) or any(not isinstance(i, int) or not 0 <= i < n_en for i in value):
            problems.append(f"English indices out of range for German word {key}: {value}")
    return problems


def voiced(word):
    return bool(word.get("f0_hz")) and (word.get("clear") or 0) + (word.get("breathy") or 0) >= VOICED_SHARE


def targets(alignment, en, de, unsure=(), shift_limit_st=SHIFT_LIMIT_ST):
    problems = check(alignment, len(en), len(de))
    if problems:
        raise ValueError("; ".join(problems))
    unsure = set(unsure)
    rows = []
    for j, word in enumerate(de):
        anchors = alignment.get(str(j), [])
        row = {"index": j, "word": word.get("group") or word.get("word"), "start_s": word["start_s"], "end_s": round(word["start_s"] + word["duration_s"], 3),
               "anchors": anchors, "anchor_words": [en[i].get("group") or en[i].get("word") for i in anchors], "shift_st": 0.0, "target_hz": None, "reason": None}
        sound = [en[i] for i in anchors if voiced(en[i])]
        if not anchors:
            row["reason"] = "no matching source word"
        elif j in unsure:
            row["reason"] = "uncertain alignment"
        elif not voiced(word):
            row["reason"] = "target word without reliable pitch"
        elif not sound:
            row["reason"] = "source words without reliable pitch"
        else:
            weight = sum(w["duration_s"] for w in sound)
            target = math.exp(sum(w["duration_s"] * math.log(w["f0_hz"]) for w in sound) / weight)
            shift = 12 * math.log2(target / word["f0_hz"])
            row["target_hz"] = round(target, 1)
            if abs(shift) > shift_limit_st:
                row["reason"] = f"shift of {shift:+.1f} semitones exceeds the limit"
            else:
                row["shift_st"] = round(shift, 2)
        rows.append(row)
    return rows


def word_offsets(rows):
    return [(r["start_s"], r["end_s"], r["shift_st"]) for r in rows if r["shift_st"]]
