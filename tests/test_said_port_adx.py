"""Synthetic numeric controls only. No external files or decoders."""

import struct
import unittest

from said.game.port_adx import decode_adx, encode_adx, inspect_adx


def template(frames=33, channels=1, version=3, rate=44100, padding=14):
    start = 36 if version == 3 else 64
    header = struct.pack(">HHBBBBIIHBB", 0x8000, start - 4, 3, 18, 4,
                         channels, rate, frames, 500, version, 0)
    return (header + bytes(start - 26) + b"(c)CRI"
            + bytes(18 * channels * ((frames + 31) // 32))
            + struct.pack(">HH", 0x8001, padding) + bytes(padding))


def replace(data, offset, part):
    return data[:offset] + part + data[offset + len(part):]


def pcm(*values):
    return struct.pack(f"<{len(values)}h", *values)


class PortAdx(unittest.TestCase):
    def test_signed_nibbles_and_prediction(self):
        # 44.1 kHz, cutoff 500, Q12 coefficients 7334 and -3284.
        data = replace(template(8), 36, bytes.fromhex("0003 718f"))
        self.assertEqual(inspect_adx(data), dict(rate=44100, frames=8, channels=1))
        self.assertEqual(decode_adx(data), pcm(28, 54, 42, 27, 14, 3, -6, -14))

    def test_stereo_block_boundary_and_partial_last_frame(self):
        data = replace(template(33, 2, 4), 64 + 17, b"\x07")
        data = replace(data, 64 + 18 + 17, b"\x08")
        data = replace(data, 64 + 36, bytes.fromhex("0001 10"))
        self.assertEqual(decode_adx(data), bytes(31 * 4) + pcm(7, -8, 14, -15))

    def test_clipping_and_zero_scale(self):
        data = replace(template(1, 2), 36, bytes.fromhex("1fff 70"))
        data = replace(data, 54, bytes.fromhex("1fff 80"))
        self.assertEqual(decode_adx(data), pcm(32767, -32768))
        self.assertEqual(encode_adx(data, pcm(7, -8))[36:72],
                         b"\0\0\x70" + bytes(15) + b"\0\0\x80" + bytes(15))

    def test_replacement_and_padding(self):
        for rate in (16000, 32000, 44100, 48000):
            for frames in (1, 31, 32, 33, 97):
                with self.subTest(rate=rate, frames=frames):
                    original = template(frames, 2, 4, rate, 124)
                    data = replace(original, 66, b"\x77" * 16)
                    values = [max(0, 8000 - abs(i - 19) * 430) for i in range(frames)]
                    raw = b"".join(pcm(v, 0) for v in values)
                    result = encode_adx(data, raw)
                    self.assertEqual(result, encode_adx(original, raw))
                    self.assertEqual(result[:64], original[:64])
                    self.assertEqual(result[-128:], original[-128:])
                    self.assertEqual(len(result), len(original))
                    decoded = list(struct.iter_unpack("<hh", decode_adx(result)))
                    self.assertEqual(len(decoded), frames)
                    self.assertTrue(all(b == 0 for a, b in decoded))
                    self.assertLess(max(abs(a - v) for (a, b), v in zip(decoded, values)), 250)

    def test_invalid_input_and_template_rejected_consistently(self):
        base = template(33, 1, 4)
        cases = [None, b"", base[:-1], base + b"\0", base + base]
        for offset, part in (
            (0, b"\0"), (2, b"\xff\xff"), (4, b"\x04"), (5, b"\x11"),
            (6, b"\x03"), (7, b"\x03"), (8, bytes(4)), (12, bytes(4)),
            (12, b"\xff" * 4), (16, bytes(2)), (18, b"\x05"),
            (19, b"\x08"), (19, b"\x09"), (24, b"\x01"), (39, b"\x01"),
            (58, b"!"), (64, b"\x80"), (82, b"\x20"), (100, b"\0"),
            (103, b"\x00"), (104, b"\x01"),
        ):
            cases.append(replace(base, offset, part))
        for i, data in enumerate(cases):
            with self.subTest(case=i):
                self.assertRaises(ValueError, inspect_adx, data)
                self.assertRaises(ValueError, decode_adx, data)
                self.assertRaises(ValueError, encode_adx, data, bytes(66))
        for wrong in (None, bytes(65), bytes(68), bytearray(66)):
            self.assertRaises(ValueError, encode_adx, base, wrong)
