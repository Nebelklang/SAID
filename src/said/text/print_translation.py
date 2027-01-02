"""Opt-in local sentence suggestions. Never selects a backend or downloads files."""
from said._display_copy import messages as _said_display_copy

from pathlib import Path

from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes

# OpenNMT/nllb-200-distilled-1.3B-ct2-int8, CC BY-NC 4.0, no bundled weights.
MODEL_KEY = "nllb-200-print-ct2-int8"
REVISION = "70f572adafa4794890ce7826156a4209717855af"
WEIGHTS = {
    "config.json": (
        1071,
        "bb11352c2579e31d4251500cd3d813beb6ab083c8a60268db52e9698c1c9cda2",
    ),
    "shared_vocabulary.json": (
        5921176,
        "af53bfd0e6f726209e7325e45b87ab3b14e5856f7d42d7b9be91de3287c45267",
    ),
    "tokenizer.json": (
        17331176,
        "e316b82de11d0f951f370943b3c438311629547285129b0b81dadabd01bca665",
    ),
    "model.bin": (
        1377755738,
        "89dc4b9eb7f4dcd3ff36023c9b1c55fcecb47ddc0df97ab31b068ef9cf194940",
    ),
}
MAX_PASSAGES = 32
SHORT_PASSAGE = 180
MAX_PARAGRAPH = 800
SOURCES = {"es":"spa_Latn", "pt":"por_Latn", "nl":"nld_Latn", "pl":"pol_Latn", "en": "eng_Latn", "ja": "jpn_Jpan", "fr": "fra_Latn", "it": "ita_Latn", "ko": "kor_Hang",
           "zh-Hans": "zho_Hans", "zh-Hant": "zho_Hant",
    "ru": "rus_Cyrl", "tr": "tur_Latn", "ca": "cat_Latn", "ar": "arb_Arab", "sv": "swe_Latn",
    "id": "ind_Latn", "hi": "hin_Deva", "fi": "fin_Latn", "vi": "vie_Latn", "he": "heb_Hebr",
    "uk": "ukr_Cyrl", "el": "ell_Grek", "ms": "zsm_Latn", "cs": "ces_Latn", "ro": "ron_Latn",
    "da": "dan_Latn", "hu": "hun_Latn", "ta": "tam_Taml", "no": "nob_Latn", "th": "tha_Thai",
    "ur": "urd_Arab", "hr": "hrv_Latn", "bg": "bul_Cyrl", "lt": "lit_Latn", "mi": "mri_Latn",
    "ml": "mal_Mlym", "cy": "cym_Latn", "sk": "slk_Latn", "te": "tel_Telu", "fa": "pes_Arab",
    "lv": "lvs_Latn", "bn": "ben_Beng", "sr": "srp_Cyrl", "az": "azj_Latn", "sl": "slv_Latn",
    "kn": "kan_Knda", "et": "est_Latn", "mk": "mkd_Cyrl", "eu": "eus_Latn", "is": "isl_Latn",
    "hy": "hye_Armn", "ne": "npi_Deva", "mn": "khk_Cyrl", "bs": "bos_Latn", "kk": "kaz_Cyrl",
    "sq": "als_Latn", "sw": "swh_Latn", "gl": "glg_Latn", "mr": "mar_Deva", "pa": "pan_Guru",
    "si": "sin_Sinh", "km": "khm_Khmr", "sn": "sna_Latn", "yo": "yor_Latn", "so": "som_Latn",
    "af": "afr_Latn", "oc": "oci_Latn", "ka": "kat_Geor", "be": "bel_Cyrl", "tg": "tgk_Cyrl",
    "sd": "snd_Arab", "gu": "guj_Gujr", "am": "amh_Ethi", "yi": "ydd_Hebr", "lo": "lao_Laoo",
    "uz": "uzn_Latn", "fo": "fao_Latn", "ht": "hat_Latn", "ps": "pbt_Arab", "tk": "tuk_Latn",
    "nn": "nno_Latn", "mt": "mlt_Latn", "sa": "san_Deva", "lb": "ltz_Latn", "my": "mya_Mymr",
    "bo": "bod_Tibt", "tl": "tgl_Latn", "mg": "plt_Latn", "as": "asm_Beng", "tt": "tat_Cyrl",
    "ln": "lin_Latn", "ha": "hau_Latn", "ba": "bak_Cyrl", "jw": "jav_Latn", "su": "sun_Latn",
    "yue": "yue_Hant",
}
_RESERVED_TOKENS = frozenset((*SOURCES.values(), "deu_Latn", "</s>", "<s>"))


