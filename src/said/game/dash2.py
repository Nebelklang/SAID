"""Profile-bound Rockman DASH 2 demo XA sector patches, without rebuilding an image."""

import hashlib
import io
import json
import sys
import types
import uuid
import wave
import zipfile
import zlib
from pathlib import Path

from said.core.capabilities import decode
from said.core.jobs import rename_exclusive
from said.core.pack_catalog import plain_path
from said.core.provenance import hash_bytes
from said.game.disc_psx import RAW, SYNC, open_cue
from said.review.files import read_stable_bytes

PROFILE = "title:rockman-dash2-episode1-jp-demo"
CODEC = "abf9ba57b2a659a0c32590878aa4dca9ade421f167cccdb77b2825c76636f5e9"
FRAMES = 2016
RATE = 37800
MAX_SECTORS = 4096


def _codec_source(studio):
    if studio.suffix.lower() == ".zip":
        plain_path(studio)
        raw = read_stable_bytes(studio, limit=8 * 1024 * 1024)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = [m for m in archive.infolist() if m.filename in (
                "DASH2-Studio/dash2xa/codec.py", "dash2xa/codec.py")]
            if len(members) != 1 or members[0].file_size > 65536 or members[0].compress_type not in (
                zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED
            ):
                raise ValueError("Unrecognized DASH2-Studio codec")
            with archive.open(members[0]) as member:
                return member.read(65537)
    path = studio / "dash2xa" / "codec.py"
    plain_path(path)
    return read_stable_bytes(path, limit=65536)


def verified_codec(studio):
    try:
        source = _codec_source(studio)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
        raise ValueError("Unrecognized DASH2-Studio codec") from exc
    if hash_bytes(source) != CODEC:
        raise ValueError("Unrecognized DASH2-Studio codec")
    return source


def _codec(studio):
    source = verified_codec(studio)
    # Execute only the reviewed byte string. No project imports, path search or cached bytecode.
    module = types.ModuleType("_said_xa_" + uuid.uuid4().hex)
    sys.modules[module.__name__] = module
    try:
        exec(  # noqa: S102 - the exact raw byte digest is pinned above
            compile(source, "<pinned DASH2 XA codec>", "exec", dont_inherit=True),
            module.__dict__,
        )
    finally:
        sys.modules.pop(module.__name__, None)
    return module


# The stock demo's executable contains file locations, not speech boundaries.
STOCK = "4cb4344526c95aa6c1183ae286901af9d8f1e439cb03286c2fc39eb4bb39567b"
SLOTS = {"XA/ST23_37.XA": 93, "XA/ST24_37.XA": 94, "XA/ST25_37.XA": 95}


def _verify_table(track, entries, serial):
    by_name = {path: (offset, size) for path, offset, size in entries}
    address, length = by_name[serial]
    if length < 0x50A4C + 96 * 12:
        raise ValueError("Missing stock XA table")
    for path, slot in SLOTS.items():
        if path not in by_name:
            raise ValueError("Missing stock XA extent")
        offset, size = by_name[path]
        track.seek(address + 0x50A4C + slot * 12)
        entry = track.read(8)
        lba, byte_count = (
            int.from_bytes(entry[:4], "little"),
            int.from_bytes(entry[4:], "little"),
        )
        if offset != track.end + lba * RAW or size * 2336 != byte_count * RAW:
            raise ValueError("Stock XA address mismatch")


def _zero_sector(raw):
    # With predictor 0 in both first units, zero nibbles reset both histories.
    # Require the mirrored parameters too. Invalid encodings cannot mark a gap.
    for at in range(24, 2328, 128):
        head = raw[at : at + 16]
        if (
            head[:4] != head[4:8]
            or head[8:12] != head[12:]
            or any(raw[at + 16 : at + 128])
            or any(x > 0x3C or (x & 15) > 12 for x in head)
            or (head[4] | head[5]) & 0x30
        ):
            return False
    return True


