"""Read-only review of imported labels and translations against resolved Bible units."""
import re
from collections import Counter
from difflib import SequenceMatcher
from unicodedata import normalize

from said.core import bible
from said.core.project import canonical_locale
from said.ui.project_language import NON_LANGUAGE_CODES
from said.ui.locales import review_strings


_APOSTROPHES = str.maketrans("\u2019\u02bc", "''")
# One code point per replacement keeps the evidence offsets in the original text.
_NAME_PUNCTUATION = {**_APOSTROPHES, **str.maketrans("\u2010\u2011\u00a0\u202f", "--  ")}
_UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")


def _key(value):
    # Keep diacritics and script. Similar-looking names are not interchangeable.
    value = normalize("NFKC", value).translate(_NAME_PUNCTUATION)
    return " ".join(value.split()).casefold()


def _names(packet):
    for entry in packet["entries"]:
        if entry["status"] != "confirmed" or entry.get("preserve_ambiguity"):
            continue
        subject = entry.get("subject")
        if not isinstance(subject, str) or not subject or subject.startswith(("place:", "title:", "actor:")):
            continue
        if not subject.startswith("character:") and subject not in packet["query"]["characters"]:
            if subject != packet["identity"]["character"]:
                continue
        if entry["kind"] == "world_fact" and entry["predicate"] == "name":
            if entry.get("category") in {"place", "title", "term", "form_of_address", "pronunciation"}:
                continue
            values = [entry["value"]]
        elif entry["kind"] == "localization_decision" and entry.get("category") == "proper_name":
            check = entry["check"]
            if check["kind"] not in ("contains", "exact"):
                continue
            values = [check["value"]]
            if check["kind"] == "contains":
                values.extend(check.get("forms", []))
        else:
            continue
        for index, value in enumerate(values):
            if isinstance(value, str) and value.strip():
                yield subject, value, index > 0, entry["id"]


def _scope_issues(packet, locale):
    issues = []
    locales = {canonical_locale(tag) for tag in packet["query"]["locales"]}
    if not locale:
        issues.append("locale_unknown")
    elif locale not in locales:
        same = any(tag.split("-")[0] == locale.split("-")[0] for tag in locales)
        issues.append("locale_variant" if same else "language_mismatch")
    if packet["conflicts"]:
        issues.append("bible_conflict")
    return issues


def _review(packet, label, locale):
    if locale and locale.split("-")[0] in NON_LANGUAGE_CODES:
        locale = None
    issues = _scope_issues(packet, locale)
    if not label:
        issues.append("missing_label")
    if issues:
        return issues, []

    label = normalize("NFC", label)
    key = _key(label)
    found = {}
    matches = {}
    # A canonical fact may still name the character in the original work.
    # Only resolved primary name decisions describe this localized variant.
    decisions = {e["id"] for e in packet["entries"] if e["kind"] == "localization_decision"}
    preferred = {}
    available = False
    for subject, value, alternate, identifier in _names(packet):
        available = True
        value = normalize("NFC", value)
        if not alternate and identifier in decisions:
            preferred.setdefault(subject, set()).add(value)
        if _key(value) == key:
            found[subject] = found.get(subject, False) or (not alternate and label == value)
            matches.setdefault(subject, set()).add(identifier)
    # Only a complete inventory can rule out a namesake from another episode.
    # Retain exclusively outside hits as evidence of a role collision.
    local = {s: exact for s, exact in found.items() if not _outside_cast(packet, s)}
    if local and packet["identity"]["character"] in local:
        found = local
    evidence = {ref for subject in found for ref in matches[subject]}
    if not found:
        issues.append("unknown_name" if available else "no_active_names")
    else:
        expected = packet["identity"]["character"]
        subject = next(iter(found)) if len(found) == 1 else expected
        variants = preferred.get(subject, set()) if subject in found else set()
        if len(found) > 1 or len(variants) > 1:
            issues.append("ambiguous_name")
        query = packet["query"]
        outside = query.get("mapping_complete") and not set(found).intersection(query["characters"])
        if _speaker_conflict(packet) or (expected and expected not in found) or (not expected and outside):
            issues.append("role_collision")
        # A different character's primary spelling cannot promote this alias.
        exact = found.get(expected, any(found.values()))
        if not exact or (variants and label not in variants):
            if "ambiguous_name" not in issues:
                # A homonymous term or title is never a second speaker ID.
                uses = _context_spans(packet, label).get((0, len(label)), ())
                if any(ref not in evidence for ref, _, _ in uses) or any(
                        term["meaning"] not in found and _key(term["approved_text"]) == key
                        for term in packet.get("terms", ())):
                    issues.append("ambiguous_name")
            issues.append("alternate_spelling")
    return issues, sorted(evidence)


def _validate_labels(labels):
    if any(value is not None and not isinstance(value, str) for value in labels.values()):
        raise ValueError("Expected text or null for a speaker label")


def review_speakers(job, labels: dict[str, str | None], *, locale: str | None, consumer=None):
    """Review explicitly mapped unit IDs in one resolution. Never infer or assign a role.

    Pass the actual label locale, not a guessed target. Unknown inventory IDs
    and missing Bibles propagate the resolver's errors. An empty issue list
    means only that the supplied label has matching evidence.
    """
    language = canonical_locale(locale) if locale else None
    if not labels:
        return {}
    _validate_labels(labels)
    packets = bible.resolve_units(job, list(labels), consumer=consumer)
    result = {}
    for unit, packet in packets.items():
        issues, evidence = _review(packet, (labels[unit] or "").strip(), language)
        if evidence and not packet["identity"]["character"]:
            issues.append("unconfirmed_role")
        result[unit] = {"revision": packet["revision"], "issues": issues, "entry_ids": evidence}
    return result


