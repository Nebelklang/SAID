"""Compact, independently installable dialogue parts."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import re

from . import catalogue as maps

MAX_PART_BYTES = 1_000_000
MAX_ROWS = 2_000
KIND = "dialogue-shard"
PART_SCHEMA = "said.dialogue.part.v1"

_OCC = {
    "id": "oid", "scene": "u", "mission": "m", "episode": "ep", "trigger": "tr",
    "chapters": "ch", "branch": "br", "speaker": "spk", "addressee": "to", "attribution": "att",
    "engine": "eng", "emotion": "emo", "nonverbal": "nv", "cut": "ct",
}
_AUDIO = {
    "id": "i", "pattern": "p", "key": "k", "sha256": "h", "duration_ms": "d",
    "speech": "sp", "speech_samples": "sps", "clip": "cl", "alternate": "alt", "timing_state": "ts",
}
_TEXT = {
    "id": "i", "table": "t", "key": "k", "kh": "kh", "namespace": "ns",
    "sha256": "h", "chars": "ch", "words": "wd", "duration_ms": "d", "source_window": "win",
}
_STATES = {"available": "a", "absent": "n", "unknown": "u", "withheld": "w"}
_DECODE_STATES = {value: key for key, value in _STATES.items()}


def map_id(manifest):
    return f"dialogue:{manifest['work']}:{manifest['build']}"


def pack_id(manifest, part):
    return f"{KIND}:{manifest['work']}:{manifest['build']}:{part['id']}"


def part_path(part):
    ext = ".jsonl.zst" if part["encoding"] == "zstd" else ".jsonl"
    if part["kind"] == "cut":
        return f"editions/{part['cut']}.delta{ext}"
    return f"packs/{part['id']}{ext}"


def check_index(manifest):
    maps.check_shape(manifest, "map", maps.schema()["$defs"])
    raw = [*manifest.get("packs", []), *manifest.get("cuts", [])]
    parts = maps.indexed(raw, "id")
    maps.require(all(len(pack_id(manifest, row)) <= 160 for row in raw), "Dialogue pack ID is too long")
    maps.require(len({part_path(row) for row in raw}) == len(parts), "Duplicate dialogue part path")
    cores = {p["id"]: p for p in raw if p["kind"] == "core"}
    attached = set()
    for part in manifest.get("packs", []):
        common = set(part) - {"id", "kind", "encoding", "sha256", "count"}
        if part["kind"] == "core":
            maps.require(common == {"units", "first", "last"} and part["first"] <= part["last"]
                         and set(part["units"]) <= set(manifest["scenes"])
                         and len(set(part["units"])) == len(part["units"]), "Invalid core part binding")
        elif part["kind"] == "locale":
            parent = (part["core"], part["locale"]) if common == {"core", "locale"} else None
            maps.require(parent and parent[0] in cores and parent[1] in manifest["locales"]
                         and parent not in attached, "Invalid locale part binding")
            attached.add(parent)
        else:
            raise ValueError("Invalid dialogue part kind")
    cut_ids = set()
    for part in manifest.get("cuts", []):
        maps.require(part["kind"] == "cut"
                     and set(part) == {"id", "kind", "encoding", "sha256", "count", "cut"}
                     and manifest.get("reference_cut_id") and part["cut"] != manifest["reference_cut_id"]
                     and part["cut"] not in cut_ids, "Invalid reference-cut overlay binding")
        cut_ids.add(part["cut"])
    return parts


def _rename(row, names, *, decode=False):
    mapping = {short: name for name, short in names.items()} if decode else names
    maps.require(isinstance(row, dict) and row.keys() <= mapping.keys(), "Unknown compact dialogue field")
    return {mapping[field]: value for field, value in row.items()}


def _line_parts(line):
    core = {"id": line["id"], "cls": line["kind"], "occ": [],
            "av": {locale: _STATES[entry["text_state"]] for locale, entry in line["languages"].items()}}
    localized = {locale: {"id": line["id"], "st": _STATES[entry["text_state"]]}
                 for locale, entry in line["languages"].items()}
    for locale, row in localized.items():
        entry = line["languages"][locale]
        for long, short, keys in (("audio", "aud", _AUDIO), ("texts", "txt", _TEXT)):
            if entry.get(long):
                row[short] = [_rename(ref, keys) for ref in entry[long]]
        if "asr" in entry:
            row["asr"] = entry["asr"]
    for occ in line["occurrences"]:
        core["occ"].append(_rename({k: v for k, v in occ.items() if k not in {"take", "subtitles"}}, _OCC))
        for locale, row in localized.items():
            overlay = {"oid": occ["id"]}
            if locale in occ.get("take", {}):
                overlay["a"] = occ["take"][locale]
            windows = [window for window in occ.get("subtitles", []) if window["locale"] == locale]
            if windows:
                overlay["sub"] = [{k: v for k, v in window.items() if k != "locale"} for window in windows]
            if len(overlay) > 1:
                row.setdefault("occ", []).append(overlay)
    return core, localized


def _core(row):
    maps.require(set(row) == {"id", "cls", "occ", "av"} and isinstance(row["occ"], list)
                 and isinstance(row["av"], dict) and all(state in _DECODE_STATES for state in row["av"].values()),
                 "Invalid compact core line")
    return ({"id": row["id"], "kind": row["cls"],
             "occurrences": [_rename(occ, _OCC, decode=True) for occ in row["occ"]], "languages": {}},
            {locale: _DECODE_STATES[state] for locale, state in row["av"].items()})


def _locale(row, locale):
    maps.require(set(row) <= {"id", "st", "aud", "txt", "occ", "asr"} and {"id", "st"} <= row.keys(),
                 "Invalid compact locale line")
    maps.require(row["st"] in _DECODE_STATES, "Invalid compact text state")
    entry = {"text_state": _DECODE_STATES[row["st"]]}
    for long, short, keys in (("audio", "aud", _AUDIO), ("texts", "txt", _TEXT)):
        if short in row:
            maps.require(isinstance(row[short], list), "Invalid compact locale references")
            entry[long] = [_rename(ref, keys, decode=True) for ref in row[short]]
    if "asr" in row:
        entry["asr"] = row["asr"]
    updates = {}
    maps.require(isinstance(row.get("occ", []), list), "Invalid compact locale occurrence list")
    for occurrence in row.get("occ", []):
        maps.require(isinstance(occurrence, dict) and set(occurrence) <= {"oid", "a", "sub"}
                     and "oid" in occurrence and occurrence["oid"] not in updates,
                     "Invalid compact locale occurrence")
        subtitles = occurrence.get("sub", [])
        maps.require(isinstance(subtitles, list) and all(isinstance(item, dict) and "locale" not in item
                                                        for item in subtitles), "Invalid compact subtitle row")
        updates[occurrence["oid"]] = (occurrence.get("a"), [{"locale": locale, **item} for item in subtitles])
    return entry, updates


def _header(manifest, part):
    return {"$header": {"schema": PART_SCHEMA, "map": map_id(manifest),
                        "rev": manifest["revision"], "part": part["id"], "n": part["count"]}}


def _zstd(payload, *, compress=False):
    # Frames have a size bound and a bounded decompression window.
    try:
        from compression import zstd
    except ImportError:
        try:
            import zstandard as codec
        except ImportError:
            raise ValueError("Install the SAID zstd extra or use Python 3.14+ to read compressed packs") from None
        try:
            if compress:
                return codec.ZstdCompressor().compress(payload)
            params = codec.get_frame_parameters(payload)
            maps.require(0 <= params.content_size <= MAX_PART_BYTES and params.window_size <= 2 * MAX_PART_BYTES,
                         "Dialogue part exceeds the uncompressed size limit")
            return codec.ZstdDecompressor().decompress(payload, allow_extra_data=False)
        except codec.ZstdError:
            raise ValueError("Invalid compressed dialogue part") from None
    try:
        if compress:
            return zstd.compress(payload)
        info = zstd.get_frame_info(payload)
        maps.require(info.decompressed_size is not None and 0 <= info.decompressed_size <= MAX_PART_BYTES, "Dialogue part exceeds the uncompressed size limit")
        decoder = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: 21})
        data = decoder.decompress(payload, MAX_PART_BYTES + 1)
        maps.require(decoder.eof and not decoder.unused_data, "Invalid compressed dialogue part")
        return data
    except zstd.ZstdError:
        raise ValueError("Invalid compressed dialogue part") from None


def _write_part(manifest, part, rows):
    part = {**part, "count": len(rows)}
    raw = b"".join(maps.compact_json(row) for row in [_header(manifest, part), *rows])
    maps.require(len(rows) <= MAX_ROWS and len(raw) <= MAX_PART_BYTES, "Dialogue part exceeds the size limit")
    payload = _zstd(raw, compress=True) if part["encoding"] == "zstd" else raw
    part["sha256"] = maps.sha256(payload)
    return part, payload


def read_part(manifest, part, raw):
    maps.require(maps.sha256(raw) == part["sha256"], "Dialogue part digest mismatch")
    if part["encoding"] == "zstd":
        raw = _zstd(raw)
    maps.require(len(raw) <= MAX_PART_BYTES and raw.endswith(b"\n"), "Invalid dialogue part size or framing")
    lines = raw.split(b"\n")[:-1]
    maps.require(len(lines) == part["count"] + 1, "Dialogue part row count mismatch")
    values = [maps.read_json(line) for line in lines]
    maps.require(values[0] == _header(manifest, part), "Dialogue part identity mismatch")
    keys = [row.get("id") for row in values[1:] if isinstance(row, dict)]
    maps.require(len(keys) == part["count"] and all(isinstance(key, str) for key in keys)
                 and keys == sorted(set(keys)), "Unsorted or duplicate compact dialogue row")
    maps.require(all(maps.compact_json(row) == raw_line + b"\n" for row, raw_line in zip(values, lines)),
                 "Dialogue parts must use canonical compact JSONL")
    if part["kind"] == "core":
        maps.require(keys[0] == part["first"] and keys[-1] == part["last"], "Dialogue core bounds differ")
    return values[1:]


def check_part(manifest, part, raw):
    """Check individual installed parts even when sibling parts are absent."""
    rules = maps.schema()["$defs"]
    from said.core.schema import validate_shape
    rows = read_part(manifest, part, raw)
    tables = maps.indexed(manifest["tables"], "id")
    patterns = maps.indexed(manifest["audio_patterns"], "id")
    locales = set(manifest["locales"])
    errors = []
    for row in rows:
        if part["kind"] == "core":
            value, availability = _core(row)
            maps.require(availability.keys() <= locales, "Unknown core availability locale")
            validate_shape(value, rules["line"], "core", errors, definitions=rules)
            maps.require(all(occ.get("scene") in part["units"] for occ in value["occurrences"]),
                         "Core occurrence is outside its declared units")
        elif part["kind"] == "locale":
            value, updates = _locale(row, part["locale"])
            validate_shape(row["id"], rules["id"], "id", errors, definitions=rules)
            validate_shape(value, rules["language"], "locale", errors, definitions=rules)
            if not errors:
                maps._validate_localized(
                    {"languages": {part["locale"]: value}}, tables, patterns, locales)
            for identity, (take, subtitles) in updates.items():
                validate_shape(identity, rules["id"], "id", errors, definitions=rules)
                for subtitle in subtitles:
                    validate_shape(subtitle, rules["subtitle"], "subtitle", errors, definitions=rules)
                if take is not None:
                    validate_shape(take, rules["id"], "take", errors, definitions=rules)
        else:
            _check_delta(row, errors, rules, validate_shape)
    maps.require(not errors, "Invalid compact dialogue part schema")
    return rows


def _check_delta(row, errors, rules, check):
    maps.require(set(row) <= {"id", "drop", "move", "new", "add", "lang"} and "id" in row,
                 "Invalid cut delta")
    check(row["id"], rules["id"], "id", errors, definitions=rules)
    if "new" in row:
        maps.require(set(row) == {"id", "new"}, "A new cut line cannot also edit the base line")
        check(row["new"], rules["line"], "new", errors, definitions=rules)
    check(row.get("drop", []), {"type": "array", "items": rules["id"]}, "drop", errors, definitions=rules)
    check(row.get("add", []), {"type": "array", "items": rules["occurrence"]}, "add", errors, definitions=rules)
    check(row.get("lang", {}), rules["line"]["properties"]["languages"], "lang", errors, definitions=rules)
    check(row.get("move", {}), {"type": "object", "propertyNames": rules["id"],
                              "additionalProperties": rules["span"]}, "move", errors, definitions=rules)


def partition_packs(manifest, *, encoding="zstd"):
    """Build bounded core/locale packs while retaining the original line and occurrence IDs."""
    maps.require("lines" in manifest and "cuts" not in manifest and encoding in {"zstd", "jsonl"},
                 "Pack an inline reference map before attaching cut overlays")
    dialogue = maps.validate(manifest)
    index = {k: v for k, v in manifest.items() if k != "lines"}
    index["packs"] = []
    out = {}
    groups = defaultdict(list)
    for line in sorted(dialogue.lines.values(), key=lambda row: row["id"]):
        groups[line["occurrences"][0]["scene"]].append((line, _line_parts(line)))

    def emit(descriptor, rows):
        part, raw = _write_part(index, {**descriptor, "encoding": encoding}, rows)
        index["packs"].append(part)
        out[part_path(part)] = raw

    def chunked(group):
        chunk, sizes = [], defaultdict(int)
        for line, (core, languages) in group:
            current = {locale: len(maps.compact_json(row)) for locale, row in languages.items()}
            current[None] = len(maps.compact_json(core))
            soft_limit = MAX_PART_BYTES - 1024  # Reserve space for the hashed revision header.
            maps.require(max(current.values()) <= soft_limit, "A dialogue record exceeds the part size limit")
            if len(chunk) == MAX_ROWS or any(sizes[key] + size > soft_limit for key, size in current.items()):
                yield chunk
                chunk, sizes = [], defaultdict(int)
            chunk.append((line, core, languages))
            for key, size in current.items():
                sizes[key] += size
        if chunk:
            yield chunk

    for scene, group in sorted(groups.items()):
        label = re.sub(r"[^a-z0-9]+", "-", scene.lower()).strip("-")[:24]
        scope = maps.sha256(scene.encode("ascii"))[:16]
        for seq, chunk in enumerate(chunked(group), 1):
            prefix = f"{label}-{scope}-{seq:04d}"
            core_id = prefix + "-core"
            units = sorted({row["scene"] for line, _, _ in chunk for row in line["occurrences"]})
            emit({"id": core_id, "kind": "core", "units": units, "first": chunk[0][0]["id"],
                  "last": chunk[-1][0]["id"]}, [row for _, row, _ in chunk])
            for locale in manifest["locales"]:
                rows = [languages[locale] for _, _, languages in chunk if locale in languages]
                if rows:
                    emit({"id": f"{prefix}-{locale.lower()}", "kind": "locale", "core": core_id, "locale": locale}, rows)
    check_index(index)
    return index, out


def encode_cut(manifest, cut, rows, *, encoding="jsonl"):
    """Build the descriptor and bytes for one explicit alternate-cut delta."""
    maps.require(manifest.get("reference_cut_id"), "A cut overlay requires a reference cut")
    return _write_part(manifest, {"id": "cut-" + cut, "kind": "cut", "cut": cut, "encoding": encoding},
                       sorted(rows, key=lambda row: row["id"]))


def _apply_cut(lines, deltas):
    by_id = maps.indexed(lines, "id")
    for delta in deltas:
        key = delta["id"]
        if "new" in delta:
            maps.require(key not in by_id and delta["new"]["id"] == key, "Cut insertion reuses a line ID")
            by_id[key] = delta["new"]
            continue
        maps.require(key in by_id, "Cut delta references an unknown line")
        line = by_id[key]
        occ = maps.indexed(line["occurrences"], "id")
        drop = delta.get("drop", [])
        move = delta.get("move", {})
        maps.require((set(drop) | move.keys()) <= occ.keys() and not set(drop).intersection(move)
                     and len(drop) == len(set(drop)), "Invalid cut occurrence edit")
        for identity in drop:
            del occ[identity]
        for identity, span in move.items():
            occ[identity]["cut"] = span
        for added in delta.get("add", []):
            maps.require(added["id"] not in occ and added["id"] not in drop, "Cut cannot reuse an occurrence ID")
            occ[added["id"]] = added
        if not occ:
            del by_id[key]
        else:
            line["occurrences"] = list(occ.values())
            line["languages"].update(delta.get("lang", {}))
    return list(by_id.values())


def materialize(manifest, load, *, scene=None, locales=None, line=None, cut=None):
    from .catalogue import validate
    parts = check_index(manifest)
    selected_cut = None
    if cut is not None and cut != manifest.get("reference_cut_id"):
        selected_cut = next((p for p in manifest.get("cuts", []) if p["cut"] == cut), None)
        maps.require(selected_cut is not None, "Unknown dialogue cut")
        # A delta can insert into or remove from any unit.
        scene_filter, line_filter, locale_filter = None, None, None
    else:
        scene_filter, line_filter, locale_filter = scene, line, locales
    maps.require(load is not None or not parts, "A dialogue part reader is required")

    def get(part):
        try:
            raw = load(part_path(part))
        except FileNotFoundError:
            raise ValueError(f"Install dialogue pack {pack_id(manifest, part)}") from None
        return check_part(manifest, part, raw)

    availability = None
    if "packs" in manifest:
        requested = {p["id"] for p in parts.values() if p["kind"] == "core"
                     and (scene_filter is None or scene_filter in p["units"])
                     and (line_filter is None or p["first"] <= line_filter <= p["last"])}
        availability = {}
        groups = {}
        for identity in sorted(requested):
            group = {}
            for row in get(parts[identity]):
                base, states = _core(row)
                maps.require(base["id"] not in availability, "Duplicate line across core parts")
                availability[base["id"]] = states
                group[base["id"]] = base
            groups[identity] = group
        for part in parts.values():
            if (part["kind"] != "locale" or part["core"] not in groups
                    or locale_filter is not None and part["locale"] not in locale_filter):
                continue
            group = groups[part["core"]]
            locale = part["locale"]
            for row in get(part):
                maps.require(row["id"] in group, "Locale shard line is absent from its core")
                entry, updates = _locale(row, locale)
                base = group[row["id"]]
                maps.require(availability[base["id"]].get(locale) == entry["text_state"],
                             "Locale part status differs from the core")
                base["languages"][locale] = entry
                occurrences = maps.indexed(base["occurrences"], "id")
                maps.require(updates.keys() <= occurrences.keys(), "Locale shard occurrence is absent from its core")
                for identity, (take, subtitles) in updates.items():
                    target = occurrences[identity]
                    if take is not None:
                        target.setdefault("take", {})[locale] = take
                    if subtitles:
                        target.setdefault("subtitles", []).extend(subtitles)
        lines = [row for group in groups.values() for row in group.values()]
        required = set(manifest["locales"]) if locale_filter is None else set(locale_filter)
        for row in lines:
            maps.require(availability[row["id"]].keys() & required == row["languages"].keys(),
                         "Locale parts do not cover the declared core availability")
    else:
        base = {k: v for k, v in manifest.items() if k != "cuts"}
        lines = deepcopy(list(validate(base, load).lines.values()))
    if selected_cut:
        lines = _apply_cut(lines, get(selected_cut))
        availability = None
    flat = {k: v for k, v in manifest.items() if k not in {"packs", "shards", "cuts", "lines"}}
    flat["lines"] = lines
    model = validate(flat)
    model.manifest = manifest
    model.cut = cut or manifest.get("reference_cut_id")
    model.availability = availability
    return model
