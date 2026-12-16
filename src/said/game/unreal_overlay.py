"""Separate Unreal PAKs for existing raw PCM voice members only."""
import hashlib
import os
import struct
import uuid
from pathlib import Path

from said.core.provenance import hash_bytes, hash_file
from said.game import mod
from said.game import unrealpak_assets as pak
from said.game.loose_assets import _safe


def _string(text):
    if text.isascii():
        raw = text.encode("ascii") + b"\0"
        return struct.pack("<i", len(raw)) + raw
    raw = text.encode("utf-16-le") + bytes(2)
    return struct.pack("<i", -(len(raw) // 2)) + raw


def _index(stream):
    size = os.fstat(stream.fileno()).st_size
    try:
        footer, entries, width = pak._load(stream, size)
    except pak.NotPak as error:
        raise ValueError("Missing PAK footer") from error
    version = footer["version"]
    mount = footer["mount"]
    end = footer.get("index_end", footer["offset"] + footer["length"])
    if (version not in (*range(2, 10), 11) or (version == 9 and not footer["frozen_flag"])
            or not footer["valid_index"] or end != footer["footer_start"]
            or (width == 1) != (version == 8 and len(footer["names"]) == 4)):
        raise ValueError("Unsupported or damaged Unreal PAK index")
    if (not mount.startswith("../../../") or not mount.endswith("/")
            or (mount != "../../../" and not _safe(mount[9:-1])) or ":" in mount or "\ufffd" in mount):
        raise ValueError("Unsafe Unreal mount")
    index = {}
    seen = set()
    for member, raw, record in entries:
        if (not _safe(raw) or ":" in raw or "\ufffd" in raw or member.casefold() in seen
                or record["offset"] + record["span"] + record["size"] > footer["offset"]):
            raise ValueError("Ambiguous, unsafe or out-of-range Unreal member")
        seen.add(member.casefold())
        index[member] = raw, record
    return footer, index, width


def _payload(stream, footer, record, width):
    if record["encrypted"] or record["size"] > mod.MAX_TAKE * 2 or record["span"] > 1024 * 1024:
        raise ValueError("Protected or oversized Unreal member")
    if footer["version"] == 11:
        return pak._data(stream, footer["offset"], footer, record, mod.MAX_TAKE)
    digest = pak._local_digest(stream, footer, record, width)
    stored = stream.read(record["size"])
    if len(stored) != record["size"] or hashlib.sha1(stored).digest() != digest:
        raise ValueError("Unreal member hash mismatch")
    if record["method"]:
        pos = record["span"] + (0 if footer["version"] >= 5 else record["offset"])
        start = pos
        for first, last in record["blocks"]:
            if first != pos or last <= first:
                raise ValueError("Invalid Unreal compression block")
            pos = last
        if pos - start != len(stored):
            raise ValueError("Unreal compression size mismatch")
        return pak._data(stream, footer["offset"], footer, record, mod.MAX_TAKE)
    if record["usize"] != len(stored) or len(stored) > mod.MAX_TAKE:
        raise ValueError("Invalid Unreal member size")
    return stored


class CompanionArchive(ValueError):
    """An adjacent signature or IoStore component rules out standalone packaging."""


def _plan(folder, base, scope=None, adapt_wav=False):
    if base.suffix.lower() != ".pak" or mod.is_linked(base) or not base.is_file():
        raise ValueError("Expected standalone Unreal PAK")
    if any(os.path.lexists(base.with_suffix(ext)) for ext in (".sig", ".utoc", ".ucas")):
        raise CompanionArchive("Signed or IoStore companion archives require a title-specific adapter")
    members, review = mod._plan_archive(folder, False, mod.MAX_BYTES, mod.MAX_TAKE, unreal=True, scope=scope)
    if any(n for key, n in review["skipped"].items() if key != "unchanged"):
        raise ValueError("Unreal overlay needs all replacement takes")
    selected = {}
    with base.open("rb") as stream:
        footer, index, width = _index(stream)
        if footer["index_pin"] != review["unreal_base"]:
            raise mod.ArchiveChanged("Unreal index changed")
        for member, (_, path, pin, _) in sorted(members.items()):
            if member not in index or not member.lower().endswith(".wav"):
                raise ValueError("Only existing raw WAV members can be replaced")
            raw, record = index[member]
            original = _payload(stream, footer, record, width)
            prepared, pin, _ = mod.prepare_wave(original, path, pin, member, review, pcm_only=True,
                                                 adapt_wav=adapt_wav)
            if hash_bytes(original) == pin:
                raise ValueError("Unchanged take")
            selected[raw] = (prepared, pin)
    review.update(format="pak", pak_version=footer["version"], method_bytes=width,
                  mount=footer["mount"], base_name=base.name)
    if footer["version"] == 11:
        review["path_seed"] = str(footer["path_seed"])
    return review, selected


def preview_overlay(folder, original, *, scope=None, adapt_wav=False):
    return _plan(Path(folder), Path(original), scope, adapt_wav=adapt_wav)[0]


def _write(out, review, selected):
    version, width = review["pak_version"], review["method_bytes"]
    index = bytearray(_string(review["mount"]) + struct.pack("<I", len(selected)))
    files = []
    for raw, (path, pin) in selected.items():
        data = mod.overlay_take(path)
        if hash_bytes(data) != pin:
            raise mod.ArchiveChanged("Changed take")
        entry = struct.pack("<QQ", len(data), len(data)) + bytes(width) + hashlib.sha1(data).digest()
        if version >= 3:
            entry += bytes(5)
        if version == 11:
            files.append((raw, out.tell(), len(data)))
        else:
            index += _string(raw) + struct.pack("<Q", out.tell()) + entry
        out.write(bytes(8) + entry + data)
    offset = out.tell()
    sections = ()
    if version == 11:
        from said.game import unreal_index
        index, sections = unreal_index.encode(offset, index, int(review["path_seed"]), files, _string)
    out.write(index)
    for section in sections:
        out.write(section)
    if version >= 7:
        out.write(bytes(16))
    if version >= 4:
        out.write(bytes(1))
    out.write(pak.MAGIC + struct.pack("<IQQ", version, offset, len(index)) + hashlib.sha1(index).digest())
    if version == 9:
        out.write(bytes(1))
    if version >= 8:
        out.write(bytes((4 if width == 1 else 5) * pak.NAME_WIDTH))


def replay_overlay(stream, folder, original, revision, scope, *, adapt_wav=False):
    review, selected = _plan(folder, original, scope, adapt_wav=adapt_wav)
    if not selected or review["revision"] != revision:
        raise mod.ArchiveChanged("PAK changed since review")
    _write(stream, review, selected)
    return review


def build_overlay(package_dir, original, out, *, expected_revision=None, scope=None, adapt_wav=False):
    folder, base, out = Path(package_dir).resolve(), Path(original), Path(out)
    target = out.parent.resolve() / out.name
    if (target.suffix.lower() != ".pak" or os.path.lexists(target) or not target.parent.is_dir()
            or any(target.is_relative_to(folder / part) for part in ("source", "takes"))):
        raise ValueError("Choose a new .pak in a private work folder")
    review, selected = _plan(folder, base, scope, adapt_wav=adapt_wav)
    if not selected:
        raise ValueError("No changed takes")
    if expected_revision is not None and review["revision"] != expected_revision:
        raise mod.ArchiveChanged("Package changed since review")
    base_pin = hash_file(base)
    stage = target.with_name(uuid.uuid4().hex + ".pending")
    with stage.open("xb") as stream:
        _write(stream, review, selected)
    with stage.open("rb") as stream:
        footer, index, width = _index(stream)
        if (footer["mount"] != review["mount"] or footer["version"] != review["pak_version"]
                or str(footer.get("path_seed")) != str(review.get("path_seed"))
                or width != review["method_bytes"] or {name for name, _ in index.values()} != selected.keys()):
            raise ValueError("Unreal output index mismatch")
        for raw, record in index.values():
            if hash_bytes(_payload(stream, footer, record, width)) != selected[raw][1]:
                raise ValueError("Unreal output bytes differ")
    if hash_file(base) != base_pin or preview_overlay(folder, base, scope=scope, adapt_wav=adapt_wav) != review:
        raise mod.ArchiveChanged("Unreal source changed")
    if mod.is_linked(stage):
        raise ValueError("Linked Unreal output")
    size, digest = stage.stat().st_size, hash_file(stage)
    mod.publish_new(stage, target)
    return {**review, "schema": "said.unreal.overlay.v1", "out": str(target), "bytes": size,
            "sha256": digest, "base_sha256": base_pin, "runtime_overlay": "unverified"}
