"""Read the pinned producer row as editorial evidence for one open listening case."""
from hashlib import sha256
import math
from pathlib import Path
import re

from said.game import take_manifest

from .files import read_stable_bytes


HEADER_LIMIT = 1024 * 1024
ENTRIES_LIMIT = 32 * 1024 * 1024
STATES = {"pending", "rejected", "accepted", *take_manifest.STOCK_STATES}


def _inputs(root, relative, path_guard):
    name = Path(relative)
    if (name.anchor or ".." in name.parts or any(p.startswith("_") or ":" in p for p in name.parts)
            or not name.name.endswith(".manifest.json")):
        raise ValueError("Invalid take evidence manifest path")
    header = root / name
    paths = (header, header.with_name(header.name.removesuffix(".manifest.json") + ".takes.jsonl"))
    for path in paths:
        if path_guard:
            path_guard(path)
        if not path.resolve().is_relative_to(root):
            raise ValueError("Take evidence path is outside the review root")
    return paths


def _read_pinned(path, digest, limit):
    raw = read_stable_bytes(path, limit=limit)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Take evidence bytes changed")
    return raw


def _read_index(paths, pin):
    header_path, entries_path = paths
    header = take_manifest.read_json(_read_pinned(header_path, pin, HEADER_LIMIT))
    if not isinstance(header, dict) or header.get("schema") != take_manifest.SCHEMA:
        raise ValueError("Unsupported take evidence manifest")
    entries_pin = header.get("entries_sha256")
    raw = _read_pinned(entries_path, entries_pin, ENTRIES_LIMIT)
    return ((header_path, pin, HEADER_LIMIT), (entries_path, entries_pin, ENTRIES_LIMIT)), take_manifest.read_entries(header, raw)


def load(root, spec, cache, *, path_guard=None):
    """Select only the exact manifest occurrence. This never updates the review."""
    try:
        if (not isinstance(spec, dict) or set(spec) != {"manifest", "sha256", "line_id", "occ"}
                or any(not isinstance(value, str) or not value for value in spec.values())
                or not re.fullmatch(r"[a-f0-9]{64}", spec["sha256"])):
            raise ValueError("Invalid take evidence declaration")
        identity = spec["line_id"], spec["occ"]
        if any(len(part) > 160 or not part.isprintable() for part in identity):
            raise ValueError("Invalid occurrence identifier")
        paths = _inputs(root, spec["manifest"], path_guard)
        key = paths, spec["sha256"]
        if key not in cache:
            try:
                cache[key] = _read_index(*key)
            except (OSError, ValueError):
                cache[key] = (), {}
        refs, rows = cache[key]
        row = rows[identity]
        slot, state = row["slot"], row["state"]
        offset, duration = slot["offset_s"], slot["dur_s"]
        if (not isinstance(state, str) or state not in STATES
                or any(not isinstance(slot.get(key), str) or not slot[key] for key in ("kind", "bank", "stream_ref"))
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in (offset, duration))
                or offset < 0 or duration <= 0):
            raise ValueError("Invalid take evidence position or state")
        return refs, {"status": "bound", "line_id": identity[0], "occ": identity[1],
                      "state": state, "bank_offset_s": offset, "slot_duration_s": duration}
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return (), None


def current(evidence, *, path_guard=None):
    refs, projection = evidence
    if projection is not None:
        try:
            for path, digest, limit in refs:
                if path_guard:
                    path_guard(path)
                _read_pinned(path, digest, limit)
            return projection
        except (OSError, ValueError):
            pass
    return {"status": "unverified"}
