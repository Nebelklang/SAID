"""Read string containers out of XNA/MonoGame `.xnb` content files as `key<TAB>text` lines; standard library only.

Only files whose primary object is a string dictionary (string or int keys), a string list or array, or a single
string are text; textures, sounds, fonts and custom game classes give an empty list. Compressed files (LZX or LZ4)
are unpacked first. All sizes are capped and every inconsistency raises ValueError.
"""
import struct

from said.game import lz4, lzx

MAX_SIZE = 16 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_READERS = 512
MAX_STRING = 1024 * 1024
PREFIX = 8192
LZX_FLAG, LZ4_FLAG = 0x80, 0x40
STRING = "System.String"
INT32 = "System.Int32"


class _Short(ValueError):
    """The bytes end before the structure does."""


class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise _Short("data ends too soon")
        chunk = self.data[self.at:self.at + count]
        self.at += count
        return chunk

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def varint(self):
        value = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
        raise ValueError("7-bit number is too long")

    def string(self):
        size = self.varint()
        if size > MAX_STRING:
            raise ValueError("string too long")
        try:
            return self.take(size).decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("string is not UTF-8") from error


def _header(data, prefix):
    """(payload bytes, declared payload size) of an XNB file; with `prefix` only the start of the payload."""
    if len(data) < 10 or data[:3] != b"XNB" or data[4] not in (3, 4, 5):
        raise ValueError("not an XNB file")
    flags = data[5]
    total = struct.unpack_from("<I", data, 6)[0]
    if total > MAX_SIZE * 2 or (not prefix and total > len(data)) or total < 10:
        raise ValueError("bad XNB size")
    body_end = min(total, len(data))
    if not flags & (LZX_FLAG | LZ4_FLAG):
        return data[10:body_end], body_end - 10
    if flags & LZX_FLAG and flags & LZ4_FLAG:
        raise ValueError("two compression flags")
    if len(data) < 14:
        raise ValueError("truncated XNB header")
    size = struct.unpack_from("<I", data, 10)[0]
    if size > MAX_SIZE:
        raise ValueError("XNB payload too large")
    method = lzx if flags & LZX_FLAG else lz4
    body = data[14:body_end]
    return method.decompress(body, size, PREFIX if prefix else None), size


def _arguments(name):
    """Type names inside the first `[[A, assembly],[B, assembly]]` argument list of a generic reader name."""
    found, depth, start = [], 0, 0
    for position in range(name.find("["), len(name)) if "[" in name else ():
        char = name[position]
        if char == "[":
            depth += 1
            if depth == 2:
                start = position + 1
        elif char == "]":
            if depth == 2:
                inner = name[start:position]
                level, cut = 0, len(inner)
                for place, mark in enumerate(inner):
                    level += (mark == "[") - (mark == "]")
                    if mark == "," and level == 0:
                        cut = place
                        break
                found.append(inner[:cut].strip())
            depth -= 1
            if depth == 0:
                break
    return found


def _kind(name):
    """How the primary object of this reader is laid out, or None when it is not a string container."""
    base = name.split("`", 1)[0].split("[", 1)[0].rsplit(".", 1)[-1]
    args = _arguments(name)
    if base == "StringReader":
        return "string"
    if base == "DictionaryReader" and len(args) == 2 and args[1] == STRING:
        return {STRING: "dict", INT32: "intdict"}.get(args[0])
    if base in ("ListReader", "ArrayReader") and args == [STRING]:
        return "list"
    return None


def _text(reader, names):
    """One string object: a type index (0 is null) followed by the string."""
    index = reader.varint()
    if index == 0:
        return ""
    if index > len(names) or _kind(names[index - 1]) != "string":
        raise ValueError("expected a string object")
    return reader.string()


def _primary(payload):
    """(reader, names, kind) positioned at the primary object; kind is None for anything but a string container."""
    reader = _Reader(payload)
    count = reader.varint()
    if count > MAX_READERS:
        raise ValueError("too many type readers")
    names = []
    for _ in range(count):
        names.append(reader.string())
        reader.i32()
    reader.varint()  # shared resources
    index = reader.varint()
    if index == 0:
        return reader, names, None
    if index > len(names):
        raise ValueError("unknown primary type reader")
    return reader, names, _kind(names[index - 1])


def _objects(reader, names, kind):
    if kind == "string":
        return [("", reader.string())]
    total = reader.u32()
    if total > MAX_ENTRIES or total > len(reader.data) - reader.at:
        raise ValueError("implausible entry count")
    out = []
    for position in range(total):
        if kind == "list":
            key = str(position)
        elif kind == "intdict":
            key = str(reader.i32())
        else:
            key = _text(reader, names)
        out.append((key, _text(reader, names)))
    return out


def is_text(head):
    """Whether the start of an XNB file (some KiB are enough) holds a string container; unclear starts count as text."""
    try:
        payload, _ = _header(head, True)
        return _primary(payload)[2] is not None
    except _Short:
        return True
    except ValueError:
        return False


def entries(data):
    """`(key, text)` pairs in file order; [] for a valid XNB that is not a string container; ValueError for broken bytes."""
    payload, _ = _header(bytes(data), False)
    try:
        reader, names, kind = _primary(payload)
        return [] if kind is None else _objects(reader, names, kind)
    except _Short as error:
        raise ValueError("XNB data ends too soon") from error


def as_text(data):
    """The container as `key<TAB>text` lines; line breaks and tabs inside a text become spaces."""
    rows = []
    for key, value in entries(data):
        rows.append(" ".join(key.replace("\t", " ").split()) + "\t" + " ".join(value.replace("\t", " ").split()))
    return "\n".join(rows)