def source_key(locale):
    """Match regional source locales to the translation model's script tags."""
    code, *tags = locale.lower().replace("_", "-").split("-")
    if code == "zh" and tags and tags[0] in ("cmn","yue"):
        code = tags.pop(0)
    if code in ("zh","cmn"):
        if "hant" in tags or ("hans" not in tags and set(tags) & {"tw", "hk", "mo"}):
            return "zh-Hant"
        return "zh-Hans"
    return code if code in SOURCES else None


class ModelFileError(ValueError):
    """Only expose the public catalogue filename to clients."""


class RejectedPassage(ValueError):
    """The source cannot be translated as a single passage."""


class CpuTranslator:
    """Expose the SDK translator contract for a pinned, CPU-only CTranslate2 model."""

    def __init__(self, root):
        from ctranslate2 import Translator
        from tokenizers import Tokenizer

        files = {}
        for name, (size, digest) in WEIGHTS.items():
            try:
                raw = read_stable_bytes(Path(root) / name, limit=size)
            except (OSError, ValueError) as exc:
                raise ModelFileError(name) from exc
            if hash_bytes(raw) != digest:
                raise ModelFileError(name)
            files[name] = raw
        self.tokenizer = Tokenizer.from_str(files.pop("tokenizer.json").decode())
        self.model = Translator(
            "said-print-" + REVISION,
            device="cpu",
            compute_type="int8",
            intra_threads=1,
            inter_threads=1,
            files=files,
        )

    def translate(
        self,
        texts,
        *,
        source_language="eng_Latn",
        target_language="deu_Latn",
        batch_size=4,
        rejected=None,
    ):
        if (
            not (
                (source_language in SOURCES.values() and target_language == "deu_Latn")
                or (
                    source_language == "deu_Latn"
                    and target_language in SOURCES.values()
                )
            )
            or not 1 <= batch_size <= 8
        ):
            raise ValueError("Unsupported translation direction")
        if not isinstance(texts, (list, tuple)) or len(texts) > MAX_PASSAGES:
            raise ValueError(f"Choose at most {MAX_PASSAGES} short passages")
        unique = list(dict.fromkeys(t.strip() for t in texts if t.strip()))
        encoded = []
        accepted = []
        for text in unique:
            if len(text) > MAX_PARAGRAPH:
                raise RejectedPassage("Short passages only")
            tokens = self.tokenizer.encode(text, add_special_tokens=False).tokens
            if len(tokens) > 190 or any(
                t in _RESERVED_TOKENS for t in tokens
            ):
                if rejected is not None:
                    rejected[text] = "too_long" if len(tokens) > 190 else "reserved_tokens"
                    continue
                raise RejectedPassage("Invalid source tokens")
            accepted.append(text)
            encoded.append([source_language, *tokens, "</s>"])
        if not encoded:
            return {}
        results = self.model.translate_batch(
            encoded,
            target_prefix=[[target_language] for _ in encoded],
            beam_size=3,
            max_decoding_length=256,
            max_batch_size=batch_size,
        )
        translations = {}
        for text, result in zip(accepted, results, strict=True):
            seq = result.hypotheses[0]
            if not seq or seq[0] != target_language or len(seq) >= 255:
                if rejected is not None:
                    rejected[text] = "incomplete"
                    continue
                raise ValueError("Incomplete translation")
            tokens = [self.tokenizer.token_to_id(t) for t in seq[1:]]
            value = self.tokenizer.decode(tokens, skip_special_tokens=True).strip()
            if not value:
                if rejected is not None:
                    rejected[text] = "empty"
                    continue
                raise ValueError("Empty translation")
            translations[text] = value
        return translations



def translate_dialogue(model, source, language, previous=None, *, comparison=None, following=None):
    """Compare adjacent cues independently. A later cue is for preview only."""
    standalone = model.translate([source], source_language=language)[source]
    if comparison is not None:
        comparison["standalone"] = standalone
        if following:
            alternative = _adjacent_translation(model,source,language,following,standalone,after=True)
            if alternative != standalone:
                comparison["with_following"] = alternative
    return _adjacent_translation(model,source,language,previous,standalone)