def _decision_misses(decision, text):
    return bool(bible._decision_errors({"decisions": [decision], "conflicts": []}, text))


def _spans(text, value, sensitive=False):
    """Same word boundaries as Bible checks, plus offsets in the original text."""
    flags = 0 if sensitive else re.IGNORECASE
    return [m.span() for m in re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, flags)]


def _outside_cast(packet, subject):
    query = packet["query"]
    return (query.get("mapping_complete") and isinstance(subject, str)
            and subject.startswith("character:") and subject not in query.get("characters", ()))


def _name_boundaries(packet, text):
    """Only explicit compound names justify rejecting a partial space-delimited hit."""
    cuts = set()
    if not packet.get("entries"):
        return cuts
    plain = text.translate(_NAME_PUNCTUATION)
    for subject, value, _, _ in _names(packet):
        value = value.translate(_NAME_PUNCTUATION)
        if _outside_cast(packet, subject) or " " not in value.strip():
            continue
        for start, end in _spans(plain, value, True):
            for gap in re.finditer(r"\s+", text[start:end]):
                cuts.update((start + gap.start(), start + gap.end()))
    return cuts


def _partial_name(text, span, cuts):
    start, end = span
    joiners = "-\u2010\u2011'\u2019\u02bc"
    return (start in cuts or end in cuts
            or (start > 1 and text[start - 1] in joiners and text[start - 2].isalpha())
            or (end + 1 < len(text) and text[end] in joiners and text[end + 1].isalpha()))


def _name_parts(text, spans, cuts):
    whole, partial = [], []
    for span in spans:
        (partial if _partial_name(text, span, cuts) else whole).append(span)
    return whole, partial


def _decision_spans(decision, text, *, ignore_case=False):
    check = decision["check"]
    if check["kind"] == "register":
        return []
    forms = [check["value"]]
    if check["kind"] != "exact":
        forms.extend(check.get("forms", []))
    sensitive = not ignore_case and check.get("case_sensitive", False)
    spans = {hit for form in forms for hit in _spans(text, form, sensitive)}
    return sorted(spans.difference(_nested(spans)))


def _decision_note(decision, issue, spans, **evidence):
    return {"id": decision["id"], "revision": decision["revision"], "issue": issue,
            "evidence": {"kind": decision["check"]["kind"], "spans": spans, **evidence}}


def _speaker_conflict(packet):
    query = packet["query"]
    stated = query.get("conditions", {}).get("speaker")
    expected = packet["identity"]["character"]
    # Do not compare a free-text label with a stable character ID.
    return bool(expected and stated in query["characters"] and stated != expected)


def _direction_reason(packet, scope, occurrence):
    query = packet["query"]
    context = query.get("conditions", {})
    listener = context.get("listener")
    bound = scope.get("conditions", {})
    if _speaker_conflict(packet):
        return "speaker_conflict"
    if occurrence is not None:
        # Only a caller-verified DialogueMap.who row in the same ID space.
        # Scene membership never selects an occurrence or an audience.
        if (not isinstance(occurrence, dict) or not occurrence.get("occurrence")
                or occurrence.get("scene") not in query.get("scenes", [])):
            return "occurrence_scope"
        speaker = packet["identity"]["character"]
        if not speaker or occurrence.get("speaker") != speaker:
            return "speaker_unverified"
        audience = occurrence.get("addressee")
        if not isinstance(audience, list) or not audience or not all(
                isinstance(person, str) and person.strip() for person in audience):
            return "audience_unknown"
        if len(set(audience)) > 1:
            return "multiple_addressees"
        if listener and listener != audience[0]:
            return "listener_conflict"
    if context.get("number") == "unknown":
        return "audience_unknown"
    if context.get("number") == "plural" and bound.get("number") != "plural":
        return "number_unbound"
    if "relationship" in bound and not (bound.get("speaker") and bound.get("listener")):
        return "relationship_without_direction"
    if not bound.get("listener"):
        if bound.get("speaker"):
            return "speaker_without_listener"
        if scope.get("characters"):
            return "membership_without_direction"
    return None


def _address_notes(packet, text, *, occurrence=None):
    notes = []
    listener = packet["query"].get("conditions", {}).get("listener")
    cuts = _name_boundaries(packet, text) if packet["decisions"] else set()
    for decision in packet["decisions"]:
        check = decision["check"]
        if check["kind"] not in {"address_form", "register"} and not (
                decision.get("category") == "form_of_address" and check["kind"] in {"contains", "exact"}):
            continue
        scope = decision.get("scope", {})
        characters = scope.get("characters", [])
        if check["kind"] == "register":
            issue = "review_register"
        elif _decision_misses(decision, text):
            issue = "address_form_missing"
        elif not any(bible._contains(text, form, True)
                     for form in [check["value"], *check.get("forms", [])]):
            issue = "review_address_case"
        else:
            issue = "review_address_in_context"
        spans = _decision_spans(decision, text)
        whole, partial = _name_parts(text, spans, cuts)
        if partial and whole and issue == "review_address_in_context":
            forms = [check["value"], *check.get("forms", ())]
            if not any(text[a:b] in forms for a, b in whole):
                issue = "review_address_case"
        note = _decision_note(decision, issue, whole,
                              listener=listener, characters=list(characters))
        reason = _direction_reason(packet, scope, occurrence)
        if partial:
            note["evidence"]["partial_spans"] = partial
        if not reason and _outside_cast(packet, decision.get("subject")):
            reason = "subject_outside_cast"
        if not reason and partial and not whole:
            reason = "partial_name"
        if reason:
            note["evidence"].update(direction_reason=reason, lexical_issue=issue)
            note["issue"] = "review_address_scope"
        notes.append({**note, "review_direction": True})
    return notes


