"""Delta PCK for existing raw audio resources. No import, conversion or mounting."""
import hashlib
import mmap
import os
import struct
import uuid
from pathlib import Path

from said.core.provenance import hash_bytes, hash_file
from said.game import mod


def _inspect(data):
    try:
        from game_dubbing_pipeline.adapters.engines.godot import parse_godot_pck
    except ImportError as exc:
        raise ValueError("Godot PCK needs the full SAID installation") from exc
    pck = parse_godot_pck(data)
    if not pck or pck.embedded or any(e.flags for e in pck.entries):
        raise ValueError("Expected standalone, unprotected full PCK")
    major, minor, _ = pck.engine_version
    expected = 2 if minor <= 4 else 3 if minor <= 6 else 4
    if major != 4 or minor > 7 or pck.format_version != expected:
        raise ValueError("Unsupported Godot engine and PCK version combination")
    return pck, struct.unpack_from("<Q", data, 24)[0]


def claims(path, head):
    return path.lower().endswith(".pck") and head.startswith(b"GDPC")


AUDIO = set(mod.TAKE_EXTENSIONS)


def _records(data, container):
    from said.game.zip_assets import _asset_id
    source, base = _inspect(data)
    index = {entry.resource_path for entry in source.entries}
    digest = hash_bytes(data)
    for entry in source.entries:
        name = entry.resource_path
        ext = Path(name).suffix.lower()
        if ext not in AUDIO or name + ".import" in index or name + ".remap" in index:
            continue
        pos = base + entry.offset
        if not mod.matches_audio_container(ext, data[pos:pos + min(entry.size, 12)]):
            continue
        yield {"id": _asset_id(container, name), "adapter": "godot", "container": container,
               "member": name, "kind": "audio", "name": name.rsplit("/", 1)[-1],
               "bytes": entry.size, "playable": True, "base_sha256": digest,
               "target_sha256": hash_bytes(memoryview(data)[pos:pos + entry.size])}, pos


def scan(base, containers, kinds, want=None):
    rows, bad = [], 0
    if "audio" in kinds:
        for container in containers:
            try:
                with (base / container).open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    matches = [r for r, _ in _records(data, container) if want is None or r["id"] == want]
                    rows.extend(matches)
                    if want is not None and matches:
                        break
            except (OSError, ValueError):
                bad += 1
    return rows, {}, bad


def read_audio(base, record, max_bytes):
    container = record.get("container")
    if not container or not container.lower().endswith(".pck"):
        raise ValueError("Missing PCK container")
    with (base / container).open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for row, pos in _records(data, container):
            if row["id"] == record["id"] and row["bytes"] <= max_bytes and row["member"] == record["member"]:
                if record.get("base_sha256", row["base_sha256"]) != row["base_sha256"]:
                    raise ValueError("PCK changed")
                return data[pos:pos + row["bytes"]], row["name"]
    raise ValueError("Unknown or oversized PCK audio")


def _aligned(size):
    return (size + 31) & ~31


def _write(stream, source, members):
    version = source.format_version
    directory = bytearray(struct.pack("<I", len(members)))
    payload = 0
    for name, (_, path, pin, size) in members.items():
        data = mod.overlay_take(path)
        if hash_bytes(data) != pin:
            raise mod.ArchiveChanged("Changed take")
        raw = name.encode("utf-8")
        raw += bytes(-len(raw) % 4)
        directory += struct.pack("<I", len(raw)) + raw
        directory += struct.pack("<QQ16sI", payload, size, hashlib.md5(data).digest(), 0)
        payload += _aligned(size)
    front = version == 2
    base = _aligned(96 + len(directory)) if front else _aligned(104)
    stream.write(struct.pack("<4s5IQ", b"GDPC", version, *source.engine_version, 0 if front else 2, base))
    if not front:
        stream.write(struct.pack("<Q", base + payload))
    stream.write(bytes(64))
    if front:
        stream.write(directory)
    stream.write(bytes(base - stream.tell()))
    for _, path, pin, size in members.values():
        data = mod.overlay_take(path)
        if hash_bytes(data) != pin:
            raise mod.ArchiveChanged("Changed take")
        stream.write(data)
        stream.write(bytes(_aligned(size) - size))
    if not front:
        stream.write(directory)


