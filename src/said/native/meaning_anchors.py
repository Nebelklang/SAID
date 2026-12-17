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


# Small EN/DE seed lexicon. Match whole expressions, including inflected forms.
_ENDINGS = (
    (("cataract", "cataracts"), ("grauer star", "grauem star", "grauen star", "graue star", "katarakt", "katarakte")),
    (("heart attack",), ("herzinfarkt",)),
    (("high blood pressure",), ("bluthochdruck", "hohem blutdruck", "hohen blutdruck")),
    (("emergency room",), ("notaufnahme",)),
    (("traffic lights", "traffic light"), ("ampel","ampeln")),
    (("living room",), ("wohnzimmer",)),
    (("police station",), ("polizeiwache", "polizeirevier")),
    (("train station", "railway station"), ("bahnhof",)),
    (("right now",), ("sofort", "jetzt gleich")),
    (("no way",), ("auf keinen fall", "niemals")),
    (("very cold",), ("sehr kalt",)),
)


def spoken_german(source, draft):
    """Shorten matching comparison clauses only when both sides agree on kinship and condition."""
    import re
    # Keep possessives, negations, and names in unrelated constructions untouched.
    english = re.fullmatch(r"(.+?) than my (grandmother|grandma|abuela|grandfather|grandpa|abuelo),? and (she|he) has (cataracts|high blood pressure)[.!]?",source.strip(),re.I)
    german = re.fullmatch(r"([^,;.!?]+?) als mein(?:e)? (Oma|Großmutter|Opa|Großvater),? und (sie|er) hat (Katarakt(?:e)?|grauen Star|Bluthochdruck|hohen Blutdruck)([.!]?)",draft.strip(),re.I)
    if not english or not german:
        return draft
    female=english[2].lower() in {"grandmother","grandma","abuela"}
    if (female!=(english[3].lower()=="she") or female!=(german[3].lower()=="sie")
            or female!=(german[2].lower() in {"oma","großmutter"})):
        return draft
    if not ending_pair(source,draft):
        return draft
    condition="grauem Star" if english[4].lower()=="cataracts" else "Bluthochdruck"
    return german[1]+" als "+("Oma" if female else "Opa")+" mit "+condition+german[5]


def verified_ending(source, target, model, language):
    """Confirm a unique suffix by forward and back translation, without guessing word order."""
    import re
    import unicodedata

    def norm(text):
        return " ".join(unicodedata.normalize("NFC", text).casefold().split()).strip(" .!?。！？")
    def suffixes(text):
        tokens = list(re.finditer(r"[^\W_]+", text))
        if len(tokens)<2:
            return {}
        parts = [text[t.start():tokens[-1].end()] for t in tokens[-4:] if t != tokens[0]]
        return {norm(p):p for p in parts if len(p)<=80 and norm(text).count(norm(p))==1}
    src, dst = suffixes(source), suffixes(target)
    if not src or not dst:
        return None
    translations = model.translate(list(src.values()),source_language=language)
    pairs = [(x,dst[norm(y)]) for x,y in translations.items() if norm(y) in dst]
    if not pairs:
        return None
    reverse = model.translate(list(dict.fromkeys(y for x,y in pairs)),
                              source_language="deu_Latn",target_language=language)
    verified = [(x,y) for x,y in pairs if norm(reverse.get(y,""))==norm(x)]
    if not verified:
        return None
    x,y = max(verified,key=lambda pair:len(pair[0]))
    if any(not norm(y).endswith(norm(b)) for _,b in verified):
        return None
    return [x,y]


def ending_pair(source, target, glossary=()):
    """Return one unambiguous bilingual suffix. Do not guess from position alone."""
    import re
    def suffix(text, phrase):
        hits = list(re.finditer(r"(?<!\w)"+re.escape(phrase)+r"(?!\w)", text, re.I))
        if len(hits)==1 and not re.search(r"\w", text[hits[0].end():]):
            return hits[0].group()
    for pairs in (glossary, [(x,y) for left,right in _ENDINGS for x in left for y in right]):
        found = {(a,b) for x,y in pairs for a in [suffix(source,x)] if a
                 for b in [suffix(target,y)] if b}
        if found:
            return list(next(iter(found))) if len(found)==1 else None
    return None
