"""Match voice-group pitch and energy with optional Praat processing."""

import math

MAX_SHIFT_ST = 8.0
RANGE_LIMITS = (0.5, 1.6)
MAX_GAIN_DB = 6.0


def semitones(a, b):
    return 12.0 * math.log2(a / b)


def plan(donor, original, strength=1.0):
    """Per group {"shift_st", "range", "gain_db"} from two measurements of the same groups.

    donor / original: {"median_hz", "level_db", "inner_spread_st", "groups": [{"median_hz" | None, "level_db"}]}."""
    if len(donor["groups"]) != len(original["groups"]):
        raise ValueError("donor and original need the same number of groups")
    out = []
    for d, o in zip(donor["groups"], original["groups"]):
        shift, scale = 0.0, 1.0
        if d["median_hz"] and o["median_hz"]:
            wanted = semitones(o["median_hz"], original["median_hz"])
            have = semitones(d["median_hz"], donor["median_hz"])
            shift = max(-MAX_SHIFT_ST, min(MAX_SHIFT_ST, strength * (wanted - have)))
            # one range factor for the line: the spread inside a single short group is too noisy to trust
            if donor.get("inner_spread_st") and original.get("inner_spread_st") and donor["inner_spread_st"] > 0.2:
                scale = max(RANGE_LIMITS[0], min(RANGE_LIMITS[1], (original["inner_spread_st"] / donor["inner_spread_st"]) ** strength))
        gain = strength * ((o["level_db"] - original["level_db"]) - (d["level_db"] - donor["level_db"]))
        out.append({"shift_st": shift, "range": round(scale, 3), "gain_db": round(max(-MAX_GAIN_DB, min(MAX_GAIN_DB, gain)), 2)})
    # the voice keeps its own middle: the shifts are centred over the voiced time of the groups.  Without this the
    # whole line moves, even when only a few groups should be accented.
    weights = [d.get("voiced_s", 1.0) if d["median_hz"] and o["median_hz"] else 0.0 for d, o in zip(donor["groups"], original["groups"])]
    if sum(weights) > 0:
        centre = sum(w * step["shift_st"] for w, step in zip(weights, out)) / sum(weights)
        for w, step in zip(weights, out):
            if w:
                step["shift_st"] -= centre
    for step in out:
        step["shift_st"] = round(step["shift_st"], 2)
    return out


def measure(pcm, rate, groups, parselmouth, until=None):
    """Median pitch, pitch spread and level per group [(start_s, end_s)], and over all groups together."""
    import numpy as np
    snd = parselmouth.Sound(pcm.astype(np.float64), rate)
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=70, pitch_ceiling=500)
    f0, times = pitch.selected_array["frequency"], pitch.xs()
    level = lambda a, b: 20 * math.log10(float(np.sqrt(np.mean(pcm[int(a * rate):max(int(b * rate), int(a * rate) + 1)] ** 2))) + 1e-9)
    rows, voiced_all, spans, inner = [], [], [], []
    for a, b in groups:
        if until is not None:
            b = min(b, until)
        if b - a < 0.03:
            rows.append({"median_hz": None, "spread_st": None, "level_db": -120.0})
            continue
        v = f0[(times >= a) & (times < b) & (f0 > 0)]
        med = float(np.median(v)) if len(v) >= 5 else None
        rows.append({"median_hz": med, "spread_st": float(np.std(12 * np.log2(v / med))) if med else None, "level_db": level(a, b),
                     "voiced_s": round(len(v) * 0.01, 2)})
        voiced_all.append(v)
        if med:
            inner.append(12 * np.log2(v / med))
        spans.append(pcm[int(a * rate):int(b * rate)])
    voiced = np.concatenate(voiced_all) if voiced_all else np.zeros(0)
    if len(voiced) < 5:
        raise ValueError("no voiced speech in the groups")
    joined = np.concatenate(spans)
    return {"median_hz": float(np.median(voiced)), "inner_spread_st": float(np.std(np.concatenate(inner))) if inner else None, "level_db": 20 * math.log10(float(np.sqrt(np.mean(joined ** 2))) + 1e-9), "groups": rows}


