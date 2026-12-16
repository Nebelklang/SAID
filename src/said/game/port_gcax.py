"""Metadata-only inspection of the big-endian gcaxDTPK / gcaxPCMD layout."""
from struct import Struct


_U32 = Struct(">I")
# Relative byte offset, marker, encoded extent, opaque DSP state, rate, size.
# The two bytes following the 16-bit rate align the final 32-bit field.
_TRACK = Struct(">III48xH2xI")


def inspect_gcax(data: bytes) -> list[dict]:
    """Return absolute byte ranges in table order, without reading sample data.

    Supports the fixed 0x44-byte entry layout with complete DSP blocks.
    The index identifies a sample table entry, not a game event or speaker.
    """
    if type(data) is not bytes or len(data) < 0x280 or not data.startswith(b"gcaxDTPK"):
        raise ValueError("Expected a complete gcaxDTPK header")

    def word(pos):
        return _U32.unpack_from(data, pos)[0]

    if word(0x0C) != len(data):
        raise ValueError("DTPK length mismatch")
    table, audio = word(0xB8), word(0x1C)
    if not (0x280 <= table <= audio - 4 and audio + 32 <= len(data)):
        raise ValueError("Invalid DTPK section bounds")
    if table % 4 or audio % 32 or not data.startswith(b"gcaxPCMD", audio):
        raise ValueError("Missing or misaligned PCMD section")
    if word(audio + 8) != 0x024A0100:
        raise ValueError("Unsupported PCMD variant")
    length = word(audio + 12)
    if length < 32 or length % 32 or audio + length > len(data):
        raise ValueError("Invalid PCMD length")

    # The table stores the highest index. The supported bank also has
    # one-byte copies in the sequence and sound description headers.
    count = word(table) + 1
    end = table + 4 + count * _TRACK.size
    info = word(0xA8)
    if count > 256 or end > audio or not 0x280 <= info <= table - 0x30:
        raise ValueError("Invalid DTPK table extent")
    if (info + 0x30 + 0x40 * count != table or data[0x27C] != count - 1
            or data[info + 0x11] != count - 1):
        raise ValueError("Conflicting DTPK track counts")
    if (word(0xBC) != ((end + 31) & ~31) or word(0x10) != word(0xBC) + 32
            or word(0x18) != length + 32):
        raise ValueError("Inconsistent DTPK section lengths")

    rows = []
    for index in range(count):
        pos = table + 4 + index * _TRACK.size
        offset, marker, extent, rate, size = _TRACK.unpack_from(data, pos)
        if offset < 32 or offset % 8 or not size or size % 8 or offset + size > length:
            raise ValueError("Invalid PCMD track range")
        if marker != 2 or extent != 2 * size - 1 or not rate:
            raise ValueError("Unsupported DSP track metadata")
        rows.append(dict(index=index, offset=audio + offset, size=size, rate=rate))

    limit = audio + 32
    for row in sorted(rows, key=lambda item: item["offset"]):
        if row["offset"] < limit:
            raise ValueError("Overlapping PCMD tracks")
        limit = row["offset"] + row["size"]
    return rows
