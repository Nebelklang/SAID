"""Bind take-manifest entries to exact dialogue map occurrence pairs."""
from __future__ import annotations

from said.game import take_manifest

from . import catalogue, transport


def binding(dialogue):
    manifest = dialogue.manifest
    payload = {"map": manifest}
    if dialogue.cut is not None:
        payload["cut"] = dialogue.cut
    return {"map_id": transport.map_id(manifest),
            "shard_index_sha256": catalogue.sha256(catalogue.compact_json(payload))}


def _check_header(dialogue, header):
    manifest = dialogue.manifest
    catalogue.require(isinstance(header, dict) and header.get("schema") == take_manifest.SCHEMA,
                      "Unsupported take manifest")
    catalogue.require(header.get("title_id") == manifest.get("title_id", manifest["work"]) and header.get("build_id") == manifest["build"],
                      "Take manifest title or build differs from the dialogue map")
    catalogue.require(header.get("dialogue_map") == binding(dialogue), "Take manifest dialogue binding mismatch")


def _check_rows(dialogue, rows):
    by_line = {}
    for line_id, occ in rows:
        if line_id not in by_line:
            line = dialogue.lines.get(line_id)
            by_line[line_id] = {item["id"] for item in line["occurrences"]} if line else set()
        catalogue.require(occ in by_line[line_id], "Take manifest occurrence does not belong to its line")
    return {"ok": True, **binding(dialogue), "entries": len(rows)}


def validate(dialogue, header, entries):
    _check_header(dialogue, header)
    return _check_rows(dialogue, take_manifest.read_entries(header, entries))


def validate_indexed(dialogue, header, rows):
    """Verify occurrence membership for rows already verified by take_manifest.load."""
    _check_header(dialogue, header)
    return _check_rows(dialogue, rows)
