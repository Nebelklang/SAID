"""Bounded IoStore layout inspection. No UCAS payload reads or audio claims."""
import os
import stat
import struct
from array import array
from io import BytesIO
from pathlib import Path

MAGIC = b"-==--==--==--==-"
HEADER = 144
MAX_TABLE_BYTES = 32 * 1024 * 1024
MAX_PARTS = 256


def _regular_size(path):
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Not a regular local file")
    return info.st_size


def _check_tables(stream, chunks, blocks, block_size, prefix, part_size, sizes, methods):
    stream.seek(HEADER + 12 * chunks)
    spans = stream.read(10 * chunks)
    stream.seek(prefix)
    table = stream.read(12 * blocks)
    if len(spans) != chunks * 10 or len(table) != blocks * 12:
        return False
    last_end = [0] * len(sizes)
    partial = array("I", [0])
    for pos in range(0, len(table), 12):
        physical = int.from_bytes(table[pos:pos + 5], "little")
        stored = int.from_bytes(table[pos + 5:pos + 8], "little")
        plain = int.from_bytes(table[pos + 8:pos + 11], "little")
        method = table[pos + 11]
        part, start = divmod(physical, part_size)
        if (part >= len(sizes) or start < last_end[part] or start + stored > min(sizes[part], part_size)
                or not stored or not 0 < plain <= block_size or method > methods
                or (not method and stored != plain)):
            return False
        last_end[part] = start + stored
        partial.append(partial[-1] + (plain < block_size))
    # Chunk offsets describe the logical uncompressed space.
    for pos in range(0, len(spans), 10):
        offset = int.from_bytes(spans[pos:pos + 5], "big")
        length = int.from_bytes(spans[pos + 5:pos + 10], "big")
        if not length or offset + length > blocks * block_size:
            return False
        last, tail = divmod(offset + length - 1, block_size)
        if (partial[last] != partial[offset // block_size]
                or tail >= int.from_bytes(table[12 * last + 8:12 * last + 11], "little")):
            return False
    return True


def partition(path, number):
    return path.with_suffix(".ucas") if not number else path.with_name(f"{path.stem}_s{number}.ucas")


def inspect(toc, *, details=None, snapshot=None):
    path = Path(toc)
    result = {"state": "invalid"}
    try:
        if path.suffix.lower() != ".utoc" or _regular_size(path) < HEADER:
            return result
        with (path.open("rb") if snapshot is None else BytesIO(snapshot)) as stream:
            head = stream.read(HEADER)
            if len(head) != HEADER or not head.startswith(MAGIC):
                return result
            version, flags = head[16], head[80]
            result["version"] = version
            if version not in range(2, 9):
                return {**result, "state": "unsupported"}
            header, chunks, blocks, stride, methods, width, block_size, directory, parts = struct.unpack_from(
                "<9I", head, 20)
            seeds, part_size, overflow = struct.unpack_from("<IQI", head, 84)
            if version < 3:
                parts, part_size = 1, 2**64 - 1
            if version < 4:
                seeds = 0
            if version < 5:
                overflow = 0
            if (header != HEADER or stride != 12 or not 0 < parts <= MAX_PARTS or not part_size
                    or not chunks or not blocks or not block_size or methods > 255 or overflow > chunks
                    or (methods and not 0 < width <= 256)):
                return result
            prefix = HEADER + chunks * 22 + (seeds + overflow) * 4
            minimum = prefix + blocks * stride + methods * width + directory + chunks * (24 if version >= 8 else 33)
            if minimum > (os.fstat(stream.fileno()).st_size if snapshot is None else len(snapshot)):
                return result
            result.update(parts=parts, chunks=chunks, blocks=blocks, signed=bool(flags & 4),
                          encrypted=bool(flags & 2), indexed=bool(flags & 8))
            sizes = []
            for number in range(parts):
                part = partition(path, number)
                try:
                    sizes.append(_regular_size(part))
                except FileNotFoundError:
                    sizes.append(0)
            missing = sizes.count(0)
            if missing:
                return {**result, "state": "missing", "missing": missing}
            if flags & 6:
                return {**result, "state": "protected"}
            if flags & ~15 or prefix + blocks * stride > MAX_TABLE_BYTES:
                return {**result, "state": "unsupported"}
            if not _check_tables(stream, chunks, blocks, block_size, prefix, part_size, sizes, methods):
                return result
            if details is not None:
                details.update(prefix=prefix, block_size=block_size, part_size=part_size, directory=directory,
                               methods=methods, width=width, head=head)
            return {**result, "state": "layout"}
    except (OSError, ValueError):
        return result


def summary(reports):
    totals = {state: 0 for state in ("layout", "missing", "invalid", "unsupported", "protected")}
    versions = set()
    for row in reports:
        totals[row["state"]] += 1
        if row.get("version"):
            versions.add(row["version"])
    return {**totals, "containers": len(reports), "versions": sorted(versions),
            "missing_parts": sum(row.get("missing", 0) for row in reports),
            "chunks": sum(row["chunks"] for row in reports if row["state"] == "layout")}
