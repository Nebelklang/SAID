"""Bounded local projections over checked dialogue records."""
from __future__ import annotations

import base64
from collections import Counter

from said.core.project import canonical_locale
from said.core.schema import validate_shape

from . import catalogue as maps, service, takes

VIEWS = ("translate", "timing", "speaker_audit", "cast", "assets", "coverage")


def _cursor(key, binding, selection):
    stamp = maps.sha256(maps.compact_json([binding, selection]))
    payload = maps.compact_json([stamp, *key])
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _resume(cursor, binding, selection):
    if cursor is None:
        return None
    maps.require(len(cursor) <= 8192, "Invalid dialogue query cursor")
    try:
        payload = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        stamp, line, occurrence = maps.read_json(payload)
    except (TypeError, ValueError):
        raise ValueError("Invalid dialogue query cursor") from None
    expected = maps.sha256(maps.compact_json([binding, selection]))
    maps.require(stamp == expected and isinstance(line, str) and isinstance(occurrence, str),
                 "Dialogue cursor belongs to a different query")
    return line, occurrence


def _rows(dialogue, view, locale, scene, line, include_text, cache, with_sources, filters, chapter_independent):
    cast = {}
    items = dialogue.lines.items() if line is None else [(line, dialogue.lines[line])]
    for line_id, row in sorted(items):
        occurrences = [
            occ for occ in row["occurrences"]
            if (scene is None or occ["scene"] == scene)
            and all(value in occ.get("chapters", ()) if field == "chapter" else occ.get(field) == value
                    for field, value in filters.items())
            and (not chapter_independent or occ.get("chapters") == [])
        ]
        if not occurrences:
            continue
        who = ({r["occurrence"]: r for r in dialogue.who(line_id, locale)}
               if view in {"cast", "speaker_audit", "translate"} else {})
        language = row["languages"].get(locale, {})
        audio = language.get("audio", [])
        local_text = None
        for occ in sorted(occurrences, key=lambda item: item["id"]):
            identity = who.get(occ["id"], {})
            speaker = identity.get("speaker")
            if view == "cast":
                if speaker is None:
                    continue
                summary = cast.setdefault(speaker, {"speaker": speaker, "occurrences": 0})
                if "label" in identity:
                    summary["label"] = identity["label"]
                if "voice_cast" in identity:
                    summary["voice_cast"] = identity["voice_cast"]
                summary["occurrences"] += 1
                continue
            facts = {"line_id": line_id, "occ": occ["id"], "scene": occ["scene"]}
            if view == "speaker_audit":
                facts.update(speaker=speaker, addressee=identity["addressee"])
                attribution = identity.get("attribution", identity.get("role_attribution", {}))
                if "confidence" in attribution:
                    facts["confidence"] = attribution["confidence"]
                if attribution.get("archive"):
                    facts["archive"] = True
                if attribution.get("evidence"):
                    facts["evidence"] = (attribution["evidence"] if with_sources
                                         else [entry["kind"] for entry in attribution["evidence"]])
            elif view in {"timing", "assets"}:
                scope = ("chapters", "mission", "episode", "branch")
                if view == "assets" or filters or chapter_independent:
                    facts.update({field: occ[field] for field in scope if field in occ})
                audio_fields = ("id", "pattern", "key", "sha256", "clip") if view == "assets" else (
                    "id", "duration_ms", "speech", "speech_samples", "clip", "timing_state")
                take = occ.get("take", {}).get(locale)
                facts["audio"] = [
                    {key: entry[key] for key in audio_fields if key in entry}
                    for entry in audio if not take or entry["id"] == take
                ]
                if view == "timing":
                    for field in ("engine", "cut"):
                        if field in occ:
                            facts[field] = occ[field]
                    facts["subtitles"] = [{k: v for k, v in entry.items() if k != "locale"}
                                          for entry in occ.get("subtitles", []) if entry["locale"] == locale]
            else:
                facts.update(speaker=speaker, addressee=identity["addressee"], kind=row["kind"],
                             text_state=language.get("text_state", "unknown"))
                for field in ("emotion", "nonverbal"):
                    if field in occ:
                        facts[field] = occ[field]
                if include_text:
                    if local_text is None:
                        local_text = service.show(dialogue, cache, line_id, include_text=True,
                                                  locales=[locale])["local_text"]
                    if local_text:
                        facts["source_text"] = local_text
            yield (line_id, occ["id"]), facts
    if view == "cast":
        yield from (((speaker, ""), facts) for speaker, facts in sorted(cast.items()))


