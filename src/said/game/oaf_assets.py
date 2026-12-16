"""Read-only inventory of string tables in .oaf archives; standard library only.

Archive: a 24 byte little-endian header (magic, version, flags, position of the name list, entry count), then per
entry a hash, a position and a size, then the uncompressed data; the name list at the end holds one NUL-terminated
path per entry in the same order. String table member (.std): version, count, per entry an identifier, two lengths
and the position of its NUL-terminated UTF-8 text. Only these string tables are listed; sound members are not."""
import os
import struct

from said.game.zip_assets import MAX_TEXT, _asset_id, _ext, _safe

MAGIC = b"OAF!"
HEADER = struct.Struct("<4sIIQI")
ENTRY = struct.Struct("<IQQ")
STD_ENTRY = struct.Struct("<IQQQQ")
TEXT = {".std"}
MAX_COUNT = 500000
MAX_NAMES = 64 * 1024 * 1024
MAX_STRINGS = 200000
COUNTS_UNREAD = True  # scan() adds the members it does not read (sound, images, scripts) to the unread rows


def claims(path, head):
    return path.lower().endswith(".oaf") and head[:4] == MAGIC


def _table(stream, size):
    """The (member, position, length) rows of one archive; raises ValueError when the layout is not consistent."""
    head = stream.read(HEADER.size)
    if len(head) < HEADER.size:
        raise ValueError("archive is too short")
    magic, _, _, names_at, count = HEADER.unpack(head)
    end = HEADER.size + count * ENTRY.size
    if magic != MAGIC or count > MAX_COUNT or not end <= names_at <= size or size - names_at > MAX_NAMES:
        raise ValueError("bad archive header")
    table = stream.read(count * ENTRY.size)
    if len(table) != count * ENTRY.size:
        raise ValueError("entry table is truncated")
    stream.seek(names_at)
    names = stream.read(size - names_at).split(b"\0")
    if len(names) < count:
        raise ValueError("name list is shorter than the entry table")
    rows = []
    for index in range(count):
        _, start, length = ENTRY.unpack_from(table, index * ENTRY.size)
        if start < end or start + length > names_at:
            raise ValueError("entry data outside the archive")
        rows.append((names[index].decode("latin-1").replace("\\", "/"), start, length))
    return rows


def strings(data):
    """`(identifier, text)` pairs of one .std member; raises ValueError when the bytes do not fit the layout."""
    if len(data) < 10:
        raise ValueError("string table is too short")
    count = struct.unpack_from("<I", data, 6)[0]
    if count > MAX_STRINGS or 10 + count * STD_ENTRY.size > len(data):
        raise ValueError("bad string table header")
    out = []
    for index in range(count):
        ident, _, size, start, _ = STD_ENTRY.unpack_from(data, 10 + index * STD_ENTRY.size)
        if start + size > len(data):
            raise ValueError("string outside the table")
        out.append((str(ident), data[start:start + size].split(b"\0", 1)[0].decode("utf-8", errors="replace")))
    return out


def as_text(data):
    """The table as `identifier<TAB>text` lines; line breaks and tabs inside a text become spaces."""
    return "\n".join(ident + "\t" + " ".join(text.replace("\t", " ").split()) for ident, text in strings(data))


def _member(base, record, limit):
    member = record["member"]
    if not _safe(member):
        raise ValueError("Unsafe member name")
    path = base / record["container"]
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as stream:
            for name, start, length in _table(stream, size):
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


def read_text(base, record):
    """The decoded strings of one scanned .std member as identifier<TAB>text lines."""
    if _ext(record["member"]) not in TEXT:
        raise ValueError("Not a text member")
    return as_text(_member(base, record, MAX_TEXT))


def scan(base, containers, kinds, want=None, unread=None):
    records, texts, unreadable = [], {}, 0
    for container in containers:
        rows, tally = [], {}
        try:
            path = base / container
            with open(path, "rb") as stream:
                for name, start, length in _table(stream, os.path.getsize(path)):
                    if _ext(name) not in TEXT:
                        row = tally.setdefault(_ext(name) or ".oaf", [0, 0])
                        row[0] += 1
                        row[1] += length
                        continue
                    if "text" not in kinds:
                        continue
                    if not _safe(name) or length > MAX_TEXT:
                        unreadable += 1
                        continue
                    asset_id = _asset_id(container, name)
                    if want is not None and asset_id != want:
                        continue
                    stem = container.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    # The language of a string archive is in the archive name, not in the member path.
                    rows.append({"id": asset_id, "adapter": "oaf", "container": container, "member": name,
                                 "kind": "text", "name": name.rsplit("/", 1)[-1], "bytes": length,
                                 "table_name": stem + "/" + name})
                    if want is not None:
                        stream.seek(start)
                        texts[asset_id] = as_text(stream.read(length))
        except (OSError, ValueError, struct.error):
            unreadable += 1
            continue
        records.extend(rows)
        if unread is not None and want is None:
            for ext, row in tally.items():
                total = unread.setdefault(ext, [0, 0])
                total[0] += row[0]
                total[1] += row[1]
        if want is not None and rows:
            break
    return records, texts, unreadable
