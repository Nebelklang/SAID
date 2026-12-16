"""Validate and index the closed public dialogue map contract."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from collections import defaultdict
from functools import lru_cache
from importlib.resources import files
import json
from pathlib import Path, PurePosixPath
import re
from string import Formatter
import unicodedata

from said.core.content_policy import sensitive_text
from said.core.project import canonical_locale
from said.core.schema import validate_shape

MAP = "said.dialogue.map.v1"
SHARD = "said.dialogue.shard.v1"
PRIVATE = "said.dialogue.text-pack.private.v1"
TEXT_KEYED = {"gettext", "renpy", "unity-raw-text"}
OPAQUE_KEY = re.compile(r"[A-Za-z0-9_.:/@#$%+-]{1,64}")
EVIDENCE_ORDER = ("picture", "dialogue_context", "politeness", "voice_similarity")
@lru_cache(maxsize=32)
def _role_vocab(locale):
    resource = files(__package__).joinpath("locales", locale, "roles.json")
    return read_json(resource.read_bytes()) if resource.is_file() else {}



def read_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "Duplicate JSON key")
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: require(False, "Invalid JSON constant"))
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("Invalid dialogue JSON") from None


def require(condition, message):
    if not condition:
        raise ValueError(message)


@lru_cache(maxsize=3)
def schema(name="map"):
    return read_json(files(__package__).joinpath(name + ".schema.json").read_bytes())


def check_shape(data, name, definitions):
    errors = []
    validate_shape(data, schema(name), name, errors, definitions=definitions)
    # Paths can contain untrusted keys. Do not copy their contents into diagnostics.
    if errors:
        raise ValueError(f"{name}: invalid schema ({len(errors)} violations)")


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(text):
    normalized = " ".join(unicodedata.normalize("NFC", text).split())
    return {"sha256": sha256(normalized.encode("utf-8")), "chars": len(normalized),
            "words": len(normalized.split())}


def stable_role_id(scene, descriptor, ordinal):
    return f"unnamed:{scene}:{descriptor}:{ordinal}"


def line_id(work, anchor):
    """Allocate once from a persistent, language-neutral editorial anchor."""
    return "line-" + sha256(f"{work}\0{anchor}".encode("utf-8"))[:32]


def shard_prefix(line):
    return sha256(line.encode("ascii"))[:2]


def shard_name(prefix):
    return f"shards/{prefix}.json"


def compact_json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("utf-8")


def partition(manifest):
    """Return a manifest and deterministic shard bytes suitable for writing manifest last."""
    dialogue = validate(manifest)
    require("lines" in manifest, "Expected inline lines to partition")
    groups = defaultdict(list)
    for line_id, line in sorted(dialogue.lines.items()):
        groups[shard_prefix(line_id)].append(line)
    identity = {key: manifest[key] for key in ("work", "build", "revision")}
    index = {k: v for k, v in manifest.items() if k != "lines"}
    index["shards"] = []
    data = {}
    for prefix, rows in sorted(groups.items()):
        raw = compact_json({"schema": SHARD, **identity, "prefix": prefix, "lines": rows})
        data[shard_name(prefix)] = raw
        index["shards"].append({"prefix": prefix, "sha256": sha256(raw), "count": len(rows)})
    return index, data


def indexed(rows, field):
    result = {row[field]: row for row in rows}
    require(len(result) == len(rows), f"Duplicate {field}")
    return result


def safe_relative(value):
    parts = PurePosixPath(value).parts
    require(value and parts and "/".join(parts) == value and ".." not in parts
            and not any(part.endswith(".") or re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", part)
                        for part in parts)
            and not any(mark in value for mark in ("\\", ":")), "Unsafe asset locator")
    return value


def pattern_fields(pattern, names):
    fields = set()
    for _, field, spec, conversion in Formatter().parse(pattern):
        if field is not None:
            require(field in names and not spec and not conversion, "Invalid path placeholder")
            fields.add(field)
    rendered = pattern.format(**dict.fromkeys(fields, "placeholder"))
    require("{" not in rendered and "}" not in rendered, "Invalid path placeholder")
    safe_relative(rendered)
    return fields


def asset_path(root, pattern, locale, key=""):
    base = Path(root).resolve()
    relative = safe_relative(pattern.format(locale=locale, key=key))
    destination = (base / relative).resolve()
    require(destination.is_relative_to(base), "Asset escapes installation root")
    return destination


def _check_attribution(attribution, *, archive=False):
    evidence = attribution.get("evidence", [])
    kinds = {row["kind"] for row in evidence}
    require(len({(row["kind"], row["ref"]) for row in evidence}) == len(evidence), "Duplicate attribution evidence")
    require(not (archive or attribution.get("archive")) or "voice_similarity" not in kinds,
            "Archive attribution cannot use voice similarity")
    if attribution.get("confidence", 0) > 0:
        require(bool(evidence), "Attribution confidence requires evidence")


def _ordered_attribution(attribution):
    kinds = {kind: i for i, kind in enumerate(EVIDENCE_ORDER)}
    if "evidence" not in attribution:
        return attribution
    return {**attribution, "evidence": sorted(attribution["evidence"],
                                              key=lambda item: kinds.get(item["kind"], len(kinds)))}


def _span(span, duration=None):
    if span is not None:
        require(span["start_ms"] < span["end_ms"] and (duration is None or span["end_ms"] <= duration),
                "Invalid timing interval")


def _role_resolution(roles, characters, scenes):
    resolved = {key: key for key in characters}
    for key, role in roles.items():
        require(key == stable_role_id(role["scene"], role["descriptor"], role["ordinal"]),
                "Unnamed role ID must match its scene, descriptor and ordinal")
        require(role["scene"] in scenes and key not in characters, "Invalid role scope")
        _check_attribution(role.get("attribution", {}))
        if "merge_into" in role:
            require(bool(role.get("attribution", {}).get("evidence")), "Role merge requires evidence")
        require(all(canonical_locale(locale) == locale for field in ("voice_cast", "labels")
                    for locale in role.get(field, {})), "Non-canonical role locale")
    for start in roles:
        trail = set()
        current = start
        while current not in resolved:
            require(current in roles and current not in trail, "Unknown or cyclic role merge target")
            target = roles[current].get("merge_into")
            if target is None:
                break
            trail.add(current)
            current = target
        target = resolved.get(current, current)
        resolved[current] = target
        resolved.update(dict.fromkeys(trail, target))
    return resolved


@dataclass
class DialogueMap:
    manifest: dict
    lines: dict
    tables: dict
    audio_patterns: dict
    roles: dict
    resolved: dict
    cut: str | None = None
    availability: dict | None = None

    def text_states(self, line):
        if self.availability is not None:
            return self.availability[line["id"]]
        return {locale: entry["text_state"] for locale, entry in line["languages"].items()}

    def who(self, line, locale="en"):
        result = []
        language = canonical_locale(locale)
        for occurrence in self.lines[line]["occurrences"]:
            speaker = occurrence.get("speaker")
            role_id = self.resolved.get(speaker)
            row = {"occurrence": occurrence["id"], "scene": occurrence["scene"], "speaker": role_id,
                   "addressee": list(dict.fromkeys(self.resolved[role] for role in occurrence.get("addressee", [])))}
            if speaker:
                row["source_speaker"] = speaker
            if "engine" in occurrence:
                row["engine"] = occurrence["engine"]
            role = self.roles.get(role_id)
            source_role = self.roles.get(speaker)
            if role:
                labels = role.get("labels", {})
                base = language.split("-")[0]
                descriptor = labels.get(language, labels.get(base, role["descriptor"]))
                row["label"] = f"{_role_vocab(base).get('labels', {}).get(descriptor, descriptor.capitalize())} {role['ordinal']}"
            if role or source_role:
                cast = (role or {}).get("voice_cast", {})
                source_cast = (source_role or {}).get("voice_cast", {})
                if language in cast or language in source_cast:
                    row["voice_cast"] = cast.get(language, source_cast.get(language))
            if "attribution" in occurrence:
                row["attribution"] = _ordered_attribution(occurrence["attribution"])
            if source_role and "attribution" in source_role:
                row["role_attribution"] = _ordered_attribution(source_role["attribution"])
            result.append(row)
        return result


def _validate_localized(line, tables, patterns, locales):
    localized = line["languages"]
    require(localized.keys() <= locales, "Line locale is not in the language matrix")
    for entry in localized.values():
        texts = entry.get("texts", [])
        require(bool(texts) == (entry["text_state"] == "available"), "Text state and references disagree")
        indexed(texts, "id")
        require("asr" not in entry or entry["text_state"] == "absent",
                "An ASR fingerprint requires a line without reference text")
        for ref in texts:
            require(ref["table"] in tables, "Unknown text table")
            table = tables[ref["table"]]
            kind = table["format"]
            mode = table.get("key_mode")
            require(("kh" in ref) == (mode == "hashed_key") and ("key" in ref) != ("kh" in ref),
                    "Text-keyed tables require only kh")
            if mode == "hashed_key":
                require("namespace" not in ref, "Hashed keys cannot expose a namespace")
            else:
                key = ref["key"]
                require(OPAQUE_KEY.fullmatch(key) and
                        (not ref.get("namespace") or OPAQUE_KEY.fullmatch(ref["namespace"])),
                        "Non-opaque text key; use hashed_key")
                if kind in {"srt", "ass", "webvtt"}:
                    require(re.fullmatch(r"[1-9][0-9]*", key) and "namespace" not in ref,
                            "Subtitle key must be a one-based cue ordinal")
                if mode == "sha256":
                    require(not ref.get("namespace") and re.fullmatch(r"[a-f0-9]{64}", key),
                            "Opaque LOCRES keys require a digest and no namespace")
            require(ref["words"] <= ref["chars"], "Invalid text counts")
            if "source_window" in ref:
                require(kind in {"srt", "ass", "webvtt"}, "Invalid source cue window format")
                window = ref["source_window"]
                _span(window)
                require(ref.get("duration_ms") == window["end_ms"] - window["start_ms"],
                        "Source cue window and duration disagree")
        audio = entry.get("audio", [])
        indexed(audio, "id")
        for ref in audio:
            require(ref["pattern"] in patterns, "Unknown audio path pattern")
            if "{key}" in patterns[ref["pattern"]]["pattern"]:
                safe_relative(ref["key"])
            require("timing_state" not in ref or not ({"clip", "speech", "speech_samples"} & ref.keys()),
                    "Audio with unverified boundaries cannot bind an ASR window")
            samples = ref.get("speech_samples")
            if samples:
                require(not ({"clip", "speech"} & ref.keys()), "A native speech range already uses the file clock")
                require(samples["start_sample"] < samples["end_sample"], "Invalid native speech range")
            _span(ref.get("clip"), ref["duration_ms"])
            clip = ref.get("clip")
            _span(ref.get("speech"), (clip["end_ms"] - clip["start_ms"]) if clip else ref["duration_ms"])


def _validate_occurrence(row, line, scenes, resolved, roles):
    require(row["scene"] in scenes, "Unknown scene")
    chapters = row.get("chapters", ())
    require(len(chapters) == len(set(chapters)), "Duplicate chapter membership")
    speaker = row.get("speaker")
    for ref in ([speaker] if speaker else []) + row.get("addressee", []):
        require(ref in resolved, "Unknown speaker or addressee")
        role = roles.get(ref)
        require(not role or role["scene"] == row["scene"], "Use a scene-local role and merge across scenes")
    source_role = roles.get(speaker, {})
    canonical_role = roles.get(resolved.get(speaker), {})
    is_archive = (source_role.get("attribution", {}).get("archive")
                  or canonical_role.get("attribution", {}).get("archive"))
    _check_attribution(row.get("attribution", {}), archive=is_archive)
    _span(row.get("engine"))
    _span(row.get("cut"))
    localized = line["languages"]
    for locale, take in row.get("take", {}).items():
        require(any(ref["id"] == take for ref in localized.get(locale, {}).get("audio", [])),
                "Occurrence take is absent from the line")
    for subtitle in row.get("subtitles", []):
        _span(subtitle)
        require(any(ref["id"] == subtitle["text_ref"] for ref in localized.get(subtitle["locale"], {}).get("texts", [])),
                "Subtitle window has no corresponding text reference")


def validate(manifest, read_shard=None, *, scene=None, locales=None, line=None, cut=None):
    if isinstance(manifest, dict) and ("packs" in manifest or "cuts" in manifest or cut is not None):
        from .transport import materialize
        return materialize(manifest, read_shard, scene=scene, locales=locales, line=line, cut=cut)
    definitions = schema()["$defs"]
    check_shape(manifest, "map", definitions)
    locales = set(manifest["locales"])
    scenes = set(manifest["scenes"])
    characters = set(manifest["characters"])
    require(all(len(values) == len(manifest[key]) for key, values in
                (("locales", locales), ("scenes", scenes), ("characters", characters))), "Duplicate declaration")
    require(all(canonical_locale(locale) == locale for locale in locales), "Non-canonical locale")
    reserved_role_prefixes = ("unnamed:", *_role_vocab("de").get("transient_prefixes", ()))
    require(not any(key.startswith(reserved_role_prefixes) for key in characters), "Transient character ID")
    roles = indexed(manifest["roles"], "id")
    resolved = _role_resolution(roles, characters, scenes)
    tables = indexed(manifest["tables"], "id")
    patterns = indexed(manifest["audio_patterns"], "id")
    for table in tables.values():
        private = table["format"] == "private"
        require(private == ("pattern" not in table) and (not private or table["authority"] != "official"),
                "Invalid table source")
        mode = table.get("key_mode")
        require(mode not in {"literal", "sha256"} or table["format"] == "locres", "Invalid legacy key mode")
        require(table["format"] not in TEXT_KEYED or mode == "hashed_key", "Text-keyed reader requires hashed_key")
        require(mode != "hashed_key" or table["format"] not in {"private", "srt", "ass", "webvtt"},
                "Only native tables can use hashed keys")
        require("stream" not in table or table["format"] in {"srt", "ass", "webvtt"},
                "Only timed text may bind an embedded stream")
        if not private:
            pattern_fields(table["pattern"], {"locale"})
    for pattern in patterns.values():
        pattern_fields(pattern["pattern"], {"locale", "key"})
    lines = list(manifest.get("lines", []))
    if "shards" in manifest:
        require(read_shard is not None, "A shard reader is required")
        shards = indexed(manifest["shards"], "prefix")
        for prefix, ref in sorted(shards.items()):
            raw = read_shard(shard_name(prefix))
            require(sha256(raw) == ref["sha256"], "Dialogue shard digest mismatch")
            shard = read_json(raw)
            check_shape(shard, "shard", definitions)
            require(all(shard[key] == manifest[key] for key in ("work", "build", "revision"))
                    and prefix == shard["prefix"], "Dialogue shard version mismatch")
            require(len(shard["lines"]) == ref["count"]
                    and all(shard_prefix(line["id"]) == prefix for line in shard["lines"]), "Invalid shard membership")
            lines.extend(shard["lines"])
    require(not any(sensitive_text(value) for value in (manifest["work"], manifest["build"])), "Sensitive data")
    by_id = indexed(lines, "id")
    occurrences = set()
    for line in by_id.values():
        _validate_localized(line, tables, patterns, locales)
        for row in line["occurrences"]:
            require(row["id"] not in occurrences, "Duplicate occurrence ID")
            occurrences.add(row["id"])
            _validate_occurrence(row, line, scenes, resolved, roles)
    return DialogueMap(manifest, by_id, tables, patterns, roles, resolved, manifest.get("reference_cut_id"))


def load(path, **selection):
    path = Path(path).resolve()
    return validate(read_json(path.read_bytes()),
                    lambda relative: asset_path(path.parent, relative, "").read_bytes(), **selection)
