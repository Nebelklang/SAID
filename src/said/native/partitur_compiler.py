"""Select and assemble matching sections of authorized voice takes."""


SILENCE_DB = 35.0      # a cut frame lies this far below the take's peak frame level
LEVEL_MATCH_DB = 3.0


def frame_db(y, sr, hop_s=0.02):
    import numpy as np
    n = int(hop_s * sr)
    return np.array([20 * np.log10(np.sqrt(np.mean(y[i:i + n] ** 2)) + 1e-12) for i in range(0, max(len(y) - n, 1), n)])


def quiet_point(y, sr, a, b, voiced_at=None, hop_s=0.02):
    """Quietest frame between a and b seconds that is silent (peak - SILENCE_DB) and unvoiced; (time_s, level_below_peak) or None."""
    db = frame_db(y, sr, hop_s)
    top = db.max()
    best = None
    for i in range(max(int(a / hop_s), 0), min(int(b / hop_s), len(db))):
        t = i * hop_s + hop_s / 2
        if db[i] > top - SILENCE_DB or (voiced_at is not None and voiced_at(t)):
            continue
        if best is None or db[i] < best[1]:
            best = (t, float(db[i]))
    return None if best is None else (round(best[0], 3), round(best[1] - top, 1))


def section_bounds(y, sr, words, groups, voiced_at=None):
    """Cut points between word groups: groups = list of word counts per section (e.g. [1, 2, 3]).  The cut is searched
    from 0.15 s before the end of a group's last word to 0.15 s after the next group's first word starts.  None if any
    boundary has no silent, unvoiced point (then this take can not give or take a section there)."""
    cuts, k = [], 0
    for size in groups[:-1]:
        k += size
        last, nxt = words[k - 1], words[k]
        a = last["start_s"] + last["duration_s"] - 0.15
        b = nxt["start_s"] + 0.15
        point = quiet_point(y, sr, a, b, voiced_at)
        if point is None:
            return None
        cuts.append(point)
    return cuts


def section_score(orig_words, take_words):
    """Distance of one section (lists of per-word rows with 'continuity' and 'measurement') from the original's section."""
    import numpy as np
    relapse = False
    dist = 0.0
    for o, t in zip(orig_words, take_words):
        oc, tc, om, tm = o["continuity"], t["continuity"], o["measurement"], t["measurement"]
        if not (oc and tc and om and tm):
            dist += 1.0
            continue
        if oc["neutral_fraction"] <= 0.2 and tc["neutral_fraction"] >= oc["neutral_fraction"] + 0.15 and \
                tc["longest_neutral_s"] >= max(0.2, oc["longest_neutral_s"] + 0.1):
            relapse = True
        dist += abs(tc["voiced_fraction"] - oc["voiced_fraction"])
        dist += abs(tc["neutral_fraction"] - oc["neutral_fraction"])
        so, st = om.get("pitch_spread_st"), tm.get("pitch_spread_st")
        if so and st is not None:
            dist += abs(min(st, so) - so) / max(so, 0.5)      # more movement than the original is no gain
        dist += abs(np.log(max(tm["duration_s"], 0.05) / max(om["duration_s"], 0.05)))
    return {"regression": relapse, "distance": round(float(dist), 3)}


def judge(original_rows, take_rows, groups):
    """Per-section scores of one take.  *_rows: per-word dicts {'measurement', 'continuity'} in anchor order."""
    out, k = [], 0
    for size in groups:
        out.append(section_score(original_rows[k:k + size], take_rows[k:k + size]))
        k += size
    return out


def silence_inside(spans, a, b):
    """Seconds of silence between speech spans inside [a, b] (spans: [[start, end], ...] of speech islands)."""
    inside = [(max(s, a), min(e, b)) for s, e in spans if e > a and s < b]
    if not inside:
        return round(b - a, 3)
    gaps = sum(max(inside[i + 1][0] - inside[i][1], 0.0) for i in range(len(inside) - 1))
    return round(gaps, 3)