def _inflections(text, value, sensitive):
    """Conservative German suffix clues only. Never count them as approved forms."""
    first, space, rest = value.partition(" ")
    if not value[-1].isalpha() or len(value.split()[-1]) < 4:
        return []
    suffix = r"(?:es|s|en|n)"
    patterns = [re.escape(value) + suffix]
    if space and len(first) >= 5 and first.endswith(("er", "es", "en", "em")):
        patterns.append(re.escape(first[:-2]) + r"(?:e|en|em|er|es) " + re.escape(rest) + suffix + "?")
    pattern = r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)"
    return [m.span() for m in re.finditer(pattern, text, 0 if sensitive else re.IGNORECASE)
            if m.group().casefold() != value.casefold()]


def _nested(spans):
    """Mark strictly contained spans without letting equal or crossing hits hide each other."""
    covered = {}
    outer = None
    for hit in sorted(set(spans), key=lambda s: (s[0], -s[1])):
        if outer and hit[1] <= outer[1]:
            covered[hit] = outer
        else:
            outer = hit
    return covered


def _term_hits(text, value, sensitive):
    if not sensitive:
        text, value = text.translate(_APOSTROPHES), value.translate(_APOSTROPHES)
    hits = _spans(text, value, sensitive)
    # A substring without word boundaries warrants review, not a confirmed hit.
    embedded = []
    if not hits and _UNSPACED.search(value):
        embedded = [m.span() for m in re.finditer(re.escape(value), text)]
    return hits, embedded


def _context_spans(packet, text):
    """Keep distinct active senses for a shared surface form."""
    claims = {}
    plain = text.translate(_APOSTROPHES)
    characters = set(packet["query"].get("characters", []))
    characters.add(packet.get("identity", {}).get("character"))
    for entry in packet.get("entries", ()):
        if entry["status"] != "confirmed" or entry.get("preserve_ambiguity"):
            continue
        category = entry.get("category")
        subject = entry.get("subject")
        if _outside_cast(packet, subject):
            continue
        if entry["kind"] == "world_fact" and entry["predicate"] == "name":
            if category in {"term", "pronunciation"} or subject.startswith("actor:"):
                continue
            if subject not in characters and category not in {"place", "title"}:
                continue
            forms = [entry["value"]]
        elif entry["kind"] == "localization_decision":
            check = entry["check"]
            if (check["kind"] != "address_form"
                    and category not in {"proper_name", "form_of_address", "place", "title"}):
                continue
            if check["kind"] not in {"address_form", "contains", "exact"}:
                continue
            forms = [check["value"]]
            if check["kind"] != "exact" and not _spans(plain, forms[0].translate(_APOSTROPHES), True):
                forms.extend(check.get("forms", ()))
        else:
            continue
        meanings = set(entry.get("references", ())) | set(entry.get("scope", {}).get("terms", ()))
        for form in forms:
            if not isinstance(form, str) or not form.strip():
                continue
            # A common noun in lowercase does not establish a capitalized name.
            normalized = form.translate(_APOSTROPHES)
            hits, embedded = _term_hits(plain, normalized, True)
            for span in hits + embedded:
                claims.setdefault(span, []).append((entry["id"], subject, meanings))
    return claims


