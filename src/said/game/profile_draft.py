"""Draft a structural profile from measurements only; a draft never claims that SAID can process or write anything."""
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path, PurePosixPath

from said.game import adapters, evidence, lines, profiles, survey

SCHEMA = "said.game.profile-draft.survey.v1"
HASH_LIMIT = 8 * 1024 * 1024
HASH_FILES = 12
PATH_CAP = 64
UNASSESSED = "unassessed"
SOURCE = "SAID measurement only; no capability asserted"
FORMATS = {"string_table": "string_table", "ink": "ink_story"}


def _safe(path):
    return (isinstance(path, str) and bool(path) and ":" not in path and not path.startswith(("/", "\\"))
            and ".." not in PurePosixPath(path.replace("\\", "/")).parts)


def _file_size(base, rel):
    target = base / rel
    try:
        if os.path.islink(target) or not os.path.isfile(target):
            return None
        return os.stat(target).st_size
    except OSError:
        return None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or UNASSESSED


def _structure(base, census):
    paths = list(census["engine"]["evidence"]) + sorted(row["path"] for row in census["containers"])
    if not paths:
        paths = [row["path"] for row in census["largest"]]
    chosen = []
    for rel in paths:
        if _safe(rel) and rel not in chosen:
            chosen.append(rel)
    chosen = chosen[:PATH_CAP]
    sizes = {rel: _file_size(base, rel) for rel in chosen}
    return chosen, sizes


def _audio_measure(found, claims):
    audio = [row for row in found["assets"] if row["kind"] == "audio"]
    ids = {row["id"] for row in audio}
    groups, varied = {}, set()
    for claim in claims["claims"]:
        if claim["kind"] == "variant" and claim["asset"] in ids:
            varied.add(claim["asset"])
            groups.setdefault(claim["value"]["group"], Counter())[claim["value"]["branch"]] += 1
    parallel = [{"group": group, "branches": [{"branch": name, "assets": count} for name, count in sorted(counter.items())]}
                for group, counter in sorted(groups.items())]
    return audio, {"assets": len(audio), "parallel_groups": parallel, "without_variant": len(ids - varied)}


def _containers_by_adapter(found):
    rows = {}
    for row in found["assets"]:
        entry = rows.setdefault(row["adapter"], {"containers": set(), "text": 0, "audio": 0})
        entry["containers"].add(row["container"])
        entry[row["kind"]] += 1
    versions = {row["id"]: row["version"] for row in found["adapters"]}
    return [{"adapter": name, "version": versions.get(name), "containers": len(entry["containers"]),
             "text": entry["text"], "audio": entry["audio"]} for name, entry in sorted(rows.items())]


def _section(containers):
    return {"containers": containers, "supported": False, "evidence": {"confidence": "unverified", "source": SOURCE}}


