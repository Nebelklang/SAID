"""Decode binary `.gxt` text tables (key block plus data block) into plain `key<TAB>text` lines; standard library only.

Three layouts are read: a single key/data pair with 8-byte keys and 16-bit text, a table list in front of several
such pairs, and a versioned variant whose keys are 32-bit hashes and whose text is 8 or 16 bits wide.
"""
import struct

MAX_KEYS = 200_000
MAX_TEXT = 4000
# Codes 0x80..0xB0 of the in-game font stand for accented Latin letters.
FONT = ("c0 c1 c2 c4 c6 c7 c8 c9 ca cb cc cd ce cf d2 d3 d4 d6 d9 da db dc df e0 "
        "e1 e2 e4 e6 e7 e8 e9 ea eb ec ed ee ef f2 f3 f4 f6 f9 fa fb fc d1 f1 bf a1")
MAP = {0x80 + position: chr(int(code, 16)) for position, code in enumerate(FONT.split())}


def claims(head):
    return head[:4] in (b"TKEY", b"TABL") or (len(head) >= 8 and head[4:8] == b"TABL" and head[2:4] in (b"\x08\0", b"\x10\0"))


def _block(data, at, tag):
    if data[at:at + 4] != tag or at + 8 > len(data):
        raise ValueError("block tag missing")
    size = struct.unpack_from("<I", data, at + 4)[0]
    if at + 8 + size > len(data):
        raise ValueError("block runs past the end")
    return at + 8, size


def _string(data, start, end, wide):
    out, at, step = [], start, 2 if wide else 1
    while at + step <= end and len(out) < MAX_TEXT:
        code = struct.unpack_from("<H", data, at)[0] if wide else data[at]
        if not code:
            break
        out.append(MAP.get(code) or chr(code))
        at += step
    return "".join(out)


def _pairs(data, at, hashed, wide, prefix, out):
    keys, size = _block(data, at, b"TKEY")
    width = 8 if hashed else 12
    text, text_size = _block(data, keys + size, b"TDAT")
    for position in range(min(size // width, MAX_KEYS - len(out))):
        entry = keys + position * width
        offset = struct.unpack_from("<I", data, entry)[0]
        if hashed:
            key = "%08X" % struct.unpack_from("<I", data, entry + 4)[0]
        else:
            key = data[entry + 4:entry + 12].split(b"\0", 1)[0].decode("ascii", errors="replace")
        if offset >= text_size or not key:
            continue
        value = _string(data, text + offset, text + text_size, wide)
        if value:
            out.append((prefix + key, value))


def entries(data):
    """`(key, text)` pairs in file order; raises ValueError when the bytes are not one of the known layouts."""
    out = []
    try:
        if data[:4] == b"TKEY":
            _pairs(data, 0, False, True, "", out)
            return out
        hashed, wide, at = False, True, 0
        if data[:4] != b"TABL":
            version, bits = struct.unpack_from("<HH", data, 0)
            if data[4:8] != b"TABL" or bits not in (8, 16):
                raise ValueError("not a text table")
            hashed, wide, at = True, bits == 16, 4
        tables, size = _block(data, at, b"TABL")
        for position in range(size // 12):
            entry = tables + position * 12
            name = data[entry:entry + 8].split(b"\0", 1)[0].decode("ascii", errors="replace")
            start = struct.unpack_from("<I", data, entry + 8)[0]
            if data[start:start + 4] != b"TKEY":
                start += 8  # every table but the first repeats its name in front of the key block
            _pairs(data, start, hashed, wide, "" if position == 0 else name + ".", out)
            if len(out) >= MAX_KEYS:
                break
    except struct.error as error:
        raise ValueError("truncated text table") from error
    return out


def as_text(data):
    """The table as `key<TAB>text` lines; line breaks and tabs inside a text become spaces."""
    rows = []
    for key, value in entries(data):
        rows.append(key + "\t" + " ".join(value.replace("\t", " ").split()))
    return "\n".join(rows)
