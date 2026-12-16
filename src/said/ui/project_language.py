"""Conservative offline language hints for imported project text."""
from said._display_copy import messages as _said_display_copy
from functools import lru_cache
import re
from unicodedata import normalize

from said.core.project import canonical_locale
from said.game.languages import SCRIPTS, TOKEN, WORDS
from said.ui.locales import LOCALE_TAG

_SCRIPT = dict(SCRIPTS)
_EAST = re.compile("|".join(_SCRIPT[tag].pattern for tag in ("ja", "ko", "zh")))
_FUNCTION_WORDS = frozenset(word for words in WORDS.values() for word in words)
_BREAK = re.compile(
    r"[\r\n|]+|(?<=[.!?\u3002\u0964\u061f])\s*"
    rf"|(?<=[a-zA-Z])\s*(?={_EAST.pattern})|(?<={_EAST.pattern})\s*(?=[a-zA-Z])"
)
_MARKUP = re.compile(r"<[^<>]{1,160}>|\{[^{}]{1,100}\}|\[[\w.-]{1,80}\]")
_PATH = re.compile(r"(?<!\S)\S*(?:[/\\]\S+[/\\]|://|_[^\s_]+_)\S*")
_SPEAKER = re.compile(r"^[^\W\d_][\w .'-]{0,38}:\s*")


@lru_cache(maxsize=1)
def _factory():
    from langdetect.detector_factory import DetectorFactory, PROFILES_DIRECTORY

    factory = DetectorFactory()
    factory.set_seed(0)
    factory.load_profile(PROFILES_DIRECTORY)
    return factory


