"""Synthetic nonmusical mono PCM controls, no files or playback."""

import struct
import unittest

from said.game.port_vag import decode_vag, encode_vag, inspect_vag


def template(frames=280, rate=32000):
    if type(frames) is not int or frames < 28 or frames % 28:
        raise ValueError("VAG requires a positive multiple of 28 frames")
    size = frames // 28 * 16
    header = struct.pack(">4s4I12x16s", b"VAGp", 32, 0, size, rate, b"test-line")
    return header + bytes(size - 16) + b"\0\1" + bytes(14)


def replace(data, start, part):
    return data[:start] + part + data[start + len(part):]


class PortVag(unittest.TestCase):
    def test_metadata_and_silence(self):
        data = template()
        self.assertEqual(inspect_vag(data), dict(rate=32000, channels=1, frames=280))
        self.assertEqual(decode_vag(data), bytes(560))
        self.assertRaises(ValueError, template, 279)

    def test_low_nibble_first_and_history_across_blocks(self):
        data = replace(template(56), 48, b"\x03")
        data = replace(data, 63, b"\x2f")
        for predictor, expected in enumerate((0, 960, 2256, 2008, 2432)):
            stream = replace(data, 64, bytes([predictor << 4]))
            self.assertEqual(struct.unpack_from("<3h", decode_vag(stream), 52),
                             (-512, 1024, expected))

    def test_rounding_and_clipping(self):
        data = replace(template(28), 48, b"\x1c\x01\x08")
        self.assertEqual(struct.unpack_from("<2h", decode_vag(data)), (-8, -7))
        for pair, expected in ((b"\x77", 32767), (b"\x88", -32768)):
            data = replace(template(28), 48, b"\x10\x01" + pair)
            self.assertEqual(struct.unpack_from("<h", decode_vag(data), 2)[0], expected)

    def test_encoding_exact_small_samples_and_nibble_order(self):
        raw = struct.pack("<28h", -8, 7, -1, 2, *([0] * 24))
        data = encode_vag(template(28), raw)
        self.assertEqual(data[48:], b"\x0c\x01\x78\x2f" + bytes(12))
        self.assertEqual(decode_vag(data), raw)

    def test_nonperiodic_transient_and_preservation(self):
        source = replace(template(), 32, bytes(range(16)))
        values = [max(0, 18700 - abs(i - 103) * 195) for i in range(280)]
        raw = struct.pack("<280h", *values)
        result = encode_vag(source, raw)
        self.assertEqual(result[:48], source[:48])
        self.assertEqual(result[49::16], source[49::16])
        self.assertEqual(encode_vag(result, raw), result)
        actual = struct.unpack("<280h", decode_vag(result))
        self.assertLess(max(abs(a - b) for a, b in zip(values, actual)), 250)
        self.assertTrue(any(c >> 4 for c in result[48::16]))

    def test_unsupported_layouts_and_flags(self):
        data = template()
        bad = [None, b"", data[:-1], data + bytes(16), template(rate=0)]
        for position, field in (
            (0, b"pGAV"), (4, b"\0\2\0\1"), (8, b"\1"), (12, bytes(4)),
            (30, b"\2"), (32, b"Ster"), (48, b"\x50"), (64, b"\x0d"),
            (49, b"\1"), (65, b"\2"), (81, b"\4"), (97, b"\x80"),
            (193, b"\0"), (193, b"\3"), (193, b"\7"),
        ):
            bad.append(replace(data, position, field))
        for i, invalid in enumerate(bad):
            with self.subTest(case=i):
                self.assertRaises(ValueError, inspect_vag, invalid)
                self.assertRaises(ValueError, decode_vag, invalid)
                self.assertRaises(ValueError, encode_vag, invalid, bytes(560))
        for raw in (None, bytes(559), bytes(562), bytearray(560)):
            self.assertRaises(ValueError, encode_vag, data, raw)