def _regions(track, group):
    # One isolated zero sector inside activity is not a split. Never cross an EOF.
    spans = []
    first = previous = None
    ends = set(group["ends"])

    def close():
        if first is not None:
            spans.append({"first": first, "count": previous - first + 1})

    for i, lba in enumerate(group["lbas"]):
        if not _zero_sector(_sector(track, lba)):
            if previous is not None and i - previous > 2:
                close()
                first = None
            if first is None:
                first = i
            previous = i
        if i in ends:
            close()
            first = previous = None
    close()
    return spans


def _streams(track, profile):
    if profile["profile_id"] != PROFILE or profile["serial"] != "SLPS_021.09":
        raise ValueError("Expected the Japanese DASH 2 Episode 1 demo")
    streams = {}
    seen = set()
    entries = track.entries(profile["serial"])
    if profile["hashes"][0] == STOCK:
        _verify_table(track, entries, profile["serial"])
    for path, offset, size in entries:
        if not path.startswith("XA/") or not path.endswith(".XA"):
            continue
        for pos in range(offset, offset + size, RAW):
            lba = (pos - track.end) // RAW
            track.seek(pos)
            head = track.read(24)
            if (
                lba in seen
                or head[:12] != SYNC
                or head[15] != 2
                or head[16:20] != head[20:24]
            ):
                raise ValueError("Invalid XA sector")
            seen.add(lba)
            file_no, channel, mode, coding = head[16:20]
            if mode & 0x24 != 0x24:
                continue
            if coding != 1 or mode & 0x0A:
                raise ValueError("Unsupported XA coding")
            key = f"{Path(path).name}:{channel}"
            group = streams.setdefault(
                key, {"file": file_no, "channel": channel, "lbas": [], "ends": []}
            )
            if group["file"] != file_no:
                raise ValueError("Ambiguous XA stream")
            group["lbas"].append(lba)
            if mode & 0x80:
                group["ends"].append(len(group["lbas"]) - 1)
    if not streams:
        raise ValueError("No compatible XA streams")
    return streams


def master_info(path):
    plain_path(path)
    data = read_stable_bytes(path, limit=FRAMES * MAX_SECTORS * 4 + 65536)
    try:
        with wave.open(io.BytesIO(data)) as wav:
            count, remainder = divmod(wav.getnframes(), FRAMES)
    except (wave.Error, EOFError) as error:
        raise ValueError("Invalid WAV master") from error
    if remainder or not 1 <= count <= MAX_SECTORS:
        raise ValueError("Expected whole sectors")
    digest = hash_bytes(data)
    _master(path, digest, count)
    return count, digest


def adapted_source(path, expected=None):
    """Read the same canonical PCM used for SAID reviews and bind the complete source."""
    from math import gcd

    from said.review.audio import read_pcm

    plain_path(path)
    identity, pcm, mask = read_pcm(path, include_file_sha256=True)
    rate, channels, frames = (
        identity[k] for k in ("sample_rate", "channels", "frames")
    )
    digest = identity["file_sha256"]
    if expected is not None and digest != expected:
        raise ValueError("Master hash changed")
    if (
        channels not in (1, 2)
        or (mask and mask != (4 if channels == 1 else 3))
        or not 8000 <= rate <= 192000
        or max(RATE, rate) // gcd(rate, RATE) > 1024
    ):
        raise ValueError("xa_format")
    # Keep every sample position strictly before the source duration.
    length = (frames * RATE + rate - 1) // rate
    sectors = (length + FRAMES - 1) // FRAMES
    if not 1 <= sectors <= MAX_SECTORS:
        raise ValueError("xa_duration")
    return {
        "rate": rate,
        "channels": channels,
        "frames": frames,
        "converted": length,
        "count": sectors,
        "sha256": digest,
    }, pcm


def _adapt(path, expected, count):
    from .voice_wav import pcm16

    info, pcm = adapted_source(path, expected)
    try:
        raw = pcm16(pcm, info["rate"], info["channels"], RATE, 2, max_frames=count*FRAMES)
    except ValueError as error:
        raise ValueError("xa_" + str(error)) from error
    return raw.ljust(count * FRAMES * 4, bytes(1))


