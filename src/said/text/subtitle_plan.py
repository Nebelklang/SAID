"""Bind accepted takes to verified local caption and wording evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, replace
from importlib.resources import files
import json
import math
import re

from said.core.jobs import atomic_new
from said.core.provenance import hash_bytes, hash_file, hash_json
from said.game import take_manifest
from .subtitle_conform import Decision, ENCODINGS, GRAMMARS, Limits, conform, measurements

PLAN = "said.subtitle.conform.plan.v1"
CACHE = "said.subtitle.conform.cache.private.v1"
OVERLAY = "said.subtitle.overlay.private.v1"
CATALOGUE = "said.subtitle.catalogue.private.v1"
LIMITS = "said.subtitle.limits.v1"
BINDING = ("title_id", "build_id", "target_locale")
_SHA = re.compile(r"[0-9a-f]{64}")


def _jsonl(rows):
    return b"".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False,
                              separators=(",", ":")).encode("utf-8") + b"\n" for row in rows)


def _records(path):
    with path.open("rb") as stream:
        while raw := stream.readline(1 << 20):
            if not raw.endswith(b"\n"):
                raise ValueError("Subtitle records require LF-terminated UTF-8 JSONL under 1 MiB per row")
            try:
                row = take_manifest.read_json(raw.decode("utf-8"))
            except (ValueError, UnicodeError) as exc:
                raise ValueError("Invalid subtitle JSONL record") from exc
            if not isinstance(row, dict):
                raise ValueError("Subtitle JSONL records must be objects")
            yield row


def _grammar(format_name):
    if format_name == "rage":
        from said.game.rage_subtitles import GRAMMAR

        return GRAMMAR
    if format_name not in GRAMMARS:
        raise ValueError("Unknown subtitle format")
    return GRAMMARS[format_name]


def _duration(value):
    if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
        raise ValueError("Invalid subtitle display duration")
    return value


def _header(records, schema):
    header = next(records, {})
    if header.get("schema") != schema or any(not isinstance(header.get(key), str) or not header[key]
                                             for key in (*BINDING, "format")):
        raise ValueError("Invalid subtitle input header")
    return header


def _scope(header):
    return {name: header[name] for name in BINDING}


def _sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def measure_catalogue(path):
    """Measure observed maxima without retaining catalogue text or borrowing the audio clock."""
    digest = hash_file(path)
    records = _records(path)
    header = _header(records, CATALOGUE)
    grammar = _grammar(header["format"])
    max_width, max_cps, timed, count = 0, None, 0, 0
    for row in records:
        width, length = measurements(grammar.tokenize(row["text"]))
        duration = _duration(row.get("display_ms"))
        max_width = max(max_width, width)
        count += 1
        if duration is not None:
            rate = length * 1000 / duration
            max_cps = rate if max_cps is None else max(max_cps, rate)
            timed += 1
    if not max_width:
        raise ValueError("The official subtitle sample contains no visible text")
    if hash_file(path) != digest:
        raise ValueError("Subtitle catalogue input changed during measurement")
    return {"schema": LIMITS, **_scope(header), "format": header["format"],
            "catalogue_sha256": digest, "rows": count, "timed_rows": timed,
            **asdict(Limits(max_width, max_cps))}


def _read_limits(path, binding):
    raw = path.read_bytes()
    row = take_manifest.read_json(raw)
    width, rate = row["max_line_chars"], row["max_cps"]
    if (row.get("schema") != LIMITS or any(row.get(key) != value for key, value in binding.items())
            or type(width) is not int or width < 1 or not _sha(row.get("catalogue_sha256"))):
        raise ValueError("Subtitle limits do not match the source build and format")
    return Limits(width, _duration(rate)), hash_bytes(raw)


def _index_cache(records, takes, grammar):
    rows = {}
    for row in records:
        try:
            key = row["line_id"], row["occ"]
            if key not in takes or key in rows:
                raise ValueError("Unknown or duplicate subtitle cache occurrence")
            source = row["source"]
            encoding = source["encoding"]
            address = source["address"]
            if (encoding not in ENCODINGS or grammar.encoding not in (None, encoding)
                    or not isinstance(address, list) or not address
                    or any(not isinstance(part, str) or not part for part in address)):
                raise ValueError("Invalid subtitle source address or encoding")
            if hash_bytes(source["text"].encode(encoding)) != source["sha256"]:
                raise ValueError("Subtitle source SHA-256 mismatch")
            _duration(source.get("display_ms"))
            wording = row.get("wording")
            if wording is not None and (
                hash_bytes(wording["text"].encode("utf-8")) != wording["sha256"]
                or not _sha(wording.get("take_pcm_sha256"))
            ):
                raise ValueError("Invalid wording cache fingerprint")
            rows[key] = row
        except (KeyError, TypeError, UnicodeError) as exc:
            raise ValueError("Invalid subtitle cache record") from exc
    return rows


def _build(manifest, cache, limits_path, *, cue_guard=None):
    take_header, takes, manifest_digest = take_manifest.load(manifest)
    cache_digest = hash_file(cache)
    records = _records(cache)
    header = _header(records, CACHE)
    if (_scope(header) != _scope(take_header) or header.get("dialogue_map") != take_header["dialogue_map"]
            or header.get("manifest_sha256") != manifest_digest):
        raise ValueError("Subtitle cache does not match the take manifest and dialogue map")
    grammar = _grammar(header["format"])
    limits, limits_digest = _read_limits(limits_path, {**_scope(header), "format": header["format"]})
    rows = _index_cache(records, takes, grammar)
    if hash_file(cache) != cache_digest:
        raise ValueError("Subtitle cache changed during planning")

    cue_binding = cue_guard(take_header, takes, rows, header["format"]) if cue_guard else None
    decisions, links, aliases = {}, {}, defaultdict(list)
    for key, row in rows.items():
        aliases[tuple(row["source"]["address"])].append(key)
    for key, take in takes.items():
        if take["state"] != "accepted":
            continue
        row = rows.get(key, {})
        source, spoken = row.get("source"), row.get("wording")
        pcm_digest = take["take"]["sha256"]
        links[key] = {"occurrence_sha256": hash_json(key), "source_sha256": source and source["sha256"],
                      "wording_sha256": spoken and spoken["sha256"], "take_pcm_sha256": pcm_digest}
        reason = None
        if source is None:
            reason = "source_unbound"
        elif take["gates"]["wording"] != "pass" or spoken is None:
            reason = "wording_unverified"
        elif spoken["take_pcm_sha256"] != pcm_digest:
            reason = "wording_take_mismatch"
        elif (take["fit"]["vs_slot"] == "longer" or take["gates"]["timing"] == "conflict"
              or take["gates"]["level_contract"] == "fail" or take["gates"]["listening"] == "rejected"):
            reason = "take_unfit"
        if reason is None:
            decisions[key] = conform(source["text"].encode(source["encoding"]), spoken["text"],
                                     grammar, source["encoding"], limits, source.get("display_ms"))
        else:
            decisions[key] = Decision("review", b"", reason)
    complete_addresses = rows.keys() == takes.keys()
    for keys in aliases.values():
        rewritten = [key for key in keys if key in decisions and decisions[key].state == "rewritten"]
        if not rewritten:
            continue
        if (len(rewritten) != len(keys) or len({decisions[key].output for key in rewritten}) != 1
                or len({rows[key]["source"]["sha256"] for key in keys}) != 1):
            reason = "shared_source_conflict"
        elif not complete_addresses:
            reason = "source_aliases_unverified"
        else:
            continue
        for key in rewritten:
            decisions[key] = replace(decisions[key], state="review", reason=reason)

    counts = dict.fromkeys(("unchanged", "rewritten", "review"), 0)
    review_label = "review"
    if header["target_locale"].split("-")[0].lower() == "de":
        resource = files(__package__).joinpath("locales", "de", "subtitle_status.json")
        review_label = json.loads(resource.read_text(encoding="utf-8"))["review"]
    plan_rows, overlay_rows = [], []
    for key, decision in sorted(decisions.items()):
        state = decision.state
        counts[state] += 1
        evidence = links[key]
        output_hash = evidence["source_sha256"] if state != "rewritten" else hash_bytes(decision.output)
        plan_rows.append({**evidence, "output_sha256": output_hash,
                          "decision": review_label if state == "review" else state, "reason": decision.reason})
        if state == "rewritten":
            source = rows[key]["source"]
            encoding = source["encoding"]
            overlay_rows.append({"line_id": key[0], "occ": key[1], "address": source["address"],
                                 "encoding": encoding, "source_sha256": source["sha256"],
                                 "output_sha256": output_hash, "text": decision.output.decode(encoding)})
    overlay = _jsonl([{"schema": OVERLAY, **_scope(header), "format": header["format"],
                       "dialogue_map": header["dialogue_map"], "manifest_sha256": manifest_digest},
                      *overlay_rows])
    index = {"schema": PLAN, "manifest_sha256": manifest_digest, "cache_sha256": cache_digest,
             "limits_sha256": limits_digest, "overlay_sha256": hash_bytes(overlay), **counts}
    if cue_binding is not None:
        index["cue_binding_sha256"] = cue_binding
    return _jsonl([index, *plan_rows]), overlay, {**index, "ok": True}


def run(manifest, cache, limits, output, *, verify=False, cue_guard=None):
    """Publish a new bundle or compare an existing bundle against all inputs."""
    plan, overlay, result = _build(manifest, cache, limits, cue_guard=cue_guard)
    plan_path, overlay_path = output / "plan.jsonl", output / "overlay.private.jsonl"
    if not verify:
        output.mkdir()
        atomic_new(overlay_path, lambda path: path.write_bytes(overlay))
        atomic_new(plan_path, lambda path: path.write_bytes(plan))
    if hash_file(overlay_path) != hash_bytes(overlay) or hash_file(plan_path) != hash_bytes(plan):
        raise ValueError("Subtitle conform bundle differs from verified inputs")
    return result