def _glossary_notes(packet, text, source=None):
    notes = []
    by_meaning = {}
    matches = {}
    targets, originals = [], []
    cuts = _name_boundaries(packet, text) if packet["decisions"] else set()
    source_cuts = _name_boundaries(packet, source) if source and packet["decisions"] else set()
    german = any(tag.split("-")[0] == "de" for tag in packet["query"]["locales"])
    for decision in packet["decisions"]:
        if decision.get("category") != "proper_name" or decision.get("preserve_ambiguity"):
            continue
        if decision["check"]["kind"] not in {"contains", "exact"}:
            continue
        spans = _decision_spans(decision, text)
        spans, partial = _name_parts(text, spans, cuts)
        targets.extend(spans)
        variants = []
        if decision["check"].get("case_sensitive"):
            possible, _ = _name_parts(text, _decision_spans(decision, text, ignore_case=True), cuts)
            variants = sorted(set(possible) - set(spans))
        if _decision_misses(decision, text) or (partial and not spans):
            notes.append(_decision_note(decision, "protected_name_missed", spans,
                                        case_variants=variants, partial_spans=partial))
        elif variants:
            notes.append(_decision_note(decision, "review_name_case", spans, case_variants=variants))
        if source is not None and decision["check"]["kind"] == "contains":
            before, _ = _name_parts(source, _decision_spans(decision, source), source_cuts)
            if len(before) > 1 and 0 < len(spans) < len(before):
                notes.append(_decision_note(decision, "review_name_count", spans, source_spans=before))

    claims = _context_spans(packet, text) if packet["terms"] else {}
    targets.extend(claims)
    embedded_hits = {}
    for term in packet["terms"]:
        meaning = term["meaning"]
        by_meaning[meaning] = term
        if meaning in matches:
            continue
        sensitive = term.get("case_sensitive", False)
        hits, embedded_hits[meaning] = _term_hits(text, term["approved_text"], sensitive)
        before = _term_hits(source, term["source_text"], sensitive)[0] if source is not None else []
        matches[meaning] = hits, before
        targets.extend(hits)
        originals.extend(before)
    nested, original_nested = _nested(targets), _nested(originals)
    target_owner = {span: key for key, (hits, _) in matches.items() for span in hits}
    source_owner = {span: key for key, (_, hits) in matches.items() for span in hits}
    for meaning, (hits, before) in matches.items():
        term = by_meaning[meaning]
        free = [s for s in hits if s not in nested]
        expected = [s for s in before if s not in original_nested]
        candidates = free or embedded_hits[meaning]
        shared = {span: [ref for ref, subject, refs in claims.get(span, ())
                         if subject != meaning and meaning not in refs] for span in candidates}
        separate = [span for span in free if not shared[span]]
        if candidates and any(shared.values()) and len(separate) < max(1, len(expected)):
            notes.append({"id": term["term_id"], "issue": "review_term_conflict",
                          "evidence": {"meaning": meaning, "spans": [s for s in candidates if shared[s]],
                                       "related_ids": sorted({ref for ids in shared.values() for ref in ids}),
                                       "evidence_ids": list(term.get("evidence_ids", []))}})
            continue
        if free and len(free) >= len(expected):
            continue
        if before and hits and not expected and not free:
            # The same enclosing concept already accounts for both sides.
            left = [source_owner[original_nested[s]] for s in before]
            right = [target_owner.get(nested[s]) for s in hits]
            if left == right:
                continue
        variants = _inflections(text, term["approved_text"], term.get("case_sensitive", False)) if german else []
        if variants:
            issue = "review_term_inflection"
        elif (hits and not free) or embedded_hits[meaning]:
            issue = "review_term_overlap"
        elif len(expected) > 1:
            issue = "review_term_count"
        else:
            issue = "approved_term_missing"
        notes.append({"id": term["term_id"], "issue": issue,
                      "evidence": {"meaning": meaning, "evidence_ids": list(term.get("evidence_ids", [])),
                                   "spans": free, "source_spans": expected, "source_supplied": source is not None,
                                   "nested": [(s, nested[s]) for s in hits if s in nested],
                                   "possible_forms": variants}})

    for decision in packet["decisions"]:
        if decision.get("category") != "term" or decision["check"]["kind"] not in {"contains", "exact"}:
            continue
        if _decision_misses(decision, text):
            notes.append(_decision_note(decision, "term_decision_missed", _decision_spans(decision, text)))
        if decision["check"]["kind"] == "contains":
            meanings = set(decision.get("references", [])) | set(decision.get("scope", {}).get("terms", []))
            if len(meanings) == 1:
                term = by_meaning.get(next(iter(meanings)))
                if term and _decision_misses(decision, term["approved_text"]):
                    note = _decision_note(decision, "review_term_conflict", _decision_spans(decision, text),
                                          meaning=term["meaning"], evidence_ids=list(term["evidence_ids"]))
                    notes.append({**note, "term_id": term["term_id"]})
    return notes


def _text_review(packet, text, language, source=None):
    issues = _scope_issues(packet, language)
    if not text.strip():
        issues.append("missing_translation")
    return {"issues": issues, "address": [] if issues else _address_notes(packet, text),
            "glossary": [] if issues else _glossary_notes(packet, text, source)}


def preview_notes(packet, text, locale, source=None):
    """Reuse the exact active packet behind a manual review. No second resolution."""
    result = _text_review(packet, text, canonical_locale(locale), source)
    active = {term["term_id"]: term["approved_text"] for term in packet["terms"]}
    active_rules = {d["id"]: d["check"]["value"] for d in packet["decisions"]}
    notes = []
    for group in ("address", "glossary"):
        for note in result[group]:
            ref = note["id"]
            expected = active.get(ref) if "kind" not in note["evidence"] else active_rules.get(ref)
            evidence = note["evidence"]
            saved = {"kind": group, "issue": note["issue"], "id": ref, "expected": expected}
            if note["issue"] in ("review_name_count", "review_term_count", "review_term_overlap"):
                saved.update(original_count=len(evidence.get("source_spans", ())),
                             target_count=len(evidence["spans"]))
            if evidence.get("related_ids"):
                saved["related_ids"] = evidence["related_ids"]
            variants = evidence.get("possible_forms") or evidence.get("case_variants")
            if variants:
                saved["variants"] = [text[a:b] for a, b in variants[:3]]
            notes.append(saved)
    from ..text.brief_view import address_direction
    review = {"notes": notes, "issues": result["issues"]}
    cue = address_direction(packet, source, locale) if not result["issues"] else None
    if cue:
        review["delivery"] = {**cue, "courtesy": bool(re.search(r"\bbitte\b", text, re.I))}
    return review


def review_translations(job, translations: dict[str, str], *, locale: str | None,
                        labels=None, label_locale=None, sources=None, consumer=None):
    """Report separate review hints on already mapped reference translations.

    Optional sources are caller-supplied original lines for count hints only.
    Label language is independent of translation language. Decisions and terms
    are resolved once for the supplied inventory IDs. No result grants approval.
    """
    sources = {} if sources is None else sources
    if set(sources) - translations.keys() or any(not isinstance(v, str) for v in sources.values()):
        raise ValueError("Expected source text for mapped units only")
    labels = {} if labels is None else labels
    if set(labels) - translations.keys():
        raise ValueError("Unmapped speaker label")
    _validate_labels(labels)
    if any(not isinstance(v, str) for v in translations.values()):
        raise ValueError("Expected translation text")
    if not translations:
        return {}
    language = canonical_locale(locale) if locale else None
    label_language = canonical_locale(label_locale) if label_locale else None
    packets = bible.resolve_units(job, list(translations), consumer=consumer)
    result = {}
    for unit, packet in packets.items():
        text = translations[unit]
        if unit in labels:
            role, ids = _review(packet, (labels[unit] or "").strip(), label_language)
            if ids and not packet["identity"]["character"]:
                role.append("unconfirmed_role")
        else:
            role, ids = ["no_label_supplied"], []
        result[unit] = {
            "revision": packet["revision"],
            **_text_review(packet, text, language, sources.get(unit)),
            "role": {"issues": role, "entry_ids": ids,
                     "findings": [{"issue": issue, "evidence": {"entry_ids": list(ids)}}
                                  for issue in role]},
            "uncertain_context": bool(packet["uncertain"]),
        }
    return result