def _master(path, expected, count):
    plain_path(path)
    raw = read_stable_bytes(path, limit=FRAMES * count * 4 + 65536)
    if hash_bytes(raw) != expected:
        raise ValueError("Master hash changed")
    try:
        with wave.open(io.BytesIO(raw)) as data:
            if (
                data.getnchannels(),
                data.getsampwidth(),
                data.getframerate(),
                data.getnframes(),
            ) != (2, 2, RATE, count * FRAMES):
                raise ValueError("Expected exact allocation as 37800 Hz stereo PCM16")
            pcm = data.readframes(count * FRAMES)
    except (wave.Error, EOFError) as error:
        raise ValueError("Invalid WAV master") from error
    if len(pcm) != count * FRAMES * 4:
        raise ValueError("Incomplete WAV master")
    return pcm


def _sector(track, lba):
    track.seek(track.end + lba * RAW)
    return track.read(RAW)


def _encode(track, streams, operations, resolve, codec):
    edits = {}
    occupied = set()
    for op in operations:
        if (
            not isinstance(op, dict)
            or type(op.get("adapt", False)) is not bool
            or set(op) - {"adapt"}
            != {
                "stream",
                "first",
                "count",
                "wav",
                "sha256",
            }
        ):
            raise ValueError("Invalid operation fields")
        key, start, count, filename = op["stream"], op["first"], op["count"], op["wav"]
        if (
            not isinstance(key, str)
            or key not in streams
            or type(start) is not int
            or type(count) is not int
            or not isinstance(filename, str)
            or not filename.lower().endswith(".wav")
            or any(c in filename for c in "/\\:")
            or Path(filename).name != filename
        ):
            raise ValueError("Invalid XA operation")
        group = streams[key]
        lbas = group["lbas"]
        if (
            start < 0
            or count <= 0
            or start + count > len(lbas)
            or len(occupied) + count > MAX_SECTORS
            or any(start <= end < start + count - 1 for end in group["ends"])
        ):
            raise ValueError("XA allocation outside one stream interval")
        dest = lbas[start : start + count]
        if occupied.intersection(dest):
            raise ValueError("Overlapping XA edits")
        occupied.update(dest)
        prepare = _adapt if op.get("adapt") else _master
        pcm = prepare(resolve(filename), op["sha256"], count)
        selected = edits.setdefault(key, {})
        for i in range(count):
            selected[start + i] = pcm[i * FRAMES * 4 : (i + 1) * FRAMES * 4]

    patches = {}
    for key, selected in edits.items():
        original_state = state = codec.History()
        last = max(selected)
        for i, lba in enumerate(streams[key]["lbas"]):
            if i > last and state == original_state:
                break
            original = _sector(track, lba)
            aligned = state == original_state
            baseline, original_state = codec.decode_sector(original, original_state)
            if i not in selected:
                if aligned:
                    state = original_state
                    continue
                actual, state = codec.decode_sector(original, state)
                if actual != baseline:
                    raise ValueError(
                        "Edit changes decoded audio outside its allocation"
                    )
                continue
            if any(original[2348:]) and int.from_bytes(
                original[2348:], "little"
            ) != codec.form2_edc(original):
                raise ValueError("Invalid source EDC")
            edited, encoded = codec.replace_sector_audio(original, selected[i], state)
            _, state = codec.decode_sector(edited, state)
            if (
                encoded != state
                or edited[:24] != original[:24]
                or edited[2328:2348] != original[2328:2348]
                or int.from_bytes(edited[2348:], "little")
                != (codec.form2_edc(edited) if any(original[2348:]) else 0)
            ):
                raise ValueError("XA round trip failed")
            if edited != original:
                patches[lba] = edited
    if not patches:
        raise ValueError("No changed sectors")
    return patches