def apply(pcm, rate, groups, steps, medians, parselmouth, until=None):
    """Guide with the planned register, range and level per group (one Praat pass; duration unchanged)."""
    import numpy as np
    from parselmouth.praat import call
    snd = parselmouth.Sound(pcm.astype(np.float64), rate)
    manip = call(snd, "To Manipulation", 0.01, 70, 500)
    tier = call(manip, "Extract pitch tier")
    n = call(tier, "Get number of points")
    points = [(call(tier, "Get time from index", i), call(tier, "Get value at index", i)) for i in range(1, n + 1)]
    call(tier, "Remove points between", 0, snd.get_total_duration())
    spans = [(a, min(b, until) if until is not None else b) for a, b in groups]
    for t, hz in points:
        for (a, b), step, med in zip(spans, steps, medians):
            if a <= t < b and med:
                hz = med * 2 ** ((step["shift_st"] + step["range"] * semitones(hz, med)) / 12)
                break
        call(tier, "Add point", t, hz)
    call([tier, manip], "Replace pitch tier")
    out = call(manip, "Get resynthesis (overlap-add)").values[0].astype(np.float32)
    gain = np.ones(len(out), dtype=np.float32)
    for (a, b), step in zip(spans, steps):
        gain[int(a * rate):int(b * rate)] = 10 ** (step["gain_db"] / 20)
    k = int(0.02 * rate) | 1
    gain = np.convolve(np.pad(gain, k // 2, mode="edge"), np.hanning(k) / np.hanning(k).sum(), mode="valid")[:len(out)]
    out = out * gain
    peak = float(np.max(np.abs(out)))
    return out * (0.98 / peak) if peak > 0.98 else out


# ---------------------------------------------------------------------------------------------------------------
# Contour transfer.  Median and range per group do not describe a performance: two takes with the same median and
# the same range can rise where the other drops.  Here the course inside every speech group is carried over:
# where the pitch moves and how fast, where the accent sits, how the level swells.  Time inside a group is not
# stretched evenly from start to end: the accent of the original (its most prominent voiced stretch) is laid on
# the accent of the German group, so the movement towards the stress and away from it stays what it was.
# Unvoiced frames (whisper, voiceless consonants) get no pitch; their level course is still carried over.

HOP = 0.01
MAX_CONTOUR_ST = 7.0
MAX_CONTOUR_DB = 4.0


def tracks(pcm, rate, parselmouth):
    """10 ms tracks: pitch in semitones around the line's median (nan = unvoiced) and level in dB around the line's level."""
    import numpy as np
    snd = parselmouth.Sound(pcm.astype(np.float64), rate)
    pitch = snd.to_pitch(time_step=HOP, pitch_floor=70, pitch_ceiling=500)
    n = int(len(pcm) / rate / HOP)
    t = (np.arange(n) + 0.5) * HOP
    f0 = pitch.selected_array["frequency"][np.clip(np.searchsorted(pitch.xs(), t), 0, len(pitch.xs()) - 1)]
    hop = int(HOP * rate)
    level = 10 * np.log10(np.mean(pcm[:n * hop].reshape(n, hop).astype(np.float64) ** 2, axis=1) + 1e-12)
    active = level > level.max() - 35
    voiced = (f0 > 0) & active
    if voiced.sum() < 5:
        raise ValueError("no voiced speech")
    median = float(np.median(f0[voiced]))
    st = np.where(voiced, 12 * np.log2(np.where(voiced, f0, median) / median), np.nan)
    return {"st": st, "level": level - float(np.mean(level[active])), "active": active, "median_hz": median}


def accent(track, a, b):
    """Time of the most prominent voiced stretch between a and b: level and pitch height together, smoothed over 70 ms."""
    import numpy as np
    ia, ib = int(a / HOP), min(int(b / HOP), len(track["st"]))
    if ib - ia < 3:
        return (a + b) / 2
    st = track["st"][ia:ib]
    score = np.where(np.isnan(st), -1e3, track["level"][ia:ib] + 1.5 * np.nan_to_num(st))
    score = np.convolve(score, np.ones(7) / 7, mode="same")
    if np.max(score) <= -500:
        return (a + b) / 2
    top = np.flatnonzero(score >= np.max(score) - 0.5)   # a held accent counts from its middle, not its first frame
    return a + (float(np.mean(top)) + 0.5) * HOP


def contour_plan(donor, original, donor_groups, original_groups, strength=0.7, until=None):
    """Per 10 ms frame of the donor: semitones to add (nan-free; 0 where either side is unvoiced) and dB to add.

    Inside each group the donor's time is mapped to the original's piecewise: start-accent, accent-end."""
    import numpy as np
    n = len(donor["st"])
    shift, gain, anchors = np.zeros(n), np.zeros(n), []
    # level is compared at the scale of syllables (200 ms), not frame by frame: a vowel against a fricative of the
    # other language is no dynamic accent (measured: frame-wise gains ran into the +-6 dB limit)
    slow = np.hanning(21) / np.hanning(21).sum()
    d_level, o_level = np.convolve(donor["level"], slow, mode="same"), np.convolve(original["level"], slow, mode="same")
    for (da, db), (oa, ob) in zip(donor_groups, original_groups):
        if until is not None:
            db = min(db, until)
        if db - da < 0.03 or ob - oa < 0.03:
            continue
        dacc, oacc = accent(donor, da, db), accent(original, oa, ob)
        anchors.append({"donor_s": round(dacc, 2), "original_s": round(oacc, 2)})
        for i in range(int(da / HOP), min(int(db / HOP), n)):
            t = (i + 0.5) * HOP
            if t <= dacc:
                u = oa + (t - da) / max(dacc - da, 1e-3) * (oacc - oa)
            else:
                u = oacc + (t - dacc) / max(db - dacc, 1e-3) * (ob - oacc)
            j = min(max(int(u / HOP), 0), len(original["st"]) - 1)
            if not np.isnan(donor["st"][i]) and not np.isnan(original["st"][j]):
                shift[i] = strength * (original["st"][j] - donor["st"][i])
            if donor["active"][i] and original["active"][j]:
                gain[i] = strength * (o_level[j] - d_level[i])
    k = np.hanning(9) / np.hanning(9).sum()   # 90 ms: follow movements, not jitter of single frames
    shift = np.clip(np.convolve(shift, k, mode="same"), -MAX_CONTOUR_ST, MAX_CONTOUR_ST)
    gain = np.clip(np.convolve(gain, k, mode="same"), -MAX_CONTOUR_DB, MAX_CONTOUR_DB)
    voiced = ~np.isnan(donor["st"])
    if voiced.any():
        shift[voiced] -= float(np.mean(shift[voiced]))   # the voice keeps its own middle
    return {"shift_st": shift, "gain_db": gain, "accents": anchors}


def apply_contour(pcm, rate, result, parselmouth):
    """Guide with the planned pitch and level course (one Praat pass; duration unchanged)."""
    import numpy as np
    from parselmouth.praat import call
    snd = parselmouth.Sound(pcm.astype(np.float64), rate)
    manip = call(snd, "To Manipulation", 0.01, 70, 500)
    tier = call(manip, "Extract pitch tier")
    n = call(tier, "Get number of points")
    points = [(call(tier, "Get time from index", i), call(tier, "Get value at index", i)) for i in range(1, n + 1)]
    call(tier, "Remove points between", 0, snd.get_total_duration())
    shift = result["shift_st"]
    for t, hz in points:
        call(tier, "Add point", t, hz * 2 ** (float(shift[min(int(t / HOP), len(shift) - 1)]) / 12))
    call([tier, manip], "Replace pitch tier")
    out = call(manip, "Get resynthesis (overlap-add)").values[0].astype(np.float32)
    gain = np.interp(np.arange(len(out)) / rate, (np.arange(len(result["gain_db"])) + 0.5) * HOP, result["gain_db"])
    out = out * (10 ** (gain / 20)).astype(np.float32)
    peak = float(np.max(np.abs(out)))
    return out * (0.98 / peak) if peak > 0.98 else out


def contour_distance(take, original, take_groups, original_groups, until=None):
    """How far a take's course is from the original's, group by group with accent on accent: RMS of the pitch
    difference in semitones (the voice's own middle removed) and of the level difference in dB at syllable scale."""
    import numpy as np
    r = contour_plan(take, original, take_groups, original_groups, strength=1.0, until=until)
    voiced = (~np.isnan(take["st"])) & (r["shift_st"] != 0)
    active = take["active"] & (r["gain_db"] != 0)
    return {"pitch_rms_st": round(float(np.sqrt(np.mean(r["shift_st"][voiced] ** 2))), 2) if voiced.sum() > 5 else None,
            "level_rms_db": round(float(np.sqrt(np.mean(r["gain_db"][active] ** 2))), 2) if active.sum() > 5 else None}