# Surface comparisons only. Do not infer speakers, identity or logical polarity.
_WRAP = re.compile(r"[ \t]*(?:\r\n?|\n|\u2028|\u2029)[ \t]*")
_HSPACE = r"[ \t\u00a0\u2009\u202f]*"
_DATE = rf"\d{{1,2}}{_HSPACE}[./]{_HSPACE}\d{{1,2}}{_HSPACE}[./]{_HSPACE}\d{{4}}(?!\d)"
_NUMBER_BODY = (
    rf"(?:{_DATE}|(?:[$\u20ac\u00a3]{_HSPACE})?"
    rf"(?:[+\-]|\u2212{_HSPACE})?[.,]?\d+(?:[.,:/\u00a0\u2009\u202f]\d+)*(?:{_HSPACE}[%\u2030$\u20ac\u00a3])?)"
)
_NUMBER = re.compile(r"(?<!\w)" + _NUMBER_BODY)
_GROUPS = {
    "de": re.compile(r"\d{1,3}(?:[.\u00a0\u2009\u202f]\d{3})+(?:,\d+)?"),
    "en": re.compile(r"\d{1,3}(?:[,\u00a0\u2009\u202f]\d{3})+(?:\.\d+)?"),
}
_NEGATION = {tag: re.compile(review_strings("subtitle", tag)["negation"], re.I)
             for tag in ("de", "en")}
_NEGATIVE_PREFIX = review_strings("subtitle", "de")["negative_prefix"]
_QUOTED = re.compile(
    r'"[^"]+"|\u201e[^\u201c]+\u201c|\u201c[^\u201d]+\u201d|'
    r'\u00ab[^\u00bb]+\u00bb|\u00bb[^\u00ab]+\u00ab|'
    r'\u2039[^\u203a]+\u203a|\u203a[^\u2039]+\u2039|\u201a[^\u2018]+\u2018|'
    r"(?<!\w)'(?:[^']|'(?=\w))+'(?!\w)|\u2018(?:[^\u2019]|\u2019(?=\w))+\u2019(?!\w)"
)
_NAME_PUNCT = str.maketrans("\u2010\u2011\u2019", "--'")
_JOINER = re.compile(r"(?<=\w)['\u2019\u2018\u02bc\-\u2010\u2011](?=\w)")


def _without_shared_quotes(left, right):
    """Anchor repeated markers to unchanged quotes, retaining raw string offsets."""
    def counts(text):
        return Counter(match[0][1:-1] for match in _QUOTED.finditer(text))

    common = counts(left) & counts(right)
    if not common:
        return left, right

    def mask(text):
        remaining = common.copy()

        def hide(match):
            key = match[0][1:-1]
            if not remaining[key]:
                return match[0]
            remaining[key] -= 1
            return "\0" * len(match[0])

        return _QUOTED.sub(hide, text)

    return mask(left), mask(right)


def _number_key(raw, locale):
    # Only remove grouping marks that conform to the declared convention.
    tag = locale.split("-")[0]
    raw = raw.replace(" ", "").replace("\t", "")
    raw = re.sub(r"(?<!\d)[\u00a0\u2009\u202f]+|[\u00a0\u2009\u202f]+(?!\d)", "", raw)
    value = raw.strip("+\u2212-$\u20ac\u00a3%\u2030")
    raw = raw.replace("\u2212", "-")
    if locale in {"es-ES", "it-IT"}:
        tag = "de"
    if tag == "fr" and re.fullmatch(r"\d{1,3}(?:[\u00a0\u2009\u202f]\d{3})+(?:,\d+)?", value):
        return raw.replace(value, re.sub(r"[\u00a0\u2009\u202f]", "", value))
    if tag in _GROUPS and locale not in {"de-CH", "de-LI"} and _GROUPS[tag].fullmatch(value):
        marks = r"[.\u00a0\u2009\u202f]" if tag == "de" else r"[,\u00a0\u2009\u202f]"
        return raw.replace(value, re.sub(marks, "", value))
    return raw


def _negation_key(raw):
    token = raw.casefold().replace("\u2019", "'")
    if token == "cannot" or token.endswith("n't"):
        return "not"
    if token.startswith(_NEGATIVE_PREFIX):
        return _NEGATIVE_PREFIX
    return token


_DISCRETIONARY = re.compile(
    r"(?<=\w)[\u00ad\u2010-][ \t]*(?:\r\n?|\n|\u2028|\u2029)[ \t]*(?=\w)|[\u00ad\u200b]"
)


def has_negation_mark(text, locale):
    """Return None outside the subtitle lexicon so unknown languages stay unchecked."""
    pattern = _NEGATION.get((locale or "").split("-")[0])
    if not pattern or not text or not text.strip():
        return None
    return bool(_negation_marks(text,pattern,locale))


