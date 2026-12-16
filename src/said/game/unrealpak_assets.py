"""Read-only inventory of audio and text members in Unreal .pak packages (versions 1 to 9 and 11); standard library only.

Footer: magic 0x5A6F12E1, version, index offset and size, SHA-1, and from version 8 a table of compression names.
Index (legacy form): mount point, entry count, then per entry a name and a record. Version 11 requires both full
and path-hash indexes. Version 10, encrypted indexes, encrypted members and compression other than zlib are counted as unreadable."""
import hashlib
import os
import struct
import threading
import zlib

from said.game import locres_text
from said.game.loose_assets import AUDIO, TEXT, UNPLAYABLE, _safe
from said.game.zip_assets import MAX_TEXT, _asset_id, _ext

MAGIC = struct.pack("<I", 0x5A6F12E1)
TAIL = 400
MAX_INDEX = 256 * 1024 * 1024
MAX_COUNT = 500000
MAX_NAME = 4096
MAX_BLOCKS = 1 << 20
NAME_WIDTH = 32
HIDDEN = {".uasset", ".uexp", ".ubulk", ".umap"}
PLAIN_TOP = "Engine/"
COUNTS_UNREAD = True
_INDEX = {"key": None, "footer": None, "members": None}  # the index of the package read last, so that reading many
_INDEX_LOCK = threading.Lock()                           # members of one package parses its index once


class NotPak(ValueError):
    """The file has no Unreal footer."""


def claims(path, head):
    """Files named .pak that are not zip archives or id-style PACK files (those have their own readers)."""
    return path.lower().endswith(".pak") and head[:2] != b"PK" and head[:4] != b"PACK"


def _footer(stream, size):
    count = min(size, TAIL)
    stream.seek(size - count)
    tail = stream.read(count)
    at = tail.rfind(MAGIC)
    while at >= 0:
        found = _footer_at(tail, at, size)
        if found:
            return found
        at = tail.rfind(MAGIC, 0, at)
    raise NotPak("no Unreal footer")