def draft(root, *, title=None, max_cost=2, max_files=adapters.DEFAULT_MAX_FILES, auto_install=None):
    base = Path(root).resolve()
    census = survey.survey(base)
    found = adapters.assets(base, max_files=max_files, auto_install=auto_install)
    index = lines.index(base, max_cost=max_cost, max_files=max_files, auto_install=auto_install)
    claims = evidence.collect(base, max_cost=max_cost, max_files=max_files, auto_install=auto_install)
    name = (title if title is not None else census["root_name"]).strip()
    if not name:
        raise ValueError("A title is required because the folder has no name")
    paths, sizes = _structure(base, census)
    if not paths:
        raise ValueError("The folder has no files to describe")
    manifest = hashlib.sha256("\n".join(rel + "\t" + ("-" if sizes[rel] is None else str(sizes[rel])) for rel in paths)
                              .encode("utf-8")).hexdigest()
    hashes = [{"kind": "structure_manifest_sha256", "value": manifest,
               "note": "Path and size manifest of " + str(len(paths)) + " measured structure entries"}]
    for rel in paths:
        if len(hashes) > HASH_FILES:
            break
        if sizes[rel] is not None and sizes[rel] <= HASH_LIMIT:
            hashes.append({"kind": "file_sha256", "value": _sha256(base / rel),
                           "note": "Content hash of " + rel + " (" + str(sizes[rel]) + " bytes)"})
    version = census["engine"]["version"]
    by_id = {row["id"]: row for row in found["assets"]}
    audio, audio_measure = _audio_measure(found, claims)
    text_sources, text_groups = [], {}
    for source in index["sources"]:
        record = by_id.get(source["asset"], {})
        container = record.get("container")
        text_sources.append({"kind": source["kind"], "name": source["name"], "lines": source["lines"],
                             "reader": record.get("adapter"), "container": container if _safe(container) else None})
        group = text_groups.setdefault((FORMATS.get(source["kind"], source["kind"]), record.get("adapter")),
                                       {"paths": set(), "sources": 0, "lines": 0})
        group["sources"] += 1
        group["lines"] += source["lines"]
        if _safe(container):
            group["paths"].add(container)
    text_containers = [{"format": fmt, "paths": sorted(group["paths"])[:PATH_CAP],
                        "note": "Read by adapter " + str(reader) + "; " + str(group["sources"]) + " sources, "
                                + str(group["lines"]) + " lines; measured only"}
                       for (fmt, reader), group in sorted(text_groups.items(), key=lambda item: (item[0][0], str(item[0][1])))
                       if group["paths"]]
    audio_containers = []
    for adapter_id in sorted({row["adapter"] for row in audio}):
        members = sorted({row["container"] for row in audio if row["adapter"] == adapter_id and _safe(row["container"])})
        if members:
            count = sum(1 for row in audio if row["adapter"] == adapter_id)
            audio_containers.append({"format": "adapter_" + adapter_id, "paths": members[:PATH_CAP],
                                     "note": str(count) + " audio assets measured; no processing claimed"})
    kinds = Counter()
    kind_bytes = Counter()
    for row in census["containers"]:
        kinds[row["kind"]] += 1
        kind_bytes[row["kind"]] += row["bytes"]
    completeness = {"survey": bool(census["complete"]), "assets": bool(found["complete"]),
                    "lines": bool(index["complete"]), "evidence": bool(claims["complete"])}
    complete = all(completeness.values())
    skipped = [{"id": row["id"], "reason": row["reason"], "containers": row["containers"]} for row in found["skipped_adapters"]]
    totals = index["totals"]
    measured = {
        "schema": SCHEMA, "complete": complete, "completeness": completeness, "stopped_by": census["stopped_by"],
        "totals": census["totals"],
        "engine": {key: census["engine"][key] for key in ("family", "version", "status")}
                  | {"evidence": [rel for rel in census["engine"]["evidence"] if _safe(rel)]},
        "structure": {"files": [{"path": rel, "bytes": sizes[rel]} for rel in paths if sizes[rel] is not None],
                      "entries": len(paths), "hashed_files": len(hashes) - 1},
        "containers": {"total": census["containers_total"],
                       "by_kind": [{"kind": kind, "files": kinds[kind], "bytes": kind_bytes[kind]} for kind in sorted(kinds)],
                       "by_adapter": _containers_by_adapter(found), "skipped_adapters": skipped},
        "assets": {"text": sum(1 for row in found["assets"] if row["kind"] == "text"), "audio": audio_measure["assets"]},
        "text_sources": text_sources, "audio": audio_measure,
        "lines": {"total": totals["lines"], "voiced": totals["voiced"], "unvoiced": totals["unvoiced"],
                  "ambiguous": totals["ambiguous"], "scenes": len(index["scenes"]), "speakers": len(index["speakers"])},
    }
    clips = [clip for row in index["lines"] for clip in row["audio"]]
    categories = Counter(row["category"] for row in index["lines"])
    measured["scan"] = {
        "languages": [{"slot": row["slot"], "language": row["language"], "lines": row["lines"]} for row in index["languages"]],
        "audio_languages": sorted({clip["language"] for clip in clips if clip.get("language")}),
        "categories": {"dialogue": categories["dialogue"], "interface": categories["interface"],
                       "unknown": sum(categories.values()) - categories["dialogue"] - categories["interface"]},
        "speakers": len(index["speakers"]), "scenes": len(index["scenes"])}
    pitfalls = []
    if not complete:
        reasons = sorted(key for key, value in completeness.items() if not value) + sorted("adapter " + row["id"] for row in skipped)
        pitfalls.append({"id": "partial-measurement", "severity": "medium",
                         "summary": "Measurements are incomplete (" + ", ".join(reasons) + "); counts are lower bounds.",
                         "mitigation": "Rerun the draft with higher limits or with the missing adapter libraries available.",
                         "evidence": "Completeness flags in origin.survey"})
    none = {"status": "unverified", "evidence": None}
    document = {
        "schema": "said.game.profile.v1", "profile_id": "draft-" + _slug(name), "profile_version": "draft-1",
        "profile_kind": "draft", "public_release_allowed": False, "release_status": "draft",
        "origin": {"kind": "generated_draft", "survey": measured},
        "title": {"game_id": _slug(name), "display_name": name, "edition": UNASSESSED,
                  "platform": UNASSESSED, "distribution": UNASSESSED},
        "build_identity": {"fingerprint_schema": "said.game.build-identity.v1", "required_relative_paths": paths,
                           "version_markers": [{"source": "survey" if version else "survey_unassessed",
                                                "value": version or UNASSESSED}],
                           "structure_hashes": hashes, "negative_guards": []},
        "engine": {"family": census["engine"]["family"], "runtime": UNASSESSED, "sdk_adapters": {"text": UNASSESSED}},
        "assets": {"text": _section(text_containers), "subtitles": _section([]),
                   "audio_voice": _section(audio_containers), "video_with_audio": _section([]),
                   "lip_face_data": _section([])},
        "language_switching": {"mechanism": "unverified", "independent_text_voice": None},
        "mod_injection": {"strategy": "unverified", "non_destructive": True, "requires_repack": None,
                          "encryption_or_drm": {"encrypted": None, "signature_checked": None,
                                                "policy": "document_only_no_bypass"}},
        "known_pitfalls": pitfalls,
        "roundtrip_status": {"text": {key: dict(none) for key in
                                      ("R0_byte_identical", "R1_same_length", "R2a_shorter", "R2b_equal_struct", "R2c_longer")}},
    }
    document = json.loads(json.dumps(document, sort_keys=True))
    result = profiles.validate_draft(document)
    if not result["ok"]:
        raise ValueError("The measurements do not form a valid draft: " + "; ".join(result["errors"]))
    return document


def check_target(root, out):
    target = Path(out).resolve()
    if target.is_relative_to(Path(root).resolve()):
        raise ValueError("Output must be outside the game folder")
    if target.exists():
        raise ValueError("Output file already exists")
    return target


def write(root, document, out):
    """Write the draft as UTF-8 JSON with LF endings outside the game folder; never overwrite."""
    target = check_target(root, out)
    data = (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    with open(target, "xb") as handle:
        handle.write(data)
    return {"out_sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
