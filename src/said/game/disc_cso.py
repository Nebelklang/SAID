"""Bounded read-only view of a PSP CISO v1 container, without interpreting ISO contents.

Format references: PPSSPP Core/FileSystems/BlockDevices.cpp (CISOFileBlockDevice)
and unknownbrackets/maxcso src/output.cpp (WriteCSOIndex, UpdateIndex).
"""

import io
import struct
import zlib

_HEADER = struct.Struct("<4sIQIBB2x")
_ENTRY = struct.Struct("<I")
_PLAIN = 1 << 31
_SECTOR = 2048
_MAX_ISO = 2 << 30
_MAX_BLOCK = 64 << 10
_MAX_READ = 16 << 20


def _read_at(stream, offset, length):
    stream.seek(offset)
    data = stream.read(length)
    if not isinstance(data, bytes) or len(data) != length:
        raise ValueError("Incomplete CISO data")
    return data


class CsoReader:
    """Borrow a stable seekable binary stream. Preserve its cursor and ownership.

    Reads are limited to 16 MiB. Only the index and one decoded frame are cached.
    Index validation is eager, raw DEFLATE validation is per accessed frame.
    """

    def __init__(self, stream, size: int):
        if type(size) is not int or size < _HEADER.size:
            raise ValueError("Invalid CISO container size")
        self._stream = stream
        self._position = 0
        self._cached = -1
        self._data = b""
        saved = stream.tell()
        try:
            stream.seek(0, io.SEEK_END)
            if stream.tell() != size:
                raise ValueError("CISO container size mismatch")
            self._open(size)
        finally:
            stream.seek(saved)

    def _open(self, size):
        header = _read_at(self._stream, 0, _HEADER.size)
        magic, length, total, block, version, shift = _HEADER.unpack(header)
        # Original v1 encoders sometimes left the header size unset.
        if magic != b"CISO" or version != 1 or length not in (0, _HEADER.size):
            raise ValueError("Expected PSP CISO v1")
        if not 0 < total <= _MAX_ISO or total % _SECTOR:
            raise ValueError("Invalid logical ISO size")
        if not _SECTOR <= block <= _MAX_BLOCK or block & (block - 1) or shift > 11:
            raise ValueError("Unsupported CISO block size or alignment")
        count = (total + block - 1) // block
        table_size = (count + 1) * _ENTRY.size
        unit = 1 << shift
        first = (_HEADER.size + table_size + unit - 1) & -unit
        if first + count * unit > size:
            raise ValueError("Truncated CISO index or data")
        self._index = _read_at(self._stream, _HEADER.size, table_size)
        self._size = total
        self._block = block
        self._shift = shift
        entries = _ENTRY.iter_unpack(self._index)
        previous = next(entries)[0]
        start = self._offset(previous)
        if start != first:
            raise ValueError("Invalid initial CISO offset")
        for i, (entry,) in enumerate(entries):
            end = self._offset(entry)
            span = end - start
            # Allow deflate overhead and at most one alignment gap.
            if not 0 < span <= block + 64 + unit - 1 or end > size:
                raise ValueError("Invalid CISO index span")
            if previous & _PLAIN and span not in (block, min(block, total - i * block)):
                raise ValueError("Invalid uncompressed CISO span")
            previous, start = entry, end
        if previous & _PLAIN or start != size:
            raise ValueError("Invalid final CISO offset")

    def _offset(self, entry):
        return (entry & (_PLAIN - 1)) << self._shift

    @property
    def size(self) -> int:
        return self._size

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if (
            type(offset) is not int
            or type(whence) is not int
            or whence not in (0, 1, 2)
        ):
            raise ValueError("Invalid CISO seek")
        pos = (0, self._position, self.size)[whence] + offset
        if not 0 <= pos <= self.size:
            raise ValueError("CISO seek outside ISO")
        self._position = pos
        return pos

    def _frame(self, i):
        if self._cached == i:
            return self._data
        entry, following = struct.unpack_from("<II", self._index, i * _ENTRY.size)
        start = self._offset(entry)
        data = _read_at(self._stream, start, self._offset(following) - start)
        if not entry & _PLAIN:
            decoder = zlib.decompressobj(-zlib.MAX_WBITS)
            try:
                data = decoder.decompress(data, self._block + 1)
            except zlib.error as exc:
                raise ValueError("Invalid CISO DEFLATE stream") from exc
            if (
                not decoder.eof
                or decoder.unconsumed_tail
                or len(decoder.unused_data) >= 1 << self._shift
            ):
                raise ValueError("Incomplete or oversized CISO DEFLATE stream")
        # A final partial frame can be stored padded to its full block size.
        expected = min(self._block, self.size - i * self._block)
        if len(data) not in (expected, self._block):
            raise ValueError("Invalid decoded CISO size")
        self._cached, self._data = i, data
        return data

    def read(self, n: int) -> bytes:
        if type(n) is not int or not 0 <= n <= _MAX_READ:
            raise ValueError("Expected a bounded CISO read of at most 16 MiB")
        end = min(self.size, self._position + n)
        pos = self._position
        if pos == end:
            return b""
        saved = self._stream.tell()
        output = bytearray()
        try:
            while pos < end:
                i, offset = divmod(pos, self._block)
                take = min(self._block - offset, end - pos)
                output.extend(self._frame(i)[offset : offset + take])
                pos += take
        finally:
            self._stream.seek(saved)
        self._position = end
        return bytes(output)