def _plan(package, original, scope=None, adapt_wav=False):
    if original.suffix.lower() != ".pck" or mod.is_linked(original) or not original.is_file():
        raise ValueError("Expected a local PCK")
    members, review = mod._plan_archive(package, False, mod.MAX_BYTES, mod.MAX_TAKE, godot=True, scope=scope)
    if any(n for key, n in review["skipped"].items() if key != "unchanged"):
        raise ValueError("Godot overlay requires a complete package of matching raw takes")
    members = dict(sorted(members.items()))
    with original.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        source, base = _inspect(data)
        original_hash = hash_bytes(data)
        if review["godot_base"] != original_hash:
            raise ValueError("Wrong PCK for this package")
        index = {e.resource_path: e for e in source.entries}
        for name, (_, path, pin, _) in members.items():
            entry = index.get(name)
            if not entry or name + ".import" in index or name + ".remap" in index:
                raise ValueError("Missing or imported Godot resource: " + name)
            pos = base + entry.offset
            head = data[pos:pos + min(entry.size, 12)]
            if not mod.matches_audio_container(Path(name).suffix.lower(), head):
                raise ValueError("Expected raw audio in base: " + name)
            if name.lower().endswith(".wav"):
                if entry.size > mod.MAX_TAKE:
                    raise ValueError("Oversized base WAV")
                converted, pin, size = mod.prepare_wave(data[pos:pos + entry.size], path, pin, name, review,
                                                        adapt_wav=adapt_wav)
                members[name] = (members[name][0], converted, pin, size)
            if hash_bytes(memoryview(data)[pos:pos + entry.size]) == pin:
                raise ValueError("Unchanged audio: " + name)
    review.update(format="pck", base_name=original.name, pck=source.format_version, engine=source.engine_version)
    return members, review, source


def preview_overlay(package, original, *, scope=None, adapt_wav=False):
    return _plan(Path(package).resolve(), Path(original), scope, adapt_wav=adapt_wav)[1]


def replay_overlay(stream, folder, original, revision, scope, *, adapt_wav=False):
    members, review, source = _plan(folder, original, scope, adapt_wav=adapt_wav)
    if not members or review["revision"] != revision:
        raise mod.ArchiveChanged("PCK changed since review")
    _write(stream, source, members)
    return review


def build_overlay(package, original, out, *, expected_revision=None, scope=None, adapt_wav=False):
    package, original, out = Path(package).resolve(), Path(original), Path(out)
    target = out.parent.resolve() / out.name
    if target.suffix.lower() != ".pck" or os.path.lexists(target) or not target.parent.is_dir():
        raise ValueError("Choose a new .pck path in an existing folder")
    if any(target.is_relative_to(package / part) for part in ("source", "takes")):
        raise ValueError("Keep the overlay outside source and takes")
    members, review, source = _plan(package, original, scope, adapt_wav=adapt_wav)
    if not members:
        raise ValueError("No changed takes")
    if expected_revision is not None and review["revision"] != expected_revision:
        raise mod.ArchiveChanged("Package changed since review")
    original_hash = review["godot_base"]
    stage = target.with_name(uuid.uuid4().hex + ".pending")
    with stage.open("xb") as stream:
        _write(stream, source, members)
    with stage.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        result, base = _inspect(data)
        if (result.engine_version != source.engine_version
                or [e.resource_path for e in result.entries] != list(members)):
            raise ValueError("PCK index mismatch")
        for entry in result.entries:
            pos = base + entry.offset
            if hash_bytes(data[pos:pos + entry.size]) != members[entry.resource_path][2]:
                raise ValueError("PCK payload mismatch")
        digest = hash_bytes(data)
    current = preview_overlay(package, original, scope=scope, adapt_wav=adapt_wav)
    if (hash_file(original) != original_hash or current["revision"] != review["revision"]
            or mod.is_linked(stage) or hash_file(stage) != digest):
        raise mod.ArchiveChanged("PCK inputs or output changed")
    size = stage.stat().st_size
    mod.publish_new(stage, target)
    return {"schema": "said.game.godot-overlay.v1", "out": str(target), "sha256": digest,
            "base_sha256": original_hash, "pck": source.format_version, "engine": source.engine_version,
            "members": len(members), "bytes": size, "skipped": review["skipped"], "payload_bytes": review["payload_bytes"], "runtime_overlay": "unverified"}
