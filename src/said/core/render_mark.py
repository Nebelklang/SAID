"""Compact, deterministic render receipts. A checksum is not an authenticity signature."""
import hashlib
import json
import math
import re
import zlib

from said import __version__

SCHEMA = "said.render.v1"
MAX_RAW = 32768
MAX_PACKED = 16384
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,62}")
_ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,127}")
_BLOCK = re.compile(r"(?:^|_)(?:path|folder|directory|name|email|address|prompt|script|user|text|speaker|secret|password|token|key|filename|author|lyrics)(?:_|$)", re.I)


_ENGINES = frozenset({"dots", "omnivoice", "voxcpm", "fish-drama3-native", "seedvc", "rvc"})
_VERSION = re.compile(r"(?:v?\d{1,5}(?:\.\d{1,5}){0,3}|[0-9a-f]{7,64})")
_PRECISION = re.compile(r"(?:[bB]?float(?:16|32)|[qQ][2-8](?:_[0-9KMST_]{1,6})?|int8)")


def engine_ids(values):
    """Only known technical IDs from routed entries. Never infer engines from preferences."""
    return sorted({v for v in values if isinstance(v, str) and v in _ENGINES})


def engine_revisions(records):
    # Bound embedded data even for a feature with many distinct models.
    valid = set()
    for row in records if isinstance(records, (list, tuple)) else ():
        if not isinstance(row, dict) or not engine_ids([row.get("engine")]):
            continue
        pins = {k: row[k] for k in ("sha256", "weights_digest")
                if isinstance(row.get(k), str) and re.fullmatch("[0-9a-f]{64}", row[k])}
        if not pins:
            continue
        item = {"engine": row["engine"], **pins}
        for field, regex in (("revision", _VERSION), ("precision", _PRECISION)):
            if isinstance(row.get(field), str) and regex.fullmatch(row[field]):
                item[field] = row[field]
        valid.add(tuple(sorted(item.items())))
    found = sorted(valid)
    return {"model_revisions": [dict(row) for row in found[:32]],
            "additional_revisions": max(0, len(found) - 32)}


def _check(value, depth=0):
    if depth > 6:
        raise ValueError("invalid_mark")
    if type(value) is dict and len(value) <= 128:
        for key, item in value.items():
            if not isinstance(key, str) or not _KEY.fullmatch(key) or _BLOCK.search(key):
                raise ValueError("invalid_mark")
            _check(item, depth + 1)
    elif type(value) in (list, tuple) and len(value) <= 256:
        for item in value:
            _check(item, depth + 1)
    elif value is None or type(value) is bool:
        return
    elif type(value) in (float, int) and abs(value) <= 2**53 and math.isfinite(value):
        return
    elif not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("invalid_mark")


def _validate(doc):
    if (type(doc) is not dict or set(doc) != {"schema", "kind", "said_version", "content_sha256", "settings"}
            or doc["schema"] != SCHEMA or type(doc["settings"]) is not dict
            or not isinstance(doc["kind"], str) or not isinstance(doc["said_version"], str)
            or not isinstance(doc["content_sha256"], str)
            or not re.fullmatch("[0-9a-f]{64}", doc["content_sha256"])):
        raise ValueError("invalid_mark")
    settings = doc["settings"]
    if (not isinstance(settings.get("workflow"), str)
            or type(settings.get("workflow_version")) is not int or settings["workflow_version"] < 1
            or not isinstance(settings.get("models"), list)
            or any(not isinstance(model, str) for model in settings["models"])):
        raise ValueError("invalid_mark")
    _check(doc)
    return doc