def _adjacent_translation(model, source, language, cue, standalone, *, after=False):
    if not cue or not all(cue) or any("|" in text for text in (*cue, source)):
        return standalone
    neighbour, german = cue
    pair = " ||| ".join((source,neighbour) if after else (neighbour,source))
    if len(pair) > MAX_PARAGRAPH or neighbour == source:
        return standalone
    try:
        combined = model.translate([pair], source_language=language, rejected={}).get(pair, "")
        parts = [text.strip() for text in combined.split("|||")]
        if after:
            parts.reverse()
        if len(parts) != 2 or parts[0] != german or not parts[1] or "|" in parts[1]:
            return standalone
        candidate = parts[1]
        if candidate == standalone or german in candidate or len(candidate) > 400:
            return standalone
        back = model.translate([candidate], source_language="deu_Latn", target_language=language,
                               rejected={}).get(candidate)
        return candidate if back == source else standalone
    except (ValueError, KeyError, RuntimeError, OSError):
        # Only the optional contextual pass failed. The first translation completed.
        return standalone


# Editorial alternatives for sound lettering, never a project terminology decision.
EFFECTS = {
    "POOF": ("PUFF", "PLOPP"),
    "WHOOSH": ("WUSCH", "HUI"),
    "WHOOOSH": ("WUUUSCH", "HUI"),
    "SPLASH": ("PLATSCH", "SCHWAPP"),
    "CRASH": ("KRACH", "RUMMS"),
    "CLANG": ("KLANG", "KLIRR"),
    "THUD": ("BUMM", "RUMMS"),
    "BOOM": ("BUMM", "WUMMS"),
    "CLICK": ("KLICK",),
    "MEOW": ("Miau",),
    "BZZZ": ("BZZZ", "SUMM"),
    "ZZZ": ("Zzz",),
    _said_display_copy['japanese.effect_spelling_1']: ("POCH POCH", _said_display_copy['text.print_translation.message_19']),
    _said_display_copy['japanese.effect_spelling_2']: ("SCHOCK", "KLONK"),
    _said_display_copy['japanese.effect_spelling_3']: ("GRRROOO", "GROLL"),
    _said_display_copy['japanese.effect_spelling_4']: ("BUMM", "WUMM"),
    _said_display_copy['japanese.effect_spelling_5']: ("GLITZER", "FUNKEL"),
    _said_display_copy['japanese.effect_spelling_6']: ("KREISCH", "AAAH"),
    _said_display_copy['japanese.effect_spelling_7']: ("HURRA", "AAAH"),
    _said_display_copy['japanese.effect_spelling_8']: ("POCH", "HUCH"),
    _said_display_copy['japanese.effect_spelling_9']: ("Miau",),
    _said_display_copy['japanese.effect_spelling_10']: ("Miau",),
    _said_display_copy['japanese.effect_spelling_11']: ("KLACK", "KLICK"),
    _said_display_copy['japanese.effect_spelling_12']: ("TOCK", "KLONK"),
    _said_display_copy['japanese.effect_spelling_13']: ("TOCK", "KLONK"),
    _said_display_copy['japanese.effect_spelling_14']: ("KLONK", "BUMM"),
    _said_display_copy['japanese.effect_spelling_15']: ("KNALL", "RUMMS"),
    _said_display_copy['japanese.effect_spelling_16']: ("KLICK", "KNIPS"),
    _said_display_copy['japanese.effect_spelling_17']: ("DING DONG", "KLINGELING"),
    _said_display_copy['japanese.effect_spelling_18']: ("STILLE", "…"),
}


