"""Make a private PCSX-Redux CUE/PPF view of reviewed XA changes."""

import hashlib
import io
import json
import struct
import uuid
import zipfile

from said.core.jobs import _while_shared, rename_exclusive
from said.core.pack_catalog import plain_path
from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes

from . import dash2
from .disc_psx import RAW, open_cue, paths

HEADER = b"PPF10\x00" + b"SAID XA".ljust(50, b" ")
LIMIT = 16 * 1024 * 1024


def _records(output, offset, payload):
    for first in range(0, len(payload), 255):
        part = payload[first : first + 255]
        output.extend(struct.pack("<IB", offset + first, len(part)))
        output.extend(part)


def _verify(track, ppf, manifest):
    # Reconstruct the patched track as a digest, without keeping a second BIN.
    if not ppf.startswith(HEADER):
        raise ValueError("play_patch")
    digest = hashlib.sha256()
    pos = len(HEADER)
    cursor = 0
    size = track.size - track.end
    while pos < len(ppf):
        if pos + 5 > len(ppf):
            raise ValueError("play_patch")
        offset, length = struct.unpack_from("<IB", ppf, pos)
        pos += 5
        if (
            not length
            or offset < cursor
            or offset + length > size
            or pos + length > len(ppf)
        ):
            raise ValueError("play_patch")
        track.seek(track.end + cursor)
        while cursor < offset:
            chunk = track.read(min(offset - cursor, 1024 * 1024))
            digest.update(chunk)
            cursor += len(chunk)
        digest.update(ppf[pos : pos + length])
        pos += length
        cursor = offset + length
    track.seek(track.end + cursor)
    while cursor < size:
        chunk = track.read(min(size - cursor, 1024 * 1024))
        digest.update(chunk)
        cursor += len(chunk)
    if digest.hexdigest() != manifest["output_track1_sha256"]:
        raise ValueError("play_patch")


def overlay(cue, archive, pin):
    # The digest comes only from the host's own successful save, never a browser request.
    plain_path(archive.parent, directory=True)
    plain_path(archive)
    raw = read_stable_bytes(archive, limit=LIMIT)
    if hash_bytes(raw) != pin:
        raise ValueError("play_patch")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(item.file_size for item in z.infolist()) > LIMIT:
            raise ValueError("play_patch")
        manifest = json.loads(z.read("manifest.json"))
        payload = z.read("xa_payloads.bin")
    with open_cue(cue) as (track, profile):
        records = manifest["records"]
        if (
            manifest["schema"] != "dash2-xa-sectorpatch-v1"
            or manifest["source_track1_sha256"] != profile["hashes"][0]
            or len(records) != manifest["sector_count"]
            or not 1 <= len(records) <= dash2.MAX_SECTORS
            or len(payload) != 2304 * len(records)
        ):
            raise ValueError("play_patch")
        allowed = {
            lba
            for group in dash2._streams(track, profile).values()
            for lba in group["lbas"]
        }
        output = bytearray(HEADER)
        for i, row in enumerate(records):
            lba = row["lba"]
            if lba not in allowed:
                raise ValueError("play_patch")
            original = dash2._sector(track, lba)
            samples = payload[i * 2304 : (i + 1) * 2304]
            edc = bytes.fromhex(row["edc"])
            result = original[:24] + samples + original[2328:2348] + edc
            if (
                len(edc) != 4
                or hash_bytes(original) != row["original_sector_sha256"]
                or hash_bytes(result) != row["output_sector_sha256"]
            ):
                raise ValueError("play_patch")
            _records(output, lba * RAW + 24, samples)
            if edc != original[2348:]:
                _records(output, lba * RAW + 2348, edc)
        _verify(track, output, manifest)
    return bytes(output)


def cue_view(cue, home, ppf=None):
    tracks = paths(cue)
    # The verified profile has a fixed, two-track MODE2/2352 + CDDA layout.
    names = [p.as_posix() for p in tracks]
    if any('"' in n or not n.isprintable() or len(n.encode()) > 480 for n in names):
        raise ValueError("play_patch")
    files = {
        "disc.cue": (
            f'FILE "{names[0]}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
            f'FILE "{names[1]}" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
        ).encode()
    }
    if ppf is not None:
        files["disc.ppf"] = ppf
    folder = home / ("disc-" + hash_bytes(b"".join(files.values()))[:24])

    def check(root):
        plain_path(root, directory=True)
        if {p.name for p in root.iterdir()} != set(files):
            raise ValueError("play_patch")
        for name, data in files.items():
            plain_path(root / name)
            if read_stable_bytes(root / name, limit=len(data)) != data:
                raise ValueError("play_patch")

    if not folder.exists():
        stage = home / (uuid.uuid4().hex + ".pending")
        stage.mkdir()
        for name, data in files.items():
            with (stage / name).open("xb") as f:
                if f.write(data) != len(data):
                    raise ValueError("play_patch")
        check(stage)
        _while_shared(lambda: rename_exclusive(stage, folder), 1.0)
    check(folder)
    return folder / "disc.cue"
