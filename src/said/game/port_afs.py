"""Fixed-index edits of unencrypted AFS v1 containers. Payloads are opaque."""
import mmap
from struct import Struct


_PAIR = Struct("<II")
_BLOCK = 0x800
_RECORD = 48


def _zeros(data, start, end):
    return all(not data[pos:min(end, pos+65536)].strip(b"\0") for pos in range(start, end, 65536))


def inspect_afs(data: bytes | mmap.mmap) -> list[dict]:
    """Read the TOC and optional name table without slicing audio data."""
    if type(data) not in (bytes, mmap.mmap) or not 8 <= len(data) <= 0xffffffff or data[:4] != b"AFS\0":
        raise ValueError("Expected AFS v1 with NUL signature")
    count = _PAIR.unpack_from(data)[1]
    end = 8 + count * 8
    if not 1 <= count <= 65536 or end > len(data):
        raise ValueError("Invalid AFS entry count")
    rows, spans = [], []
    for index in range(count):
        offset, size = _PAIR.unpack_from(data, 8 + index * 8)
        if offset or size:
            if offset < end or offset % _BLOCK or offset + size > len(data):
                raise ValueError("Invalid AFS slot bounds")
            spans.append((offset, offset + size))
        rows.append(dict(index=index, offset=offset, size=size, name=None))
    if not spans:
        raise ValueError("No AFS data offsets")
    spans.sort()
    first = spans[0][0]
    last = end
    for start, stop in spans:
        if start < last:
            raise ValueError("Overlapping AFS slots")
        last = stop

    # Optional pointer immediately after the TOC or just before the first slot.
    # Require zero padding elsewhere so an unknown pointer cannot be ignored.
    if _zeros(data, end, first):
        return rows
    if first - end < 8:
        raise ValueError("Truncated AFS directory pointer")
    position = end if _PAIR.unpack_from(data, end) != (0, 0) else first - 8
    directory, length = _PAIR.unpack_from(data, position)
    if (not _zeros(data, end, position)
            or not _zeros(data, position + 8, first)
            or directory < last or directory % _BLOCK
            or length != count * _RECORD or directory + length > len(data)):
        raise ValueError("Invalid or ambiguous AFS directory")
    for row in rows:
        pos = directory + row["index"] * _RECORD
        name, _, padding = data[pos:pos + 32].partition(b"\0")
        if padding.strip(b"\0") or any(c < 32 or c > 126 for c in name):
            raise ValueError("Unsupported AFS name or padding")
        # Display only. The remaining fields vary by producer and stay opaque.
        row["name"] = name.decode("ascii") or None
    return rows


def replace_afs(template: bytes, changes: dict[int, bytes]) -> bytes:
    """Only overwrite full, nonempty slots. Never resize or rebuild the archive."""
    rows = inspect_afs(template)
    if type(changes) is not dict:
        raise ValueError("Expected AFS index mapping")
    view = memoryview(template)
    edits = []
    for index, value in changes.items():
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError("Unknown AFS index")
        offset, size = rows[index]["offset"], rows[index]["size"]
        if not size or type(value) is not bytes or len(value) != size:
            raise ValueError("Expected an exact nonempty AFS slot replacement")
        if view[offset:offset + size] != value:
            edits.append((offset, value))
    if not edits:
        return template
    pieces = []
    cursor = 0
    for offset, value in sorted(edits):
        pieces.extend((view[cursor:offset], value))
        cursor = offset + len(value)
    pieces.append(view[cursor:])
    return b"".join(pieces)