def _negation_marks(text, pattern, locale):
    """Match the configured lexicon without losing raw offsets at soft breaks."""
    if not pattern:
        return []
    skipped = {i for m in _DISCRETIONARY.finditer(text) for i in range(*m.span())}
    positions = [i for i in range(len(text)) if i not in skipped]
    plain = "".join(text[i] for i in positions)
    plain = re.sub(r"(?<=\w)[\u02bc\u2018](?=\w)", "'", plain)
    marks = []
    for match in pattern.finditer(plain):
        start, end = match.span()
        # A word boundary at a hyphen need not be a standalone cue.
        if (start >= 2 and plain[start - 1] in "-\u2010\u2011" and plain[start - 2].isalpha()
                or end + 1 < len(plain) and plain[end] in "-\u2010\u2011" and plain[end + 1].isalpha()):
            continue
        if locale.split("-")[0] == "en" and match[0] in {"No", "NO"}:
            if (re.search(r"\b(?:Mr|Mrs|Ms|Dr|Prof)\.?\s+$", plain[max(0, start - 16):start], re.I)
                    or re.match(r"\s+\d", plain[end:end + 16])):
                continue
        marks.append((_negation_key(match[0]), (positions[start], positions[end - 1] + 1)))
    return marks


_UNIT_SUFFIX = re.compile(
    r"\s*(?:(?:,[-\u2013]\s*)?(?P<money>EUR|Euro|USD|CHF|Cent|[$\u20ac\u00a3])"
    r"|(?P<unit>km/h|km|cm|mm|mg|kg|ml|min|m|g|l|h|\u00b0[CF]|%))(?!\w)")
_MONEY_PREFIX = re.compile(r"(?<!\w)(EUR|USD|CHF|[$\u20ac\u00a3])\s*$")
_VALUE_MARKS = "%\u2030$\u20ac\u00a3"


_WIDTH = str.maketrans(
    "\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff1a\uff05\uff0d\uff0b\uff0e\uff0c",
    "0123456789:%-+.,")
_CHAPTER = re.compile(r"\b(?:Kapitel|Chapter|Chapitre|Cap\u00edtulo|Capitolo)\s+$", re.I)
_MERIDIEM = rf"[aApP]\.?{_HSPACE}[mM]\.?(?!\w)"
_CLOCK = rf"\d{{1,2}}{_HSPACE}:{_HSPACE}\d{{2}}(?:{_HSPACE}:{_HSPACE}\d{{2}})?(?![\d:])"
_HOUR = rf"\d{{1,2}}{_HSPACE}h{_HSPACE}\d{{2}}(?!\d)"
_WITH_PERIOD = re.compile(
    rf"(?<!\w)(?P<clock>(?:{_CLOCK}|\d{{1,2}}){_HSPACE}{_MERIDIEM}|{_CLOCK})|{_NUMBER.pattern}")
_FRENCH = re.compile(rf"(?<!\w)(?P<clock>{_HOUR}|{_CLOCK})|{_NUMBER.pattern}")
_JAPANESE = re.compile(
    rf"(?<![a-zA-Z0-9_])(?P<period>\u5348[\u524d\u5f8c])?(?P<clock>{_CLOCK})|(?P<jp_time>(?:\u5348[\u524d\u5f8c])?\d{{1,2}}(?=\u6642)|(?<=\u6642)\d{{1,2}}(?=\u5206))"
    rf"|(?<![a-zA-Z0-9_]){_NUMBER_BODY}")
_OTHER = re.compile(rf"(?<!\w)(?P<clock>{_CLOCK})|{_NUMBER.pattern}")


def _clock_key(raw):
    value = "".join(raw.lower().split()).replace(".", "").replace("h", ":")
    meridiem = value[-2:] if value.endswith(("am", "pm")) else ""
    fields = value.removesuffix(meridiem).split(":")
    hour = int(fields[0])
    invalid = not (1 <= hour <= 12 if meridiem else 0 <= hour <= 23)
    invalid |= any(int(field) >= 60 for field in fields[1:])
    if invalid:
        return raw, "clock_range"
    return ":".join([str(hour), *fields[1:]]) + meridiem, None


def _date_swap(first, second):
    if not re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", first):
        return False
    a, b, year = first.split("/")
    return a != b and 1 <= int(a) <= 12 and 1 <= int(b) <= 12 and second == f"{b}/{a}/{year}"


def _numeric_key(match, locale):
    raw = match.group()
    if match.lastgroup == "clock":
        period = match.groupdict().get("period") or ""
        key, reason = _clock_key(raw[len(period):])
        return period + key, reason
    if match.lastgroup == "jp_time":
        return re.sub(r"\d+", lambda n: str(int(n[0])), raw), None
    if (locale.split("-")[0] == "de" and re.fullmatch(r"\d{1,2}\.\d{2}", raw)
            and re.match(r"[ \t]+Uhr\b", match.string[match.end():match.end() + 16])):
        return _clock_key(raw.replace(".", ":"))
    if re.fullmatch(_DATE, raw):
        first, second, year = re.findall(r"\d+", raw)
        a, b = int(first), int(second)
        separator = "/" if "/" in raw else "."
        return separator.join((str(a), str(b), year)), None
    prefix = match.string[max(0, match.start() - 24):match.start()]
    if _CHAPTER.search(prefix) and re.fullmatch(r"\d+[.,]\d{3}|0\d+", raw):
        return raw, "chapter_or_grouping"
    if re.search(r"(?:^|\s)-[ \t]+$", prefix):
        return "dash:" + raw, "dash_or_sign"
    return _number_key(raw, locale), None


