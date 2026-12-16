"""Read-only inventory of members in id-style .resources containers; standard library only.

Layout: a 12 byte header (magic, table offset, table length; big-endian), a table of entries (big-endian count, then
per entry a little-endian name length, the name, a big-endian data offset and data length) and uncompressed data."""
import os
import struct

from said.game.zip_assets import MAX_TEXT, _asset_id, _ext, _safe

MAGIC = 0xD000000D
HEAD = struct.pack(">I", MAGIC)
AUDIO = {".idwav", ".wav", ".ogg", ".mp3"}
TEXT = {".lang", ".pda", ".txt", ".def", ".script", ".sndshd", ".cfg", ".json", ".xml", ".csv"}
UNPLAYABLE = {".idwav"}
MAX_TABLE = 64 * 1024 * 1024
MAX_COUNT = 500000
MAX_NAME = 1024


def claims(path, head):
    return path.lower().endswith(".resources") and head[:4] == HEAD


def _table(stream, size):
    """The (name, offset, length) rows of one container; raises ValueError when the layout is not consistent."""
    head = stream.read(12)
    if len(head) < 12:
        raise ValueError("container is too short")
    magic, offset, length = struct.unpack(">III", head)
    if magic != MAGIC or length > MAX_TABLE or length < 4 or offset < 12 or offset + length > size:
        raise ValueError("bad container header")
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("table is truncated")
    count = struct.unpack_from(">I", data, 0)[0]
    if count > MAX_COUNT:
        raise ValueError("too many entries")
    rows, pos = [], 4
    for _ in range(count):
        if pos + 4 > length:
            raise ValueError("table is truncated")
        size_name = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if size_name > MAX_NAME or pos + size_name + 8 > length:
            raise ValueError("bad entry name")
        name = data[pos:pos + size_name].decode("latin-1")
        pos += size_name
        start, count_bytes = struct.unpack_from(">II", data, pos)
        pos += 8
        if start + count_bytes > size:
            raise ValueError("entry data outside the container")
        rows.append((name, start, count_bytes))
    if pos != length:
        raise ValueError("table does not match its length")
    return rows


def _member(base, record, limit):
    member = record["member"]
    if not _safe(member):
        raise ValueError("Unsafe member name")
    path = base / record["container"]
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as stream:
            rows = _table(stream, size)
            for name, start, length in rows:
                if name == member:
                    if length > limit:
                        raise ValueError("Member is too large")
                    stream.seek(start)
                    data = stream.read(length)
                    if len(data) != length:
                        raise ValueError("Member is not readable")
                    return data
    except (OSError, struct.error) as error:
        raise ValueError("Member is not readable") from error
    raise ValueError("Member is not in the container")


def _decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def read_audio(base, record, max_bytes):
    """The member bytes and file name of one scanned audio record; refuses unplayable types and oversize members."""
    ext = _ext(record["member"])
    if ext not in AUDIO:
        raise ValueError("Unsafe or non-audio member")
    if ext in UNPLAYABLE:
        raise ValueError("Audio export is not available for this adapter")
    return _member(base, record, max_bytes), record["name"]


def read_text(base, record):
    """The decoded text of one scanned text member."""
    if _ext(record["member"]) not in TEXT:
        raise ValueError("Not a text member")
    return _decode(_member(base, record, MAX_TEXT))


def scan(base, containers, kinds, want=None):
    records, texts, unreadable = [], {}, 0
    for container in containers:
        try:
            path = base / container
            with open(path, "rb") as stream:
                found = _table(stream, os.path.getsize(path))
                rows = []
                for name, start, length in found:
                    ext = _ext(name)
                    kind = "audio" if ext in AUDIO else "text" if ext in TEXT else None
                    if kind is None or kind not in kinds:
                        continue
                    if not _safe(name) or (kind == "text" and length > MAX_TEXT):
                        unreadable += 1
                        continue
                    asset_id = _asset_id(container, name)
                    if want is not None and asset_id != want:
                        continue
                    row = {"id": asset_id, "adapter": "idresources", "container": container, "member": name,
                           "kind": kind, "name": name.rsplit("/", 1)[-1], "bytes": length}
                    if kind == "audio":
                        row["playable"] = ext not in UNPLAYABLE
                    rows.append(row)
                    if kind == "text" and want is not None:
                        stream.seek(start)
                        texts[asset_id] = _decode(stream.read(length))
        except (OSError, ValueError, struct.error):
            unreadable += 1
            continue
        records.extend(rows)
        if want is not None and rows:
            break
    return records, texts, unreadable