def effect_options(text):
    import re
    import unicodedata

    value = unicodedata.normalize("NFKC", text.strip())
    word = value.rstrip("!?….,")
    # Normalize kana and the common variants of a drawn-out vowel only for
    # matching. Keep the original reading in the draft and preserve punctuation.
    kana = "".join(chr(ord(c) + 96) if _said_display_copy['japanese.hiragana_bound_30'] <= c <= _said_display_copy['japanese.hiragana_bound_31'] else c for c in word)
    kana = re.sub(_said_display_copy['japanese.vowel_normalization_20'], _said_display_copy['japanese.vowel_normalization_21'], re.sub(r"\s+", "", kana))
    choices = EFFECTS.get(word.upper(), ()) or EFFECTS.get(kana, ())
    # Short calls can be misread as names. Never rewrite a substring of dialogue.
    if re.fullmatch(_said_display_copy['japanese.effect_match_22'], kana):
        choices = (_said_display_copy['text.print_translation.message_23'], "WILLST DU STREIT", "NA, WARTE")
    elif re.fullmatch(_said_display_copy['japanese.effect_match_24'], kana):
        choices = ("HEY", "HE DA", "NA, WARTE")
    elif re.fullmatch(_said_display_copy['japanese.effect_match_29'], kana):
        choices = (_said_display_copy['text.print_translation.message_32'], "LASS DAS", "STOPP")
    elif re.fullmatch(_said_display_copy['japanese.effect_match_33'], kana):
        choices = ("WARTE", "WARTET", "HALT")
    if not choices and re.fullmatch(_said_display_copy['japanese.effect_match_25'], kana):
        beats = min(6, max(2, (len(kana) + 2) // 4))
        choices = tuple(" ".join([token] * beats) for token in ("KLACK", "TIPP"))
        full = len(kana) // 2
        if beats < full <= 9:
            choices += (" ".join(["TIPP"] * full),)
    if not choices and re.fullmatch(_said_display_copy['japanese.effect_match_26'], kana):
        choices = ("PLING PLONG", "PLOPP")
    if not choices and re.fullmatch(_said_display_copy['japanese.effect_match_27'], kana):
        choices = ("HU" + "I" * min(8, len(kana)), "SCHWIRR")
    if not choices and re.fullmatch(_said_display_copy['japanese.effect_match_28'], kana):
        choices = ("A" * min(10, max(3, len(kana))) + "H", "KREISCH")
    if not choices and re.fullmatch(r"(?i)a{3,18}h+", word):
        choices = (word.upper(), "KREISCH")
    if not choices and re.fullmatch("(?i)z{3,12}", word):
        choices = (word,)
    return [s + value[len(word) :] for s in choices]


def fit_translation(row, text):
    """Wrap at word boundaries without rewriting the translation."""
    if len(text) > 256 or "\n" in text:
        return text
    if row["flow"] == "vertical":
        if len(text) > 64 or " " not in text or not text.strip():
            return text
        from said.game.print_analysis import _line_options
        from said.game.print_lettering import lines_mask
        from said.print_studio import _face

        sample = {**row, "target": text}
        path = _face(sample)
        best = None
        for candidate, cost in _line_options(sample):
            mask = lines_mask(candidate, path, vertical=True)
            scale = min(
                row["w"] / (mask.width * row.get("width", 100) / 100),
                row["h"] / mask.height,
            )
            score = scale / (1 + 0.12 * max(cost, 0))
            if best is None or score > best[0]:
                best = score, candidate
        return best[1] if best else text
    from PIL import ImageFont

    from said.print_studio import _face

    font = ImageFont.truetype(_face({**row, "target": text}), 64)
    words = text.split(" ")
    if len(words) < 2 or not all(words):
        return text
    widths = [font.getlength(word) for word in words]
    space = font.getlength(" ")
    best = None
    for limit in range(1, min(8, len(words)) + 1):
        target = (sum(widths) + space * (len(words) - limit)) / limit
        lines = []
        sizes = []
        for word, w in zip(words, widths, strict=True):
            if not lines or (
                len(lines) < limit and sizes[-1] + (w + space) / 2 > target
            ):
                lines.append(word)
                sizes.append(w)
            else:
                lines[-1] += " " + word
                sizes[-1] += space + w
        scale = min(
            row["w"] / (max(sizes) * row.get("width", 100) / 100),
            row["h"] / (len(lines) * 72),
        )
        score = scale * (0.8 + 0.2 * min(sizes) / max(sizes))
        if not best or score > best[0]:
            best = (score, "\n".join(lines))
    return best[1]


def _source(doc, cursor, index):
    if doc["lines"]:
        return doc["lines"][2 * cursor].strip()
    if type(index) is not int or index < 0:
        raise ValueError("Choose a region")
    return doc["edits"][str(cursor)][index]["source"].strip()


def _wording(text):
    from unicodedata import normalize

    return normalize("NFC", text.strip())


def _passages(doc):
    from said.epub_text import compose, targets

    pictures = bool(doc["pages"])
    for cursor in range(
        len(doc["pages"]) if pictures else (len(doc["lines"]) + 1) // 2
    ):
        slot = str(cursor)
        if slot in doc.get("pending", {}):
            continue
        saved = doc["edits"].get(slot)
        line = doc.get("epub", {}).get(slot)
        for index in range(len(saved or [])) if pictures else (None,):
            source = _source(doc, cursor, index)
            if not source or len(source) > 4096:
                continue
            if pictures:
                text = value = saved[index]["target"]
                path = doc["pages"][cursor]
            elif line:
                path = line["path"]
                value = targets(doc["epub"], slot, saved) if saved else []
                complete = value and all(
                    v.strip() or not any(c.isalnum() for c in p[1])
                    for v, p in zip(value, line["parts"], strict=True)
                )
                text = compose(line["parts"], value) if complete else ""
            else:
                path = doc["name"]
                text = value = saved or ""
            if len(text) <= 4096:
                yield source, cursor, index, path, text, value


def repeated_groups(doc, *, start=0):
    """Report differing variants and unfilled repeats without accepting any."""
    if type(start) is not int or not 0 <= start <= 20000:
        raise ValueError("Invalid group offset")
    groups = {}
    for source, cursor, index, path, text, _ in _passages(doc):
        variants = groups.setdefault(_wording(source), {})
        item = variants.setdefault(
            _wording(text),
            {
                "cursor": cursor,
                "index": index,
                "path": path,
                "text": text[:160],
                "count": 0,
            },
        )
        item["count"] += 1
    matches = []
    for source, variants in groups.items():
        if len(variants) < 2:
            continue
        missing = variants.pop("", None)
        rows = ([missing] if missing else []) + list(variants.values())
        matches.append(
            {
                "source": source[:180],
                "variants": len(variants),
                "missing": missing["count"] if missing else 0,
                "rows": rows[:12],
            }
        )
    matches.sort(key=lambda item: item["variants"] <= 1)
    return {"groups": matches[start : start + 12], "total": len(matches)}


def repetitions(doc, *, index=None):
    """Find previous wording inside one saved draft without learning across books."""
    current = doc["cursor"]
    pictures = bool(doc["pages"])
    if not pictures and index is not None:
        raise ValueError("Unexpected region")
    source = _source(doc, current, index)
    if not source or len(source) > 4096:
        raise ValueError("Choose a short source passage")
    needle = _wording(source)
    entry = doc.get("epub", {}).get(str(current))
    destination = doc["edits"][str(current)][index] if pictures else None
    blocked = str(current) in doc.get("pending", {})
    options = {}
    seen = set()
    for other, cursor, position, path, text, value in _passages(doc):
        if not text.strip() or _wording(other) != needle:
            continue
        compatible = not blocked
        if (
            pictures
            and destination["flow"] == "vertical"
            and (
                len(text) > 64
                or (
                    "\n" in text
                    and doc["edits"][str(cursor)][position]["flow"] != "vertical"
                )
            )
        ):
            compatible = False
        if entry and doc["epub"][str(cursor)]["parts"] != entry["parts"]:
            compatible = False
        identity = _wording(text)
        seen.add(identity)
        if (cursor, position) == (current, index):
            continue
        previous = options.get(identity)
        count = 1 if previous is None else previous["count"] + 1
        if previous is None or compatible and not previous["compatible"]:
            options[identity] = {
                "cursor": cursor,
                "index": position,
                "path": path,
                "text": text,
                "value": value if compatible else None,
                "compatible": compatible,
                "count": count,
            }
        else:
            previous["count"] = count
    variants = sorted(
        options.values(),
        key=lambda m: (not m["compatible"], abs(m["cursor"] - current)),
    )
    return {
        "source": source,
        "matches": variants[:12],
        "variants": len(variants),
        "conflict": len(seen) > 1,
    }


def _choices(doc, cursor, index, source, language, mapping):
    effects = effect_options(source) if doc["pages"] else []
    engine = "effects" if effects else "translation"
    choices = effects or ([mapping[source]] if source in mapping else [])
    if doc["pages"]:
        row = doc["edits"][str(cursor)][index]
        choices = [fit_translation(row, t) for t in choices if 0 < len(t) <= 256]
    return {
        "source": source,
        "choices": choices,
        "engine": engine if choices else "unavailable",
        "language": language,
        "cursor": cursor,
        "index": index,
    }


def _reading_context(doc, cursor):
    """Use only saved readings. Never infer a speaker from a bubble position."""
    if not doc["pages"]:
        return []
    rtl = doc.get("direction") in ("rtl", "vertical")
    ordered = []
    for page in range(max(0, cursor-1), min(len(doc["pages"]), cursor+2)):
        if str(page) in doc.get("pending", {}):
            continue
        rows = doc["edits"].get(str(page), [])
        remaining = sorted(enumerate(rows), key=lambda pair: pair[1].get("y", 0))
        offset = 0
        while offset < len(remaining):
            first = remaining[offset][1]
            cutoff = first.get("y", 0) + max(1, first.get("h", 1) // 2)
            start = offset
            while offset < len(remaining) and remaining[offset][1].get("y", 0) < cutoff:
                offset += 1
            band = remaining[start:offset]
            for i, r in sorted(band, key=lambda pair: pair[1].get("x", 0), reverse=rtl):
                if r.get("source", "").strip():
                    ordered.append(dict(page=page+1, index=i, source=r["source"],
                                        target=r.get("target", ""), speaker=r.get("speaker", "")))
    return ordered


def _translate(doc, translator, language, requested, *, batch=False):
    if language not in SOURCES:
        raise ValueError("Unsupported source")
    pending = list(
        dict.fromkeys(
            source
            for _, _, full, parts in requested
            for source in (
                parts if batch and len(full) > SHORT_PASSAGE else (full, *parts)
            )
            if not (doc["pages"] and effect_options(source))
        )
    )
    mapping = {}
    if pending and translator is not None:
        mapping = translator.translate(
            pending, source_language=SOURCES[language], target_language="deu_Latn"
        )
    results = []
    readings = _reading_context(doc, requested[0][0]) if requested else []
    positions = {(r["page"]-1, r["index"]): n for n, r in enumerate(readings)}
    for cursor, index, source, parts in requested:
        item = _choices(doc, cursor, index, source, language, mapping)
        if batch and len(source) > SHORT_PASSAGE:
            item["choices"] = []
            item["engine"] = "unavailable"
            if parts and all(mapping.get(s) for s in parts):
                item["segments"] = [(s, mapping[s]) for s in parts]
                item["choices"] = [" ".join(mapping[s] for s in parts)]
                item["engine"] = "translation"
        elif parts and item["choices"] and all(mapping.get(s) for s in parts):
            combined = " ".join(mapping[s] for s in parts)
            if combined != item["choices"][0]:
                item["sentence_count"] = len(parts)
                item["choices"].insert(0, combined)
        pos = positions.get((cursor, index))
        if pos is not None:
            item["reading_context"] = readings[max(0, pos-3):pos+4]
            role = readings[pos]["speaker"].strip()
            matches = {r["target"].strip() for r in readings
                       if role and r["speaker"].strip() == role and r["source"].strip() == source
                       and r["target"].strip() and (r["page"]-1, r["index"]) != (cursor, index)}
            if len(matches) == 1:
                item["role_wording"] = matches.pop()
        results.append(item)
    return results


def _sentences(text):
    """Conservative print boundaries for a second, explicitly labelled reading."""
    import re

    pieces = []
    start = 0
    for match in re.finditer(
        r"""([。！？]+|[!?]+|(?<!\.)\.(?!\.))["'”’»」』)]*(\s*)""", text
    ):
        stop = match.end()
        if stop >= len(text):
            break
        if match[1][0] not in "。！？":
            if not match[2] or text[stop].islower():
                continue
            if match[1] == ".":
                word = text[start : match.start()].rsplit(None, 1)
                if (
                    not word
                    or len(word[-1]) <= 1
                    or word[-1].lower()
                    in {
                        "mr",
                        "mrs",
                        "ms",
                        "dr",
                        "prof",
                        "st",
                        "jr",
                        "sr",
                        "mme",
                        "mlle",
                        "etc",
                        "vs",
                        "no",
                        "fig",
                        "e.g",
                        "i.e",
                    }
                    or "." in word[-1]
                ):
                    continue
        chunk = text[start:stop].strip()
        if chunk:
            pieces.append(chunk)
        start = stop
        if len(pieces) >= 6:
            return []
    if pieces and text[start:].strip():
        pieces.append(text[start:].strip())
        return pieces
    return []


def suggest_title(doc, translator, *, index, protect=None):
    """Compare the literal English lettering with a case-only second reading."""
    import re

    from said.game.print_changes import title_mode

    if not doc["pages"]:
        raise ValueError("Choose a title region")
    source = _source(doc, doc["cursor"], index)
    if len(source) > 40 or not re.fullmatch(r"[A-Z0-9]+(?: [A-Z0-9]+){1,7}", source):
        raise ValueError("Choose a short uppercase English title")
    if protect is not None and (
        not isinstance(protect, str) or protect not in source.split()
    ):
        raise ValueError("Choose a source word")
    result = {"engine": "translation", "source": source, "choices": []}
    if translator is None:
        return result
    readings = list(dict.fromkeys([source, source.title()]))
    mapping = translator.translate(
        readings, source_language=SOURCES["en"], target_language="deu_Latn"
    )
    for reading in readings:
        raw = mapping[reading]
        title = " ".join(_wording(raw).split()).upper()
        if title.endswith(".") and not title.endswith(".."):
            title = title[:-1].rstrip()
        mode = title_mode(source, title, protect)
        if title == source:
            reason = "unchanged"
        elif protect and title.split().count(protect) != source.split().count(protect):
            reason = "name"
        elif re.findall(r"\d+", source) != re.findall(r"\d+", title):
            reason = "numbers"
        elif not mode:
            reason = "manual"
        else:
            reason = ""
        result["choices"].append(
            {
                "reading": reading,
                "raw": raw,
                "title": title,
                "mode": None if reason else mode,
                "reason": reason,
            }
        )
    return result


def suggest(doc, translator, language, *, index=None):
    """Offer one source-bound hypothesis without changing a draft or its Bible."""
    cursor = doc["cursor"]
    source = _source(doc, cursor, index)
    if not source or len(source) > MAX_PARAGRAPH:
        raise ValueError("Short non-empty source required")
    pieces = _sentences(source) if doc["lines"] and translator is not None else []
    return _translate(doc, translator, language, [(cursor, index, source, pieces)])[0]


def backtranslate(doc, translator, language, *, target, index=None, cursor=None):
    """Compare a German draft with its source without treating agreement as proof."""
    if cursor is None:
        cursor = doc["cursor"]
    if type(cursor) is not int or (
        cursor != doc["cursor"]
        and not (doc["lines"] and 0 <= 2 * cursor < len(doc["lines"]))
    ):
        raise ValueError("Invalid source position")
    source = _source(doc, cursor, index)
    if (
        language not in SOURCES
        or not source
        or not isinstance(target, str)
        or not 1 <= len(target.strip()) <= MAX_PARAGRAPH
    ):
        raise ValueError("Choose a short draft and a source language")
    target = target.strip()
    if translator is None:
        return {"choices": []}
    result = translator.translate(
        [target], source_language="deu_Latn", target_language=SOURCES[language]
    )
    return {
        "source": source,
        "target": target,
        "comparison": result[target],
        "engine": "translation",
    }


def review_batch(doc, translator, language, *, start=None):
    """Stay on the current page or chapter. Never split inline formatting by guessing."""
    current = doc["cursor"]
    pictures = bool(doc["pages"])
    stop = (
        len(doc["edits"].get(str(current), []))
        if pictures
        else (len(doc["lines"]) + 1) // 2
    )
    if start is None:
        start = 0 if pictures else current
    if type(start) is not int or not 0 <= start <= stop:
        raise ValueError("Invalid review start")
    requested = []
    remaining = MAX_PASSAGES
    skipped = 0
    more = None
    for pos in range(start, stop):
        cursor, index = (current, pos) if pictures else (pos, None)
        key = str(cursor)
        if doc.get("epub"):
            entry = doc["epub"].get(key)
            if not entry:
                continue
            if entry["path"] != doc["epub"][str(current)]["path"]:
                break
        source = _source(doc, cursor, index)
        if not source or (
            doc["edits"][key][pos]["target"] if pictures else key in doc["edits"]
        ):
            continue
        if (
            len(source) > (SHORT_PASSAGE if pictures else MAX_PARAGRAPH)
            or key in doc.get("pending", {})
            or doc.get("epub")
            and len(entry["parts"]) != 1
        ):
            skipped += 1
            continue
        parts = _sentences(source) if not pictures else []
        long = len(source) > SHORT_PASSAGE
        if long and (not parts or any(len(s) > SHORT_PASSAGE for s in parts)):
            skipped += 1
            continue
        cost = len(parts) + (0 if long else 1)
        if len(requested) == 6 or cost > remaining:
            more = pos
            break
        remaining -= cost
        requested.append((cursor, index, source, parts))
    return {
        "proposals": _translate(doc, translator, language, requested, batch=True),
        "next": more,
        "manual": skipped,
    }