def _sample(items, limit):
    """Anchor adjacent rows at each end to catch alternating bilingual tables."""
    if len(items) <= limit:
        return items
    indices = [1 + i * (len(items) - 3) // (limit - 3) for i in range(1, limit - 3)]
    return [*items[:2], *(items[i] for i in indices), *items[-2:]]


def _windows(text):
    """Bound preprocessing while also covering the centre of long documents."""
    if len(text) <= 1536:
        yield text
    else:
        middle = len(text) // 2
        yield text[:512]
        yield text[middle - 256:middle + 256]
        yield text[-512:]


def _title_or_list(part, words):
    # A final stop alone does not turn a roster into dialogue. Require
    # repeated list structure before applying the existing title filter.
    if part.endswith((".", "!", "?", "\u3002")):
        part = part[:-1].rstrip()
        groups = re.split(r"[\u3001,]", part)
        if len(groups) < 3:
            return False
        if not _EAST.search(part):
            for group in groups:
                tokens = TOKEN.findall(group)
                if len(tokens) < 2 or not (tokens[0].istitle() and tokens[-1].istitle()):
                    return False
    if _EAST.search(part):
        items = re.split(r"[\u3001,\s]+", part)
        return len(items) >= 3 and all(1 <= len(item) <= 5 and _EAST.fullmatch(item[0]) for item in items)
    capitals = sum(word.istitle() for word in words)
    return capitals >= 3 and sum(word.islower() and len(word) > 3 for word in words) <= 1


def _prose(part):
    words = TOKEN.findall(part)
    if _title_or_list(part, words):
        return False
    if _EAST.search(part):
        return sum(c.isalpha() for c in part) >= 8
    if len(words) < 3 or all(word.istitle() for word in words):
        return False
    # Bare lists of names and technical terms are weak even at high model scores.
    if part.isascii() and (not part.endswith((".", "!", "?")) or part.islower() or part.isupper()):
        if not _FUNCTION_WORDS.intersection(word.casefold() for word in words):
            return False
    return True


def _repeated_lists(texts):
    """Repeated rows of short, capitalized names or titles are weak evidence."""
    sample = _sample(texts, 67)
    if any(isinstance(s, str) and len(s) > 512 for s in sample):
        return False
    rows = [s.strip() for s in sample if isinstance(s, str) and s.strip()]
    if len(rows) < 3:
        return False
    for row in rows:
        groups = re.split(r"[,\u3001\uff0c]", row.rstrip(".\u3002"))
        if len(groups) < 3:
            return False
        for group in groups:
            group = group.strip()
            if _EAST.search(group):
                if not 1 <= len(group) <= 10 or " " in group:
                    return False
            else:
                tokens = TOKEN.findall(group)
                if not 1 <= len(tokens) <= 7 or not tokens[0].istitle():
                    return False
    return True


def _sections(texts, short=None):
    if _repeated_lists(texts):
        return
    for text in _sample(texts, 67):
        if not isinstance(text, str):
            continue
        for window in _windows(text):
            # Compatibility ligatures can expand a single symbol into a phrase.
            if len({c for c in window if c.isalpha()}) < 4 and not _EAST.search(window):
                continue
            clean = normalize("NFKC", window).replace("\u00ad", "")
            if " " in clean:
                clean = clean.replace("\u200b", "")
            clean = _PATH.sub(" ", _MARKUP.sub(" ", clean))
            for part in _BREAK.split(clean):
                part = _SPEAKER.sub("", part.strip()).strip()
                for offset in range(0, len(part), 512):
                    piece = part[offset:offset + 512]
                    if _prose(piece):
                        yield piece
                    elif short is not None and len(short) < 32 and piece.isalpha() and 2 <= len(piece) <= 24:
                        short.setdefault(piece, None)


def _representatives(texts, short=None):
    parts = list(dict.fromkeys(_sections(texts, short)))
    sample = _sample(parts, 15)
    if len(parts) <= len(sample):
        return sample

    # Reserve one slot for a different script or vocabulary missed by spacing.
    # These groups steer sampling only. Cyrillic, for instance, is not always Russian.
    def group(part):
        for code, pattern in SCRIPTS:
            if len(pattern.findall(part)) >= 5:
                return code
        words = set(TOKEN.findall(part.casefold()))
        hits, code = max((len(words.intersection(vocab)), code) for code, vocab in WORDS.items())
        return code if hits >= 3 else None

    seen = {group(part) for part in sample}
    for part in parts:
        key = group(part)
        if key and key not in seen:
            sample.append(part)
            break
    return sample


def _strong(text, *, check=False):
    words = TOKEN.findall(text.casefold())
    letters = "".join(words)
    if len(set(_EAST.findall(letters))) >= (8 if check else 16):
        return True
    if check:
        return len(letters) >= 14 and len(set(words)) >= 4 and len(set(letters)) >= 8
    return len(letters) >= 48 and len(set(words)) >= 7 and len(set(letters)) >= 10


def _checks(sections, combined):
    # Pool brief turns separately so dominant narration cannot drown them out.
    brief = []
    for part in sections:
        if _strong(part, check=True):
            yield part
        else:
            brief.append(part)
    if brief and len(brief) < len(sections):
        pooled = " ".join(brief)
        if sum(c.isalpha() for c in pooled) >= 11:
            yield pooled
    if len(sections) >= 4 and len(combined) < 110:
        cut = len(sections) // 2
        for group in (sections[:cut], sections[cut:]):
            sample = " ".join(group)
            if _strong(sample, check=True):
                yield sample
    elif len(combined) >= 110:
        middle = len(combined) // 2
        for half in (combined[:middle], combined[middle:]):
            if _strong(half, check=True):
                yield half


def _identify(factory, text):
    detector = factory.create()
    detector.append(text)
    scores = detector.get_probabilities()
    if not scores or not 0.90 <= scores[0].prob <= 1:
        return ""
    tag = scores[0].lang
    if not LOCALE_TAG.fullmatch(tag):
        return ""
    primary = tag.split("-")[0]
    if primary in ("ja", "ko", "zh") and not _SCRIPT[primary].search(text):
        return ""
    return canonical_locale(tag)


def _menu_conflict(factory, short, tag, checks):
    """Short menu entries can veto a guess, never establish a language."""
    east = [word for word in short if _EAST.search(word)]
    if len(east) >= 3:
        fragments = "".join(east)
        if len(set(fragments)) >= 8 and (
                tag.split("-")[0] not in {"ja", "ko", "zh"}
                or (tag != "ja" and _SCRIPT["ja"].search(fragments))
                or (tag != "ko" and _SCRIPT["ko"].search(fragments))):
            return True

    # Leave room for the whole and at most eight probes within the 19-call budget.
    words = [word for word in short if len(word) >= 5 and word.istitle()]
    if len(words) < 4 or checks > 10:
        return False
    sample = _sample(words, 5)
    other = _identify(factory, " ".join(sample))
    if not other or other == tag:
        return False
    if sum(_identify(factory, word) == other for word in sample) >= 3:
        return True
    # Corroborate accented menus with disjoint groups when single words are weak.
    return any(not word.isascii() for word in sample) and all(
        _identify(factory, " ".join(sample[i::2])) == other for i in range(2))


def assess(texts: list[str], *, evidence=None) -> dict:
    """Suggest a language only when strong samples agree with the whole."""
    uncertain = {"status": "uncertain", "language": ""}
    short = {}
    sections = _representatives(texts, short)
    combined = " ".join(sections)
    if not _strong(combined):
        return uncertain
    try:
        factory = _factory()
    except Exception:
        # Optional dependency or packaged profiles unavailable.
        return {"status": "missing", "language": ""}
    try:
        # Shorter passages may veto a guess but cannot justify one alone.
        checks = dict.fromkeys(_checks(sections, combined))
        decisions = {part: _identify(factory, part) for part in checks}
        votes = set(decisions.values())
        if evidence is not None:
            # Overlapping samples are not independent. Never turn these counts into confidence.
            evidence.update(samples=len(decisions), uncertain=sum(not t for t in decisions.values()),
                            counts={t: sum(v == t for v in decisions.values()) for t in sorted(votes) if t})
        if len(votes - {""}) > 1:
            return {"status": "mixed", "language": ""}
        tag = decisions[combined] if combined in decisions else _identify(factory, combined)
        if evidence is not None:
            evidence["overall"] = tag
        if not tag or (votes and votes != {tag}):
            return uncertain
        if _menu_conflict(factory, short, tag, len(checks)):
            return uncertain
    except Exception:
        # A detector error must never prevent manual import.
        return uncertain
    return {"status": "likely", "language": tag}


# These declarations describe imported text and its comparison, never a new job.
_FIELDS = {"source-language": "source", "srclang": "source",
           "target-language": "target", "trglang": "target"}
_ROLES = {"source": "source", "original": "source", "target": "target",
          "translation": "target", "reference": "target"}
_HEADER = re.compile(
    r"(source|original|target|translation|reference|msgid|text|sourcetext)"
    r"(?:\s*\[([^\]]*)\]|\s*\(([^)]*)\)|\s*:\s*(.*)|[ _-]+(\S+))?", re.I)
_TAG = re.compile(r"[a-z]{2,3}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?", re.I | re.ASCII)


NON_LANGUAGE_CODES = frozenset({_said_display_copy['media.undetermined_locale_1'], "mul", "zxx", "mis"})
_PLACEHOLDERS = {"xx", "xxx", "zz", "unk", "tbd", "qps"}


# Branch labels used in game assets are not reliable language declarations.
_BRANCH_LABELS = {"jp", "cn", "chs", "cht"}
# Only protect against apparent same-language pairs, never rewrite input tags.
_EQUIVALENT = {"jpn": "ja", "zho": "zh", "chi": "zh", "eng": "en", "deu": "de",
               "ger": "de", "fra": "fr", "fre": "fr", "spa": "es", "ita": "it"}


def _parts(tag):
    language, *rest = tag.split("-")
    script = rest.pop(0) if rest and len(rest[0]) == 4 else ""
    return language, script, rest[0] if rest else ""


def _differences(tags):
    """Compare like dimensions only. JP is a region in ja-JP, not a script."""
    languages, scripts, regions = zip(*map(_parts, tags))
    if len(set(languages)) > 1:
        if len({_EQUIVALENT.get(code, code) for code in languages}) == 1:
            return ["primary_alias"]
        return ["language"]
    reasons = []
    if len(set(scripts) - {""}) > 1:
        reasons.append("script")
    if len(set(regions) - {""}) > 1:
        reasons.append("region")
    return reasons


def _declared_tag(tags):
    differences = _differences(tags)
    if differences:
        return "", differences
    # Require one input covering every stated dimension. Do not invent a
    # compound tag from a script in one file and a region in another.
    fullest = max(tags, key=lambda tag: tag.count("-"))
    _, script, region = _parts(fullest)
    if any((s and not script) or (r and not region) for _, s, r in map(_parts, tags)):
        return "", ["unpaired_script_region"]
    return fullest, []


def _direction_tag(value):
    if not isinstance(value, str):
        return ""
    tag = value.strip().replace("_", "-")
    # Withhold placeholders and pseudo-locales even when their shape is valid.
    primary = tag.split("-")[0].lower()
    if not _TAG.fullmatch(tag) or primary in _BRANCH_LABELS or primary in NON_LANGUAGE_CODES or primary in _PLACEHOLDERS:
        return ""
    return canonical_locale(tag)


def advise_direction(fields=(), *, columns=(), role_locales=(), source=None, target=None, explain=False):
    """Review extracted metadata for one import. Never infer a direction from order.

    Pass (field, tag) pairs, unmodified column headings, and explicit (role, tag)
    pairs. Preserve duplicate declarations. Optional source/target assess results
    can veto a suggestion. The target is a reference, not a production choice.
    With explain=True, details reference the zero-based evidence list.
    """
    evidence, issues, reasons = [], [], {}
    tags = {"source": set(), "target": set()}

    def add(role, value, origin, index):
        tag = _direction_tag(value)
        evidence.append({"role": role, "language": tag, "origin": origin, "index": index})
        if tag:
            tags[role].add(tag)
        else:
            issues.append(role + "_invalid")
            if isinstance(value, str) and re.split("[-_]", value.strip().lower())[0] in _BRANCH_LABELS:
                reasons[role + "_invalid"] = ["branch_label"]

    for i, (name, value) in enumerate(fields):
        field = name.strip().casefold().replace("_", "-")
        if field in _FIELDS:
            add(_FIELDS[field], value, field, i)
    for i, (role, value) in enumerate(role_locales):
        key = _ROLES.get(role.strip().casefold())
        if key:
            add(key, value, "role-locale", i)

    seen = set()
    for i, header in enumerate(columns):
        match = _HEADER.fullmatch(header.strip())
        if not match:
            continue
        role = _ROLES.get(match[1].casefold(), "source")
        value = next((v for v in match.groups()[1:] if v is not None), None)
        if value is not None and value.casefold() in {"language", "locale"}:
            continue
        if match[5] is not None and value.casefold() != "text":
            # Bare suffixes like source_id and target_old are often metadata.
            # Require a region/script or explicit brackets/colon for such tags.
            if value.casefold() == "id" or len(value) == 3:
                continue
        if role in seen:
            issues.append(role + "_columns")
        seen.add(role)
        if value is not None and value.casefold() != "text":
            add(role, value, "column", i)

    selected = {}
    for role, result in (("source", source), ("target", target)):
        options = tags[role]
        detected = ""
        if result and result.get("status") == "mixed":
            issues.append(role + "_mixed")
            evidence.append({"role": role, "language": "", "origin": "content", "index": 0})
        elif result and result.get("status") == "likely":
            detected = _direction_tag(result.get("language"))
            evidence.append({"role": role, "language": detected, "origin": "content", "index": 0})
            if not detected:
                issues.append(role + "_content_conflict")
                reasons[role + "_content_conflict"] = ["invalid_content_tag"]
        if not options:
            issues.append(role + "_missing")
            continue
        tag, different = _declared_tag(options)
        if different:
            issues.append(role + "_conflict")
            reasons[role + "_conflict"] = different
            continue
        selected[role] = tag
        if detected:
            _, different = _declared_tag({tag, detected})
            if different:
                issues.append(role + "_content_conflict")
                reasons[role + "_content_conflict"] = different

    if len(selected) == 2:
        left, right = selected["source"], selected["target"]
        a, b = _parts(left)[0], _parts(right)[0]
        if _EQUIVALENT.get(a, a) == _EQUIVALENT.get(b, b):
            if a != b or not _differences((left, right)):
                issues.append("overlapping_locales")
                reason = "identical" if left == right else "shared_primary"
                reasons["overlapping_locales"] = ["primary_alias" if a != b else reason]

    result = {"status": "review" if issues else "suggestion",
              "source": "" if issues else selected["source"],
              "target": "" if issues else selected["target"],
              "evidence": evidence, "issues": list(dict.fromkeys(issues))}
    if explain:
        result["details"] = []
        for issue in result["issues"]:
            role, _, problem = issue.partition("_")
            indices = []
            for i, row in enumerate(evidence):
                if issue != "overlapping_locales" and row["role"] != role:
                    continue
                content = row["origin"] == "content"
                if problem == "mixed" and content:
                    indices.append(i)
                elif problem == "invalid" and not row["language"] and not content:
                    indices.append(i)
                elif problem == "columns" and row["origin"] == "column":
                    indices.append(i)
                elif problem == "content_conflict" or (
                        problem in {"conflict", "locales"} and row["language"] and not content):
                    indices.append(i)
            result["details"].append({"issue": issue, "reasons": reasons.get(issue, [problem]),
                                      "evidence_indices": indices})
    return result