def _amounts(text, locale):
    """Keep number offsets separate from an optional adjacent unit."""
    tag = locale.split("-")[0]
    scanner = {"en": _WITH_PERIOD, "es": _WITH_PERIOD, "fr": _FRENCH, "ja": _JAPANESE}.get(tag, _OTHER)
    text = text.translate(_WIDTH)
    for match in scanner.finditer(text):
        start, end = match.span()
        key, reason = _numeric_key(match, locale)
        if reason == "dash_or_sign":
            start = text.rindex("-", 0, start)
        unit = next((symbol for symbol in _VALUE_MARKS if symbol in key), "")
        left, right = start, end
        if not unit:
            suffix = _UNIT_SUFFIX.match(text, end)
            prefix = _MONEY_PREFIX.search(text, max(0, start - 12), start)
            if suffix:
                unit = suffix["money"] or suffix["unit"]
                right = suffix.end()
            elif prefix:
                unit = prefix[1]
                left = prefix.start()
        if unit in {"EUR", "Euro", "\u20ac"}:
            unit = "EUR"
        yield (key.strip(_VALUE_MARKS), unit), (start, end), (left, right), reason


def _ambiguities(left, right, spans_a, spans_b, first, second):
    reasons = set()
    for rows, spans in ((left, spans_a), (right, spans_b)):
        changed = set(map(tuple, spans))
        reasons.update(why for _, digits, full, why in rows if why and
                       (digits in changed or full in changed))
    if len(left) == len(right):
        for x, y in zip(left, right):
            for dotted, clock in ((x[0][0], y[0][0]), (y[0][0], x[0][0])):
                if re.fullmatch(r"\d{1,2}\.\d{2}", dotted) and dotted.replace(".", ":") == clock:
                    reasons.add("clock_or_decimal")
            if _date_swap(x[0][0], y[0][0]):
                reasons.add("date_order")
            if x[0][0] == y[0][0] and {x[0][1], y[0][1]} == {"", "%"}:
                # A word next to the unmarked value may be a written unit.
                # Never silently equate it with a percent sign.
                text, end = (second, y[1][1]) if x[0][1] else (first, x[1][1])
                if re.match(r"[ \t\u00a0\u202f]+[^\W\d_]", text[end:end + 32]):
                    reasons.add("percent_context")
    return sorted(reasons)


def _amount_changes(left, right):
    # A changed unit deserves its own span even if the digits stayed identical.
    def marks(rows, other):
        for i, (key, digits, full, _) in enumerate(rows):
            use_full = len(rows) == len(other) and key[1] != other[i][0][1]
            yield key, full if use_full else digits

    return _changed_marks(list(marks(left, right)), list(marks(right, left)))


def _subtitle_marks(text, locale, names):
    numbers = list(_amounts(text, locale))
    pattern = _NEGATION.get(locale.split("-")[0])
    markers = _negation_marks(text, pattern, locale)
    # One-to-one replacements keep raw offsets stable across quote and dash styles.
    plain = text.translate(_NAME_PUNCT)
    hits = set()
    for name in names:
        parts = name.translate(_NAME_PUNCT).split()
        if len(parts) == 1:
            hits.update(_spans(plain, parts[0]))
        else:
            phrase = r"\s+".join(map(re.escape, parts))
            hits.update(m.span() for m in re.finditer(r"(?<!\w)" + phrase + r"(?!\w)", plain, re.I))
    forms = {" ".join(name.translate(_NAME_PUNCT).split()) for name in names}
    people, literal = [], []
    for a, b in sorted(hits.difference(_nested(hits))):
        item = (_key(text[a:b]), (a, b))
        people.append(item)
        if " ".join(plain[a:b].split()) in forms:
            literal.append(item)
    return {"number": numbers, "negation": markers, "proper_name": people, "literal": literal}


def _changed_marks(left, right):
    """Preserve occurrence order and exclude equal runs, including unchanged quotes."""
    a, b = [v for v, _ in left], [v for v, _ in right]
    if a == b:
        return [], []
    source, target = [], []
    for op, i, j, k, end in SequenceMatcher(None, a, b).get_opcodes():
        if op != "equal":
            source.extend(list(span) for _, span in left[i:j])
            target.extend(list(span) for _, span in right[k:end])
    return source, target


def _visible_marks(text):
    # A grouping mark between digits is distinct from spacing at a date separator.
    return re.sub(r"\s+", "", re.sub(r"(?<=\d)[\u00a0\u2009\u202f](?=\d)", "_", text))


def _punctuation_view(text, locale):
    # Preserve word boundaries and internal apostrophes/hyphens. In particular
    # "re-sign" and "resign" are not interchangeable punctuation variants.
    text = _NUMBER.sub(lambda m: _number_key(m.group(), locale), text)
    text = _JOINER.sub(lambda m: "'" if m.group() in "'\u2019\u2018\u02bc" else "-", text)
    return re.findall(r"\w+(?:['-]\w+)*|[^\w\s.,!?:;\u2026\u3002\uff01\uff1f"
                      r"\u00ab\u00bb\u2039\u203a\u2018-\u201f\"'()\[\]\u2013\u2014-]", text)


def _changed_range(a, b):
    # Smallest single differing range, linear even for long repeated strings.
    start = 0
    limit = min(len(a), len(b))
    while start < limit and a[start] == b[start]:
        start += 1
    end = 0
    while end < limit - start and a[-1 - end] == b[-1 - end]:
        end += 1
    return tuple([[start, len(text) - end]] if len(text) - end > start else [] for text in (a, b))


_CLAUSE_BREAK = re.compile(r"[.!?\u2026]+(?=\s|$)\s*|[\r\n\u2028\u2029]+")


