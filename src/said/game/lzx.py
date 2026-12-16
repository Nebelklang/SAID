"""LZX decoder for the block framing used by XNA/MonoGame content files (`.xnb`); standard library only.

The method is the Microsoft LZX compression of cabinet files with a 64 KiB window. XNA wraps it in blocks: each
block holds the compressed bytes of one frame (normally 32768 output bytes) and all blocks feed one decoder whose
window, repeated offsets and Huffman length tables persist. Every input is untrusted: sizes are capped and each
inconsistency raises ValueError.
"""
import struct

MAX_OUTPUT = 16 * 1024 * 1024
FRAME = 32768
MAX_FRAME = 65536
SLOTS = 32  # position slots of a 2**16 window
MAIN_SIZE = 256 + SLOTS * 8
LENGTH_SIZE = 249
PAD_WORDS = 40
EXTRA = [0 if slot < 4 else min((slot - 2) // 2, 17) for slot in range(SLOTS)]
BASE = [0]
for _slot in range(SLOTS - 1):
    BASE.append(BASE[-1] + (1 << EXTRA[_slot]))


def _table(lengths):
    """(table, bits): flat decode table indexed by the next `bits` bits; entries are `symbol << 5 | length`, 0 = unused."""
    longest = max(lengths) if lengths else 0
    if longest == 0:
        return [0], 0
    by_length = [[] for _ in range(longest + 1)]
    for symbol, length in enumerate(lengths):
        if length:
            by_length[length].append(symbol)
    table = [0] * (1 << longest)
    code = 0
    for length in range(1, longest + 1):
        span = 1 << (longest - length)
        for symbol in by_length[length]:
            if code >= (1 << length):
                raise ValueError("oversubscribed Huffman code")
            start = code << (longest - length)
            table[start:start + span] = [(symbol << 5) | length] * span
            code += 1
        code <<= 1
    return table, longest


class _Bits:
    """Bits read most significant first from little-endian 16-bit words of one block."""

    def __init__(self, data):
        if len(data) & 1:
            data += b"\0"
        count = len(data) // 2
        self.real = count
        self.words = struct.unpack("<%dH" % count, data) + (0,) * PAD_WORDS
        self.wp = 0
        self.bb = 0
        self.bc = 0

    def need(self, count):
        while self.bc < count:
            self.bb = ((self.bb & ((1 << self.bc) - 1)) << 16) | self.words[self.wp]
            self.wp += 1
            self.bc += 16

    def read(self, count):
        if count == 0:
            return 0
        if self.bc < count:
            self.need(count)
        self.bc -= count
        return (self.bb >> self.bc) & ((1 << count) - 1)

    def decode(self, tree):
        table, bits = tree
        if self.bc < 16:
            self.need(16)
        entry = table[(self.bb >> (self.bc - bits)) & ((1 << bits) - 1)]
        if not entry:
            raise ValueError("invalid Huffman code")
        self.bc -= entry & 31
        return entry >> 5

    def consumed(self):
        return self.wp * 16 - self.bc


class Decoder:
    """Persistent LZX state; `feed` takes the compressed bytes of one block and the frame size it produces."""

    def __init__(self, limit):
        self.out = bytearray()
        self.limit = limit
        self.target = 0
        self.r = [1, 1, 1]
        self.main_lengths = [0] * MAIN_SIZE
        self.length_lengths = [0] * LENGTH_SIZE
        self.main = self.length = self.aligned = None
        self.kind = 0
        self.size = 0
        self.rem = 0
        self.started = False

    def _lengths(self, bits, lengths, first, last):
        pretree = _table([bits.read(4) for _ in range(20)])
        at = first
        while at < last:
            code = bits.decode(pretree)
            if code == 17:
                run, value = bits.read(4) + 4, 0
            elif code == 18:
                run, value = bits.read(5) + 20, 0
            elif code == 19:
                run = bits.read(1) + 4
                value = lengths[at] - bits.decode(pretree)
                value += 17 if value < 0 else 0
            else:
                run, value = 1, lengths[at] - code
                value += 17 if value < 0 else 0
            if at + run > last or value > 16:
                raise ValueError("bad tree length run")
            lengths[at:at + run] = [value] * run
            at += run

    def _header(self, bits, buf, base):
        """Read one block header; returns the byte position of raw data for an uncompressed block, else None."""
        if not self.started:
            if bits.read(1) and ((bits.read(16) << 16) | bits.read(16)):
                raise ValueError("E8 translated streams are not supported")
            self.started = True
        kind = bits.read(3)
        size = (bits.read(16) << 8) | bits.read(8)
        if size == 0 or kind not in (1, 2, 3):
            raise ValueError("bad block header")
        raw = None
        if kind == 3:
            used = bits.consumed()
            used += 16 - used % 16
            raw = base + used // 8
            if raw + 12 > len(buf):
                raise ValueError("truncated uncompressed block")
            self.r = list(struct.unpack_from("<3I", buf, raw))
            if min(self.r) == 0:
                raise ValueError("bad repeated offset")
            raw += 12
        else:
            if kind == 2:
                self.aligned = _table([bits.read(3) for _ in range(8)])
            self._lengths(bits, self.main_lengths, 0, 256)
            self._lengths(bits, self.main_lengths, 256, MAIN_SIZE)
            self._lengths(bits, self.length_lengths, 0, LENGTH_SIZE)
            self.main = _table(self.main_lengths)
            self.length = _table(self.length_lengths)
        self.kind, self.size, self.rem = kind, size, size
        return raw

    def _symbols(self, bits):
        out = self.out
        append = out.append
        words, wp, bb, bc = bits.words, bits.wp, bits.bb, bits.bc
        main, main_bits = self.main
        main_mask = (1 << main_bits) - 1
        length_table, length_bits = self.length
        length_mask = (1 << length_bits) - 1
        aligned_table, aligned_bits = self.aligned if self.kind == 2 else ([0], 0)
        aligned_mask = (1 << aligned_bits) - 1
        aligned = self.kind == 2
        r0, r1, r2 = self.r
        n, target, rem = len(out), self.target, self.rem
        extra, base = EXTRA, BASE
        while n < target and rem > 0:
            if bc < 16:
                bb = ((bb & ((1 << bc) - 1)) << 16) | words[wp]
                wp += 1
                bc += 16
            entry = main[(bb >> (bc - main_bits)) & main_mask]
            if not entry:
                raise ValueError("invalid Huffman code")
            bc -= entry & 31
            symbol = entry >> 5
            if symbol < 256:
                append(symbol)
                n += 1
                rem -= 1
                continue
            symbol -= 256
            length = symbol & 7
            slot = symbol >> 3
            if length == 7:
                if bc < 16:
                    bb = ((bb & ((1 << bc) - 1)) << 16) | words[wp]
                    wp += 1
                    bc += 16
                entry = length_table[(bb >> (bc - length_bits)) & length_mask]
                if not entry:
                    raise ValueError("invalid Huffman code")
                bc -= entry & 31
                length += entry >> 5
            length += 2
            if slot == 0:
                offset = r0
            elif slot == 1:
                offset = r1
                r1 = r0
                r0 = offset
            elif slot == 2:
                offset = r2
                r2 = r0
                r0 = offset
            else:
                count = extra[slot]
                value = 0
                if aligned and count >= 3:
                    count -= 3
                    while bc < count:
                        bb = ((bb & ((1 << bc) - 1)) << 16) | words[wp]
                        wp += 1
                        bc += 16
                    bc -= count
                    value = ((bb >> bc) & ((1 << count) - 1)) << 3
                    if bc < 16:
                        bb = ((bb & ((1 << bc) - 1)) << 16) | words[wp]
                        wp += 1
                        bc += 16
                    entry = aligned_table[(bb >> (bc - aligned_bits)) & aligned_mask]
                    if not entry:
                        raise ValueError("invalid Huffman code")
                    bc -= entry & 31
                    value += entry >> 5
                elif count:
                    while bc < count:
                        bb = ((bb & ((1 << bc) - 1)) << 16) | words[wp]
                        wp += 1
                        bc += 16
                    bc -= count
                    value = (bb >> bc) & ((1 << count) - 1)
                offset = base[slot] - 2 + value
                r2 = r1
                r1 = r0
                r0 = offset
            if offset > n or offset < 1:
                raise ValueError("match reaches before the start of the data")
            if offset >= length:
                out += out[n - offset:n - offset + length]
            else:
                pattern = bytes(out[n - offset:])
                out += (pattern * (length // offset + 1))[:length]
            n += length
            rem -= length
        if rem < 0:
            raise ValueError("match runs past the end of its block")
        bits.wp, bits.bb, bits.bc = wp, bb, bc
        self.r = [r0, r1, r2]
        self.rem = rem

    def feed(self, block, frame, partial=False):
        """Decode one block into `frame` more output bytes; `partial` tolerates a block cut short by the caller."""
        self.target += frame
        if self.target > self.limit:
            raise ValueError("output limit exceeded")
        out = self.out
        position, bits, base = 0, None, 0
        try:
            while len(out) < self.target:
                if self.rem > 0 and self.kind == 3:
                    take = min(self.rem, self.target - len(out))
                    chunk = block[position:position + take]
                    if len(chunk) != take:
                        if partial:
                            out += chunk
                        raise ValueError("truncated uncompressed block")
                    out += chunk
                    position += take
                    self.rem -= take
                    if self.rem == 0 and self.size & 1:
                        position += 1
                    bits = None
                    continue
                if bits is None:
                    base = position
                    bits = _Bits(block[position:])
                if self.rem <= 0:
                    raw = self._header(bits, block, base)
                    if raw is not None:
                        position, bits = raw, None
                    continue
                self._symbols(bits)
        except (IndexError, struct.error) as error:
            raise ValueError("compressed data ends too soon") from error
        if bits is not None and not partial and bits.consumed() > bits.real * 16:
            raise ValueError("block data ends too soon")


def decompress(data, expected_size, limit=None):
    """Decompress XNA-framed LZX. With `limit`, stop once that many bytes exist and return that prefix."""
    if not isinstance(expected_size, int) or not 0 <= expected_size <= MAX_OUTPUT:
        raise ValueError("bad decompressed size")
    want = expected_size if limit is None else min(limit, expected_size)
    decoder = Decoder(want)
    pos, end = 0, len(data)
    while len(decoder.out) < want:
        if pos + 2 > end:
            raise ValueError("stream ends before the declared size")
        if data[pos] == 0xFF:
            if pos + 5 > end:
                raise ValueError("truncated block header")
            frame, block = struct.unpack_from(">HH", data, pos + 1)
            pos += 5
        else:
            frame, block = FRAME, (data[pos] << 8) | data[pos + 1]
            pos += 2
        if frame == 0 or block == 0:
            raise ValueError("stream ends before the declared size")
        if frame > MAX_FRAME:
            raise ValueError("frame too large")
        chunk = data[pos:pos + block]
        short = len(chunk) < block
        if short and limit is None:
            raise ValueError("truncated block")
        pos += block
        if limit is not None:
            frame = min(frame, want - decoder.target) if decoder.target < want else frame
        try:
            decoder.feed(chunk, frame, partial=limit is not None)
        except ValueError:
            if short and limit is not None:
                break  # a prefix request on a cut-off block: hand back what was decoded
            raise
        if short:
            break
    if limit is None and len(decoder.out) != expected_size:
        raise ValueError("decompressed size differs from the declared size")
    return bytes(decoder.out[:want])
