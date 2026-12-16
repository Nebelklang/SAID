"""Metadata-only XDVDFS reader for seekable, plain Xbox and Xbox 360 images.

Layout: https://xboxdevwiki.net/XDVDFS
Partition offsets: https://github.com/antangelo/xdvdfs/pull/94/files
Tree links: https://github.com/xenia-project/xenia/blob/master/src/xenia/vfs/devices/disc_image_device.cc

Conservative subset: contiguous extents, Windows-1252 names, no volume wrappers,
decryption, executable inspection or content extraction. Limits are reader policy.
"""

from collections.abc import Iterator
from itertools import pairwise
from struct import Struct
from typing import BinaryIO

from said.dialogue.catalogue import safe_relative

_SECTOR = 2048
_MAGIC = b"MICROSOFT*XBOX*MEDIA"
_BASES = (0, 0x02080000, 0x0FD90000, 0x18300000)
_ROOT = Struct("<II")
_NODE = Struct("<HHIIBB")
_MAX_DEPTH = 64
_MAX_TREE_DEPTH = 128
_MAX_PATH = 1024
_MAX_ENTRIES = 100_000
_MAX_TABLE_BYTES = 32 * 1024 * 1024
_MAX_METADATA = 64 * 1024 * 1024
_MAX_PATH_BYTES = 16 * 1024 * 1024


def _read(stream, offset, length, size):
    if offset < 0 or length < 0 or offset + length > size:
        raise ValueError("XDVDFS metadata outside image")
    if stream.seek(offset) != offset:
        raise ValueError("Invalid XDVDFS seek")
    data = stream.read(length)
    if not isinstance(data, bytes) or len(data) != length:
        raise ValueError("Short XDVDFS read")
    return data


def has_signature(stream, size):
    """Probe only the partition markers, preserving the caller's position."""
    previous = stream.tell()
    try:
        for base in _BASES:
            offset = base + 32 * _SECTOR
            if offset + len(_MAGIC) <= size and _read(stream, offset, len(_MAGIC), size) == _MAGIC:
                return True
        return False
    finally:
        stream.seek(previous)


def _volume(stream, size):
    for base in _BASES:
        offset = base + 32 * _SECTOR
        if offset + _SECTOR > size:
            continue
        if _read(stream, offset, len(_MAGIC), size) != _MAGIC:
            continue
        descriptor = _read(stream, offset, _SECTOR, size)
        if not descriptor.startswith(_MAGIC) or not descriptor.endswith(_MAGIC):
            raise ValueError("Damaged XDVDFS volume descriptor")
        return base, *_ROOT.unpack_from(descriptor, len(_MAGIC))
    raise ValueError("No supported XDVDFS partition")


def _component(raw):
    name = raw.decode("cp1252")
    if (not name or name.endswith((" ", ".")) or any(not c.isprintable() or c in '/\\:*?"<>|' for c in name)
            or name.partition(".")[0].rstrip().upper() in {"CONIN$", "CONOUT$", "CLOCK$"}):
        raise ValueError("Unsafe XDVDFS name")
    stem = name.partition(".")[0].rstrip()
    if stem:
        safe_relative(stem.translate(str.maketrans("¹²³", "123")))
    return safe_relative(name)


def _nodes(table):
    # Both links are DWORD offsets from this table's start, not from the node.
    # extract-xiso also emits/reads sector padding and all-FF empty tables.
    # https://github.com/XboxDev/extract-xiso/blob/master/extract-xiso.c
    if len(table) >= _SECTOR and table.count(255) == len(table):
        return
    pending = [(0, 1)]
    occupied = bytearray(len(table))
    while pending:
        pos, depth = pending.pop()
        if pos % _SECTOR and table[pos:pos + 2] == b"\xff\xff":
            boundary = (pos // _SECTOR + 1) * _SECTOR
            if table.count(255, pos, boundary) != boundary - pos or any(occupied[pos:boundary]):
                raise ValueError("Invalid XDVDFS sector padding")
            pos = boundary
        if depth > _MAX_TREE_DEPTH or pos + _NODE.size > len(table):
            raise ValueError("Invalid XDVDFS tree depth or node offset")
        left, right, sector, length, flags, count = _NODE.unpack_from(table, pos)
        end = pos + _NODE.size + count
        if end > len(table) or pos // _SECTOR != (end - 1) // _SECTOR:
            raise ValueError("Truncated or split XDVDFS node")
        if any(occupied[pos:end]):
            raise ValueError("Cyclic, repeated or overlapping XDVDFS node")
        occupied[pos:end] = b"\x01" * (end - pos)
        yield _component(table[pos + _NODE.size:end]), sector, length, bool(flags & 0x10)
        for link in (right, left):
            if link:
                pending.append((link * 4, depth + 1))


def _inventory(stream, size):
    base, root_sector, root_length = _volume(stream, size)
    if not root_length:
        raise ValueError("Missing XDVDFS root table")
    tables = []
    directories = set()
    extents = []
    files = []
    names = set()
    path_bytes = metadata = 0

    def add(path, sector, length, directory, depth):
        nonlocal metadata
        offset = base + sector * _SECTOR
        if offset + length > size or (length and sector <= 32):
            raise ValueError("Invalid XDVDFS extent")
        if length:
            extents.append((offset, offset + length))
        if not directory:
            files.append((path, offset, length))
            return
        if depth > _MAX_DEPTH:
            raise ValueError("XDVDFS directory depth exceeded")
        if not length:
            return
        metadata += length
        if length > _MAX_TABLE_BYTES or metadata > _MAX_METADATA:
            raise ValueError("XDVDFS directory budget exceeded")
        if offset in directories:
            raise ValueError("Repeated XDVDFS directory")
        directories.add(offset)
        tables.append((path, offset, length, depth))

    add("", root_sector, root_length, True, 0)
    while tables:
        parent, offset, length, depth = tables.pop()
        for name, sector, count, directory in _nodes(_read(stream, offset, length, size)):
            path = f"{parent}/{name}" if parent else name
            path_bytes += len(path)
            if len(path) > _MAX_PATH or path_bytes > _MAX_PATH_BYTES or len(names) >= _MAX_ENTRIES:
                raise ValueError("XDVDFS path or entry budget exceeded")
            key = path.casefold()
            if key in names:
                raise ValueError("Duplicate XDVDFS path")
            names.add(key)
            add(path, sector, count, directory, depth + 1)

    extents.sort()
    for previous, current in pairwise(extents):
        if current[0] < previous[1]:
            raise ValueError("Overlapping XDVDFS extents")
    return files


def iter_files(stream: BinaryIO, size: int) -> Iterator[tuple[str, int, int]]:
    """Yield (relative path, absolute byte offset, byte length) after full validation.

    Restore the caller's position before publishing any record. Never close the stream.
    """
    if type(size) is not int or size < 33 * _SECTOR:
        raise ValueError("Invalid XDVDFS image size")
    try:
        position = stream.tell()
        try:
            if stream.seek(0, 2) != size:
                raise ValueError("XDVDFS image size mismatch")
            files = _inventory(stream, size)
        finally:
            stream.seek(position)
    except (OSError, OverflowError, TypeError, AttributeError) as error:
        raise ValueError("Cannot read XDVDFS image") from error
    yield from files