def _placed_negations(text, marks):
    """Anchor a marker to its clause, independent of wrapping after punctuation."""
    masked = list(text)
    for _, (start, end) in marks:
        masked[start:end] = " " * (end - start)
    skeleton = "".join(masked)
    words = [re.findall(r"\w+", part.casefold()) for part in _CLAUSE_BREAK.split(skeleton)]
    boundaries = iter(_CLAUSE_BREAK.finditer(text))
    boundary = next(boundaries, None)
    index, located = 0, []
    for key, (start, end) in marks:
        while boundary and start >= boundary.end():
            index += 1
            boundary = next(boundaries, None)
        located.append(((key, index), (start, end)))
    return words, located


def _negation_changes(a, b, left, right):
    if left and right:
        words_a, positions_a = _placed_negations(a, left)
        words_b, positions_b = _placed_negations(b, right)
        if words_a == words_b:
            return _changed_marks(positions_a, positions_b)
    return _changed_marks(left, right)


def _strip_labels(text, labels):
    """Only explicit line-aligned metadata may remove an exact speaker prefix."""
    lines = text.splitlines(keepends=True)
    if len(labels) != len(lines):
        raise ValueError("Expected one confirmed label or None per line")
    parts, positions = [], []
    start = 0
    for line, label in zip(lines, labels):
        skip = 0
        if label is not None:
            if not isinstance(label, str) or not label.strip() or len(label.splitlines()) != 1:
                raise ValueError("Expected a nonempty speaker label")
            literal = re.escape(label)
            match = re.match(rf"[ \t]*(?:{literal}:|\[{literal}\])[ \t]*", line)
            if match:
                skip = match.end()
        parts.append(line[skip:])
        positions.extend(range(start + skip, start + len(line)))
        start += len(line)
    return "".join(parts), positions


def compare_subtitle(translation, subtitle, *, locale, names=(), speaker_labels=(), mark_ambiguity=False):
    """Compare one linked plain-text pair. Report spans in the unmodified strings.

    Optional speaker_labels is a shared tuple of verified line labels or None
    entries for two aligned lists of lines. Never derive labels from names.
    Set mark_ambiguity=True for optional numeric review reasons on evidence.
    """
    if not speaker_labels or not all(isinstance(v, str) and v for v in (translation, subtitle)):
        return _compare_payload(translation, subtitle, locale=locale, names=names, mark_ambiguity=mark_ambiguity)
    if not isinstance(speaker_labels, (list, tuple)):
        raise TypeError("Expected a sequence of confirmed labels")
    left, a = _strip_labels(translation, speaker_labels)
    right, b = _strip_labels(subtitle, speaker_labels)
    report = _compare_payload(left, right, locale=locale, names=names, mark_ambiguity=mark_ambiguity)
    for note in report["evidence"]:
        for key, positions in (("translation", a), ("subtitle", b)):
            note[key] = [[positions[i], positions[j - 1] + 1] for i, j in note[key]]
    return report


def _compare_payload(translation, subtitle, *, locale, names=(), mark_ambiguity=False):
    """Compare one linked plain-text pair. Spans are half-open Python character offsets.

    Provide only names evidenced for this context. No finding is an approval.
    """
    if any(v is not None and not isinstance(v, str) for v in (translation, subtitle)):
        raise TypeError("Expected text or None")
    if not all(v and any(c.isalnum() for c in v) for v in (translation, subtitle)):
        return {"kind": "no_evidence", "evidence": []}
    if translation == subtitle:
        return {"kind": "exact", "evidence": []}
    if _WRAP.sub(" ", translation.strip("\r\n\u2028\u2029")) == _WRAP.sub(" ", subtitle.strip("\r\n\u2028\u2029")):
        return {"kind": "line_break", "evidence": []}

    if re.sub(r"\s+", " ", translation) == re.sub(r"\s+", " ", subtitle):
        left, right = _changed_range(translation, subtitle)
        return {"kind": "text", "evidence": [{"kind": "text", "translation": left, "subtitle": right}]}
    tag = canonical_locale(locale) if locale else ""
    if isinstance(names, str):
        raise TypeError("Expected a sequence of names")
    names = tuple(dict.fromkeys(names))
    if not all(isinstance(name, str) and name.strip() for name in names):
        raise ValueError("Expected nonempty names")
    first, second = _without_shared_quotes(translation, subtitle)
    left = _subtitle_marks(first, tag, names)
    right = _subtitle_marks(second, tag, names)
    evidence = []
    for kind in ("number", "negation", "proper_name"):
        if kind == "number":
            a, b = _amount_changes(left[kind], right[kind])
        elif kind == "negation":
            a, b = _negation_changes(first, second, left[kind], right[kind])
        else:
            a, b = _changed_marks(left[kind], right[kind])
        if kind == "proper_name" and (a or b):
            # Neither capitalization alone nor a lowercase homograph establishes identity.
            a, b = _changed_marks(left["literal"], right["literal"])
        if a or b:
            note = {"kind": kind, "translation": a, "subtitle": b}
            if kind == "number" and mark_ambiguity:
                reasons = _ambiguities(left[kind], right[kind], a, b, first, second)
                if reasons:
                    note["ambiguous"] = reasons
            evidence.append(note)
    if not evidence:
        same = _punctuation_view(translation, tag) == _punctuation_view(subtitle, tag)
        kind = "punctuation" if same and _visible_marks(translation) != _visible_marks(subtitle) else "text"
        a, b = _changed_range(translation, subtitle)
        evidence.append({"kind": kind, "translation": a, "subtitle": b})
    return {"kind": evidence[0]["kind"], "evidence": evidence}