def _archive(track, profile, patches):
    records = []
    digest = hashlib.sha256()
    payload = bytearray()
    position = 0
    size = track.size - track.end
    for lba, new in sorted(patches.items()):
        offset = lba * RAW
        track.seek(track.end + position)
        while position < offset:
            block = track.read(min(offset - position, 1024 * 1024))
            digest.update(block)
            position += len(block)
        old = track.read(RAW)
        digest.update(new)
        position = offset + RAW
        records.append(
            {
                "lba": lba,
                "original_sector_sha256": hash_bytes(old),
                "output_sector_sha256": hash_bytes(new),
                "edc": new[2348:].hex(),
            }
        )
        payload.extend(new[24:2328])
    while position < size:
        block = track.read(min(size - position, 1024 * 1024))
        digest.update(block)
        position += len(block)
    manifest = {
        "schema": "dash2-xa-sectorpatch-v1",
        "source_track1_sha256": profile["hashes"][0],
        "output_track1_sha256": digest.hexdigest(),
        "sector_count": len(records),
        "data_track_sectors": size // RAW,
        "payload_name": "xa_payloads.bin",
        "records": records,
    }
    buf = io.BytesIO()
    from said.core.render_mark import archive_comment

    with zipfile.ZipFile(buf, "w") as archive:
        digests = {}
        for name, content in (
            ("xa_payloads.bin", payload),
            ("manifest.json", json.dumps(manifest).encode()),
        ):
            archive.writestr(
                zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED
            )
            digests[name] = hash_bytes(content)
        archive.comment = archive_comment({"workflow": "xa-sector-patch", "sectors": len(records),
                                           "frames_per_sector": FRAMES}, digests)
    with zipfile.ZipFile(buf) as archive:
        if (
            archive.read("xa_payloads.bin") != payload
            or json.loads(archive.read("manifest.json")) != manifest
        ):
            raise ValueError("Invalid sector archive")
    return buf.getvalue(), manifest


def run(args):
    cue = args.cue
    if not args.plan and (args.out or args.studio):
        raise ValueError("Use --plan to create a patch")
    with open_cue(cue) as (track, profile):
        streams = _streams(track, profile)
        if not args.plan:
            return {
                "schema": "said.dash2.streams.v1",
                "profile": PROFILE,
                "source_track1_sha256": profile["hashes"][0],
                "frames_per_sector": FRAMES,
                "sample_rate": RATE,
                "streams": [
                    {
                        "stream": name,
                        "file": group["file"],
                        "channel": group["channel"],
                        "sectors": len(group["lbas"]),
                        "first_lba": group["lbas"][0],
                        "last_lba": group["lbas"][-1],
                        "end_sectors": group["ends"],
                        "table_slot": SLOTS.get("XA/" + name.split(":")[0])
                        if profile["hashes"][0] == STOCK
                        else None,
                        "activity_candidates": _regions(track, group),
                    }
                    for name, group in sorted(streams.items())
                ],
            }
        if not args.studio or not args.out or args.out.suffix.lower() != ".d2xp":
            raise ValueError("Supply --studio and a new --out file ending in .d2xp")
        out = args.out.parent.resolve(strict=True) / args.out.name
        if out.is_relative_to(cue.parent.resolve()) or out.exists() or out.is_symlink():
            raise ValueError("Choose a new file outside the source disc directory")
        plain_path(args.plan)
        plan = decode(read_stable_bytes(args.plan, limit=1024 * 1024).decode("utf8"))
        if (
            not isinstance(plan, dict)
            or set(plan) != {"schema", "source_track1_sha256", "operations"}
            or plan["schema"] != "said.dash2.plan.v1"
            or plan["source_track1_sha256"] != profile["hashes"][0]
            or not isinstance(plan["operations"], list)
            or not 1 <= len(plan["operations"]) <= 256
        ):
            raise ValueError("Expected a matching DASH2 plan")
        patches = _encode(
            track,
            streams,
            plan["operations"],
            args.plan.parent.joinpath,
            _codec(args.studio),
        )
        data, manifest = _archive(track, profile, patches)
    return publish(out, data, manifest)


def publish(out, data, manifest):
    stage = out.with_name(uuid.uuid4().hex + ".pending")
    with stage.open("xb") as target:
        target.write(data)
    if read_stable_bytes(stage, limit=len(data)) != data:
        raise ValueError("D2XP write verification failed")
    rename_exclusive(stage, out)
    return {
        "schema": "said.dash2.patch.v1",
        "sectors": manifest["sector_count"],
        "sha256": hash_bytes(data),
        "output_track1_sha256": manifest["output_track1_sha256"],
        "runtime": "unverified",
    }
