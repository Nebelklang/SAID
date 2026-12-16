"""Diagnose early speech endings and reject unresolved transcript mismatches."""
import re


def norm_tokens(text, lang):
    pattern = r"[\u3400-\u9fff\uf900-\ufaff]|[A-Za-z0-9']+" if lang == "zh" else r"[\w']+"
    return re.findall(pattern, (text or "").casefold())


def ending_ok(script, heard, lang, n=2):
    """Conservative text-only check. Number and homophone ambiguities need review."""
    expected = norm_tokens(script, lang)
    return bool(expected) and expected[-n:] == norm_tokens(heard, lang)[-n:]


def speech_end_cut(y, sr):
    """Cut at the speech end (5-ms frames relative to the 95th percentile): the last frame above
    -25 dB is the speech end; a fall from above -30 dB in the 30 ms before to below -45 dB 10-30 ms after, by more than 28 dB,
    is a cut (natural decay takes 40 ms and more)."""
    import numpy as np
    x = np.asarray(y, dtype=np.float64)
    n = int(0.005 * sr)
    if len(x) < 40 * n:
        return {"speech_end_s": None, "before_db": None, "after_db": None, "cut": False}
    e = 20 * np.log10(np.sqrt(np.mean(x[:len(x) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)
    e = e - float(np.percentile(e, 95))
    i = int(np.where(e > -25)[0][-1])
    before = float(e[max(0, i - 5):i + 1].max())
    after = float(e[i + 2:i + 7].max()) if i + 2 < len(e) else -200.0
    return {"speech_end_s": round(i * 0.005, 3), "before_db": round(before, 1), "after_db": round(after, 1),
            "cut": before > -30 and after < -45 and before - after > 28}


HINT_USED = 0.95


CURES = {"budget_cut": "free_final_word", "translation_overrun": "shorten_text", "abrupt_cut": "reseed_or_continue",
         "missing_word": "new_seed", "recognition_error": "accept", "overrun": "shorten_text", "passed": "accept"}


def diagnose(script, heard, lang, y, sr, frames=None, budget=None, island_s=None, sounding_s=None, heard_second=None, too_long=1.25):
    """The cause of a failed (or passed) take and the cheapest cure.  Acoustic evidence first (speech_end_cut), ASR second.
    The cure for a cut by the length hint is the existing line recipe (the take's codes
    as teacher up to the last word, the last word free) - not a new seed and not only a bigger hint:
      cut at the end + whole length hint used  -> budget_cut (or translation_overrun if the take is already long)
      cut at the end + hint not used           -> abrupt_cut
      decaying end, ending missing in one ASR but present in a second ASR -> recognition_error
      decaying end, ending missing in both     -> missing_word
      complete but far longer than the island  -> overrun"""
    end = speech_end_cut(y, sr)
    cut = end["cut"]
    used = frames is not None and budget and frames >= HINT_USED * budget
    long_ = island_s is not None and sounding_s is not None and sounding_s > island_s * too_long + 0.3
    heard_ok = ending_ok(script, heard, lang)
    if cut:
        cause = ("translation_overrun" if long_ else "budget_cut") if used else "abrupt_cut"
    elif not heard_ok:
        cause = "recognition_error" if heard_second is not None and ending_ok(script, heard_second, lang) else "missing_word"
    elif long_:
        cause = "overrun"
    else:
        cause = "passed"
    return {"cause": cause, "remedy": CURES[cause], "speech_end": end, "budget_used": bool(used),
            "recognized_ending": heard_ok}