def choose(original_rows, candidates, groups, original_levels=None, db_per_unit=6.0, original_pauses=None, s_per_unit=0.25):
    """candidates: {name: {'rows': per-word rows, 'cuts': section_bounds(...) or None, 'levels': section levels}}.
    Best donor per section, lexicographic (no relapse first, then distance).  A donor is only eligible for a section
    whose boundaries it can provide (cuts not None).  With original_pauses (silence inside each section of the original,
    silence_inside) a donor whose section pauses where the original flows on loses one unit per s_per_unit seconds of
    mismatch: its phrase structure would break lip sync.  With original_levels (active level per section of the original)
    the donor's own level relation to its first section is compared with the original's: every db_per_unit dB of
    mismatch counts one unit, so a donor that has the original's loudness shape wins over one that would need gain."""
    picks = []
    scored = {n: judge(original_rows, c["rows"], groups) for n, c in candidates.items() if c.get("cuts") is not None}
    if original_levels is not None:
        for n in scored:
            lv = candidates[n].get("levels")
            if not lv:
                continue
            for s in range(1, len(groups)):
                miss = abs((lv[s] - lv[0]) - (original_levels[s] - original_levels[0]))
                scored[n][s] = {**scored[n][s], "distance": round(scored[n][s]["distance"] + miss / db_per_unit, 3), "level_error_db": round(miss, 1)}
    if original_pauses is not None:
        # breath groups: a section that pauses where the original flows on (or the other way round) can not be lip-synchronous
        for n in scored:
            ps = candidates[n].get("pauses")
            if not ps:
                continue
            for s in range(len(groups)):
                miss = abs(ps[s] - original_pauses[s])
                scored[n][s] = {**scored[n][s], "distance": round(scored[n][s]["distance"] + miss / s_per_unit, 3), "pause_error_s": round(miss, 2)}
    for s in range(len(groups)):
        ranked = sorted(scored, key=lambda n: (scored[n][s]["regression"], scored[n][s]["distance"]))
        if not ranked:
            raise ValueError("no donor provides the section boundaries")
        picks.append({"section": s, "donors": ranked[0], **scored[ranked[0]][s],
                      "alternatives": [(n, scored[n][s]["regression"], scored[n][s]["distance"]) for n in ranked[1:3]]})
    return picks


def active_db(y, n=960):
    """Mean level of the sounding blocks (within 30 dB of the loudest block)."""
    import numpy as np
    levels = np.array([20 * np.log10(np.sqrt(np.mean(y[i:i + n] ** 2)) + 1e-12) for i in range(0, max(len(y) - n, 1), n)])
    return float(np.mean(levels[levels > levels.max() - 30]))


def assemble(parts, sr, fade_s=0.02):
    """parts: [(audio, start_s, end_s, target_rel_db)] in order; consecutive parts meet at their cut times, which must lie
    in silence.  A 'fade_s' cross-fade inside the silence.  target_rel_db is the level the part should have relative to the
    first part, taken from the ORIGINAL's sections (a whispered section stays quieter); None means 0.  A part is matched
    only when it misses that target by more than LEVEL_MATCH_DB (logged).  Returns (audio, log)."""
    import numpy as np
    fade = int(fade_s * sr)
    log, out, ref_level = [], None, None
    for k, part in enumerate(parts):
        y, a, b = part[:3]
        rel = part[3] if len(part) > 3 and part[3] is not None else 0.0
        seg = np.asarray(y[int(a * sr):int(b * sr) + (fade if k < len(parts) - 1 else 0)], dtype=np.float64).copy()
        level = active_db(seg)
        gain = 0.0
        if ref_level is None:
            ref_level = level
        elif abs(level - (ref_level + rel)) > LEVEL_MATCH_DB:
            gain = ref_level + rel - level
            seg *= 10 ** (gain / 20)
        log.append({"part": k, "from_s": a, "until_s": b, "level_db": round(level, 1), "target_relative_db": round(rel, 1), "adjustment_db": round(gain, 1)})
        if out is None:
            out = seg
        else:
            w = np.linspace(1, 0, fade)
            out[-fade:] = out[-fade:] * w + seg[:fade] * (1 - w)
            out = np.concatenate([out, seg[fade:]])
    return out, log