def _footer_at(tail, at, size):
    base = at + 4
    if base + 4 + 16 + 20 > len(tail):
        return None
    version, offset, length = struct.unpack_from("<IQQ", tail, base)
    if not 1 <= version <= 12:
        return None
    rest = len(tail) - (base + 4 + 16 + 20)
    names = []
    frozen_flag = version == 9 and rest == 161
    if frozen_flag:
        if tail[base + 40] != 0:
            raise ValueError("Frozen PAK index is not supported")
        rest -= 1
    if version >= 8:
        if rest not in (4 * NAME_WIDTH, 5 * NAME_WIDTH):
            return None
        first = base + 4 + 16 + 20 + int(frozen_flag)
        names = [tail[first + position * NAME_WIDTH:first + (position + 1) * NAME_WIDTH].split(b"\0", 1)[0].decode("latin-1")
                 for position in range(rest // NAME_WIDTH)]
    elif rest:
        return None
    encrypted = False
    if version >= 4:
        if at < 1:
            return None
        encrypted = tail[at - 1] != 0
    prefix = 17 if version >= 7 else 1 if version >= 4 else 0
    return {"version": version, "offset": offset, "length": length, "names": names, "encrypted": encrypted,
            "footer_start": size - len(tail) + at - prefix, "frozen_flag": frozen_flag,
            "index_sha1": tail[base + 20:base + 40], "footer_bytes": tail[at - prefix:]}


def _fstring(data, pos, end):
    if pos + 4 > end:
        raise ValueError("string is truncated")
    count = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    if count == 0:
        return "", pos
    width = 1 if count > 0 else 2
    count = abs(count)
    if count > MAX_NAME or pos + count * width > end:
        raise ValueError("bad string length")
    raw = data[pos:pos + count * width]
    pos += count * width
    text = raw.decode("latin-1") if width == 1 else raw.decode("utf-16-le", errors="replace")
    return text.rstrip("\0"), pos


def _record(data, pos, end, version, method_bytes):
    """One entry record; returns (fields, next position). `span` is its serialized size."""
    start = pos
    fixed = 24 + method_bytes + (8 if version == 1 else 0) + 20
    if pos + fixed > end:
        raise ValueError("record is truncated")
    offset, size, usize = struct.unpack_from("<QQQ", data, pos)
    method = struct.unpack_from("<I", data, pos + 24)[0] if method_bytes == 4 else data[pos + 24]
    digest = data[pos + fixed - 20:pos + fixed]
    pos += fixed
    blocks = []
    if method:
        if pos + 4 > end:
            raise ValueError("record is truncated")
        count = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if count > MAX_BLOCKS or pos + 16 * count > end:
            raise ValueError("bad block table")
        blocks = [struct.unpack_from("<QQ", data, pos + 16 * number) for number in range(count)]
        pos += 16 * count
    encrypted = False
    if version >= 3:
        if pos + 5 > end:
            raise ValueError("record is truncated")
        encrypted = data[pos] != 0
        pos += 5
    return {"offset": offset, "size": size, "usize": usize, "method": method, "blocks": blocks,
            "encrypted": encrypted, "span": pos - start, "sha1": digest}, pos


def _entries(data, version, method_bytes):
    end = len(data)
    mount, pos = _fstring(data, 0, end)
    if pos + 4 > end:
        raise ValueError("index is truncated")
    count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    if count > MAX_COUNT:
        raise ValueError("too many entries")
    prefix = [part for part in mount.replace("\\", "/").split("/") if part not in ("", ".", "..")]
    rows = []
    for _ in range(count):
        name, pos = _fstring(data, pos, end)
        record, pos = _record(data, pos, end, version, method_bytes)
        rows.append(("/".join(prefix + [name]) if prefix else name, name, record))
    if pos != end and version >= 8:
        raise ValueError("index does not end where the footer says")
    return rows


def _load(stream, size):
    """(footer, rows) with rows of (member, raw name, record); raises ValueError, NotPak when there is no footer."""
    footer = _footer(stream, size)
    version = footer["version"]
    if version in (10, 12):
        raise ValueError("Unsupported PAK index version")
    if footer["encrypted"]:
        raise ValueError("index is encrypted")
    offset, length = footer["offset"], footer["length"]
    if length < 8 or length > MAX_INDEX or offset + length > size:
        raise ValueError("index lies outside the file")
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("index is truncated")
    footer["mount"] = _fstring(data, 0, len(data))[0]
    footer["valid_index"] = hashlib.sha1(data).digest() == footer["index_sha1"]
    binding = hashlib.sha256(data)
    binding.update(footer["footer_bytes"])
    if version == 11:
        from said.game import unreal_index
        return footer, unreal_index.read(stream, footer, data, binding, MAX_INDEX, MAX_COUNT), 4
    footer["index_pin"] = binding.hexdigest()
    widths = (1, 4) if version == 8 and len(footer["names"]) == 4 else (4,)
    error = None
    for width in widths:
        try:
            return footer, _entries(data, version, width), width
        except (ValueError, struct.error) as caught:
            error = caught
    raise ValueError("index is not readable") from error


def _is_zlib(footer, method):
    if method == 0:
        return True
    if footer["version"] < 8:
        return method == 1
    names = footer["names"]
    return 1 <= method <= len(names) and names[method - 1].lower() == "zlib"


def _local_digest(stream, footer, record, width):
    stream.seek(record["offset"])
    header = stream.read(record["span"])
    found, _ = _record(header, 0, len(header), footer["version"], width)
    expected = record if record["sha1"] is not None else {**record, "sha1": found["sha1"]}
    if found["offset"] not in (0, record["offset"]) or {**found, "offset": record["offset"]} != expected:
        raise ValueError("Unreal member header differs from index")
    return found["sha1"]


def _data(stream, size, footer, record, limit):
    """The uncompressed bytes of one entry; raises ValueError when it cannot be read within `limit`."""
    if record["encrypted"]:
        raise ValueError("Member is encrypted")
    if not _is_zlib(footer, record["method"]):
        raise ValueError("Member uses an unsupported compression")
    if record["usize"] > limit:
        raise ValueError("Member is too large")
    digest = _local_digest(stream, footer, record, 4) if footer["version"] == 11 else None
    start = record["offset"] + record["span"]
    if not record["method"]:
        if record["size"] != record["usize"] or start + record["size"] > size:
            raise ValueError("Member is not readable")
        stream.seek(start)
        data = stream.read(record["size"])
        if len(data) != record["size"] or (digest and hashlib.sha1(data).digest() != digest):
            raise ValueError("Member is not readable")
        return data
    base = record["offset"] if footer["version"] >= 5 else 0
    out = bytearray()
    checksum = hashlib.sha1() if digest else None
    for first, last in record["blocks"]:
        first, last = base + first, base + last
        if first > last or last > size or last - first > limit * 2 + 65536:
            raise ValueError("Member block is outside the file")
        stream.seek(first)
        chunk = stream.read(last - first)
        if len(chunk) != last - first:
            raise ValueError("Member is not readable")
        if checksum:
            checksum.update(chunk)
        room = record["usize"] - len(out)
        if room <= 0:
            raise ValueError("Excess compression blocks")
        try:
            decoder = zlib.decompressobj()
            out += decoder.decompress(chunk, room + 1)
            if not decoder.eof or decoder.unused_data or len(out) > record["usize"]:
                raise ValueError("Invalid compressed block")
        except zlib.error as error:
            raise ValueError("Member is not readable") from error
    if len(out) != record["usize"] or (checksum and checksum.digest() != digest):
        raise ValueError("Member is not readable")
    return bytes(out)


def _member(base, record, limit):
    member = record["member"]
    if not _safe(member):
        raise ValueError("Unsafe member name")
    path = base / record["container"]
    try:
        info = os.stat(path)
        size, key = info.st_size, (str(path), info.st_size, info.st_mtime_ns)
        with open(path, "rb") as stream:
            with _INDEX_LOCK:
                if _INDEX["key"] != key:
                    footer, rows, _ = _load(stream, size)
                    members = {}
                    for name, _, found in rows:
                        members.setdefault(name, found)
                    _INDEX.update(key=key, footer=footer, members=members)
                footer, found = _INDEX["footer"], _INDEX["members"].get(member)
            if found is not None:
                return _data(stream, size, footer, found, limit)
    except (OSError, struct.error) as error:
        raise ValueError("Member is not readable") from error
    raise ValueError("Member is not in the container")


def _decode(member, data):
    if _ext(member) == ".locres":
        return locres_text.as_text(data)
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
    """The decoded text of one scanned text member (.locres becomes key<TAB>text lines)."""
    if _ext(record["member"]) not in TEXT:
        raise ValueError("Not a text member")
    return _decode(record["member"], _member(base, record, MAX_TEXT))


def scan(base, containers, kinds, want=None, unread=None):
    """Records of audio and text members; `unread` (a dict) collects member extensions that have no reader."""
    records, texts, unreadable = [], {}, 0
    for container in containers:
        rows, found, tally = [], {}, {}
        try:
            path = base / container
            size = os.path.getsize(path)
            with open(path, "rb") as stream:
                footer, entries, _ = _load(stream, size)
                for member, _, record in entries:
                    ext = _ext(member)
                    if ext in HIDDEN:
                        row = tally.setdefault(ext, [0, 0])
                        row[0] += 1
                        row[1] += record["usize"]
                        continue
                    kind = "audio" if ext in AUDIO else "text" if ext in TEXT else None
                    if kind is None or kind not in kinds:
                        continue
                    if kind == "text" and member.startswith(PLAIN_TOP):
                        continue  # editor strings that every Unreal package ships, not game text
                    if not _safe(member) or (kind == "text" and record["usize"] > MAX_TEXT):
                        unreadable += 1
                        continue
                    if record["encrypted"] or not _is_zlib(footer, record["method"]):
                        unreadable += 1
                        continue
                    asset_id = _asset_id(container, member)
                    if want is not None and asset_id != want:
                        continue
                    if kind == "text" and want is not None:
                        try:
                            found[asset_id] = _decode(member, _data(stream, size, footer, record, MAX_TEXT))
                        except ValueError:
                            unreadable += 1
                            continue
                    row = {"id": asset_id, "adapter": "unrealpak", "container": container, "member": member,
                           "kind": kind, "name": member.rsplit("/", 1)[-1], "bytes": record["usize"]}
                    if kind == "audio":
                        row["playable"] = ext not in UNPLAYABLE
                        row["unreal_base"] = footer["index_pin"]
                    rows.append(row)
        except NotPak:
            # No Unreal footer: some other kind of .pak (or a cut-off file); it stays an unread file of this extension.
            if unread is not None and want is None:
                total = unread.setdefault(".pak", [0, 0])
                total[0] += 1
                total[1] += size
            elif unread is None:
                unreadable += 1
            continue
        except (OSError, ValueError, struct.error):
            unreadable += 1
            continue
        records.extend(rows)
        texts.update(found)
        if unread is not None and want is None:
            for ext, row in tally.items():
                total = unread.setdefault(ext, [0, 0])
                total[0] += row[0]
                total[1] += row[1]
        if want is not None and rows:
            break
    return records, texts, unreadable