def _coverage(dialogue):
    memberships = Counter()
    scoped = independent = unknown = 0
    for line in dialogue.lines.values():
        for occurrence in line["occurrences"]:
            chapters = occurrence.get("chapters")
            if chapters is None:
                unknown += 1
            elif chapters:
                scoped += 1
                memberships.update(chapters)
            else:
                independent += 1
    return {"dialogue_map": takes.binding(dialogue), "view": "coverage",
            "total": scoped + independent + unknown, "classified": scoped + independent,
            "chapter_scoped": scoped, "chapter_independent": independent, "unknown": unknown,
            "chapters": dict(sorted(memberships.items()))}


def project(dialogue, *, view, locale=None, scene=None, line=None, limit=20, max_tokens=3000,
            cursor=None, include_text=False, cache=None, with_sources=False,
            chapter=None, mission=None, episode=None, chapter_independent=False):
    maps.require(view in VIEWS and 1 <= limit <= 500 and 256 <= max_tokens <= 100_000, "Invalid dialogue query budget")
    locale = canonical_locale(locale) if locale else dialogue.manifest["locales"][0]
    maps.require(scene is None or scene in dialogue.manifest["scenes"], "Unknown scene")
    maps.require(view in {"speaker_audit", "cast"} or locale in dialogue.manifest["locales"], "Unknown locale")
    maps.require(line is None or line in dialogue.lines, "Unknown dialogue line")
    maps.require(not include_text or view == "translate" and cache is not None, "Local text requires the translate view")
    maps.require(type(chapter_independent) is bool and not (chapter is not None and chapter_independent),
                 "Choose a chapter or chapter-independent occurrences")
    filters = {field: value for field, value in {"chapter": chapter, "mission": mission, "episode": episode}.items()
               if value is not None}
    if view == "coverage":
        maps.require(not (filters or chapter_independent or scene or line or cursor or include_text or with_sources),
                     "Chapter coverage requires the whole selected map")
        report = _coverage(dialogue)
        maps.require(len(maps.compact_json(report)) <= max_tokens, "Chapter coverage exceeds the dialogue query budget")
        return report
    if filters:
        errors = []
        rule = maps.schema()["$defs"]["id"]
        for field, value in filters.items():
            validate_shape(value, rule, field, errors)
        maps.require(not errors, "Invalid dialogue scope ID")
    version = takes.binding(dialogue)
    selection = [view, locale, scene, line, include_text, with_sources]
    if filters or chapter_independent:
        selection.append({**filters, "chapter_independent": chapter_independent})
    resume = _resume(cursor, version, selection)
    output = {"dialogue_map": version, "view": view, "locale": locale, "rows": []}
    last = None
    stream = _rows(dialogue, view, locale, scene, line, include_text, cache, with_sources, filters, chapter_independent)
    for key, row in stream:
        if resume is not None and key <= resume:
            continue
        if len(output["rows"]) == limit:
            output["next_cursor"] = _cursor(last, version, selection)
            break
        output["rows"].append(row)
        output["next_cursor"] = _cursor(key, version, selection)
        # One byte per token is a conservative budget for byte-based tokenizers.
        if len(maps.compact_json(output)) > max_tokens:
            output["rows"].pop()
            maps.require(last is not None, "Dialogue query budget cannot fit its first row")
            output["next_cursor"] = _cursor(last, version, selection)
            break
        last = key
    else:
        output.pop("next_cursor", None)
    maps.require(len(maps.compact_json(output)) <= max_tokens, "Dialogue query header exceeds budget")
    return output