def make_record(settings: dict, content_sha256: str, kind: str) -> tuple[bytes, bytes]:
    """Accept curated technical fields only, never raw project or environment dictionaries."""
    if type(settings) is not dict:
        raise ValueError("invalid_mark")
    settings = {"workflow": kind, "workflow_version": 1, "models": [], **settings}
    doc = _validate(dict(schema=SCHEMA, said_version=__version__, kind=kind,
                         settings=settings, content_sha256=content_sha256))
    raw = json.dumps(doc, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("ascii")
    packed = zlib.compress(raw, 9)
    if len(raw) > MAX_RAW or len(packed) > MAX_PACKED:
        raise ValueError("invalid_mark")
    return hashlib.sha256(raw).digest()[:12], packed


def verify_record(token: bytes, packed: bytes) -> dict:
    if len(token) != 12 or not 1 <= len(packed) <= MAX_PACKED:
        raise ValueError("invalid_mark")
    try:
        reader = zlib.decompressobj()
        raw = reader.decompress(packed, MAX_RAW + 1)
        if (not reader.eof or reader.unused_data or len(raw) > MAX_RAW
                or hashlib.sha256(raw).digest()[:12] != token):
            raise ValueError("invalid_mark")
        return _validate(json.loads(raw.decode("ascii")))
    except (ValueError, RecursionError, zlib.error, OverflowError) as error:
        raise ValueError("invalid_mark") from error


def _archive_digest(members):
    # The receipt binds every entry, including its name, without listing private names.
    rows = json.dumps(sorted(members.items()), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(rows).hexdigest()


def archive_comment(settings, hashes):
    import base64

    token, packed = make_record(settings, _archive_digest(hashes), "mod")
    return b"SAID1:" + base64.b64encode(token + packed)


def read_archive(archive, *, member_sha256=None):
    import base64

    if not archive.comment.startswith(b"SAID1:"):
        raise ValueError("unmarked")
    payload = base64.b64decode(archive.comment[6:], validate=True)
    record = verify_record(payload[:12], payload[12:])
    if record["kind"] != "mod" or sum(i.file_size for i in archive.infolist()) > 2**31:
        raise ValueError("invalid_archive")
    hashes = {}
    for info in archive.infolist():
        if info.filename in hashes:
            raise ValueError("duplicate_member")
        with archive.open(info) as member:
            hashes[info.filename] = hashlib.file_digest(member, "sha256").hexdigest()
    if record["content_sha256"] != _archive_digest(hashes):
        raise ValueError("changed_members")
    if member_sha256 is not None:
        match = "file" if member_sha256 in hashes.values() else None
        slots = record["settings"].get("slots", [])
        if not match and record["settings"]["workflow"] == "mod-port" and isinstance(slots, list):
            for slot in slots[:3]:
                if not isinstance(slot, dict) or slot.get("slot_sha256") != member_sha256:
                    continue
                bank = next((name for name, value in hashes.items() if value == slot.get("file_sha256")), None)
                start, size = slot.get("offset"), slot.get("size")
                if (bank is None or type(start) is not int or type(size) is not int or start < 0
                        or not 0 < size <= 64 << 20 or start + size > archive.getinfo(bank).file_size):
                    continue
                with archive.open(bank) as stream:
                    stream.seek(start)
                    if hashlib.sha256(stream.read(size)).hexdigest() == member_sha256:
                        match = "slot"
                        break
        if not match:
            raise ValueError("unmatched_file")
        record = {**record, "matched_sha256": member_sha256, "matched_as": match}
    return {**record, "signal": "archive_only"}


def read_export(path, *, package=None):
    """Read an export offline. A container tag alone cannot verify the decoded stream."""
    import base64
    from pathlib import Path
    import subprocess
    import zipfile

    source = Path(path)
    with source.open("rb") as stream:
        if package is not None:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            with zipfile.ZipFile(package) as archive:
                return read_archive(archive, member_sha256=digest)
        header = stream.read(12)
        if header.startswith(b"PK"):
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                return read_archive(archive)
        if header.startswith((b"RIFF", b"\x89PNG")):
            stream.seek(0)
            if source.stat().st_size > 128 << 20:
                raise ValueError("file_too_large")
            if header.startswith(b"RIFF"):
                from .wav_mark import read_wav
                return read_wav(stream.read())
            from .png_mark import read_png
            return read_png(stream.read())
    if header[4:8] == b"ftyp" or header.startswith(b"\x1aE\xdf\xa3"):
        kind = "mp4" if header[4:8] == b"ftyp" else "mkv"
        tags = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file",
             "-f", "mov" if kind == "mp4" else "matroska", "-show_entries",
             "format_tags=SAID_TOKEN,SAID_RECORD", "-of", "json", str(source.resolve(strict=True))],
            capture_output=True, check=True, timeout=30)
        fields = {k.upper(): v for k, v in json.loads(tags.stdout)["format"].get("tags", {}).items()}
        record = verify_record(bytes.fromhex(fields["SAID_TOKEN"]),
                               base64.b64decode(fields["SAID_RECORD"], validate=True))
        if record["kind"] != kind:
            raise ValueError("invalid_container")
        return {**record, "signal": "container_only", "stream_rechecked": False}
    raise ValueError("unsupported_export")


def main():
    import argparse
    import subprocess
    import zipfile

    parser = argparse.ArgumentParser(description="Read a SAID render record locally.")
    parser.add_argument("export")
    try:
        parser.add_argument("--package", help="Match a game file against its original SAID ZIP or PK3")
        parser.add_argument("--visual", action="store_true", help="Read texture pixels or the H.264 stream without container tags")
        args = parser.parse_args()
        if args.visual:
            if args.package:
                parser.error("--visual requires a single asset")
            from .visual_mark import read_texture, read_video
            from pathlib import Path
            with Path(args.export).open("rb") as stream:
                head = stream.read(12)
            if head.startswith((b"\x89PNG", b"\xff\xd8", b"DDS ", b"RIFF")):
                result = read_texture(args.export)
            else:
                result = read_video(args.export)
        else:
            result = read_export(args.export, package=args.package)
    except (OSError, ImportError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile):
        parser.exit(1, "Could not verify a SAID record. Check the file, format and optional reader dependencies.\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
