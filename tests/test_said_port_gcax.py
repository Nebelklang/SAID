"""Metadata fixtures only. No audio decoding, game data or disk access."""
import struct
import unittest

from said.game.port_gcax import inspect_gcax


def bank(two=True):
    blob = bytearray(0x500)
    blob[:8] = b"gcaxDTPK"
    blob[0x400:0x408] = b"gcaxPCMD"
    # Two entries: descriptions at 0x294, index at 0x344, end at 0x3d0.
    info, table, end = (0x294, 0x344, 0x3e0) if two else (0x28c, 0x2fc, 0x360)
    for pos, value in ((12, len(blob)), (16, end + 32), (24, 96), (28, 0x400),
                       (0xa8, info), (0xb8, table), (0xbc, end), (table, int(two)),
                       (0x408, 0x024a0100), (0x40c, 64)):
        struct.pack_into(">I", blob, pos, value)
    blob[0x27c] = blob[info + 17] = int(two)
    # Reverse physical order to check that the index does not follow offsets.
    entries = [(48, 16, 44100), (32, 8, 32000)] if two else [(32, 8, 44100)]
    for i, (offset, size, rate) in enumerate(entries):
        pos = table + 4 + i * 68
        struct.pack_into(">III", blob, pos, offset, 2, size * 2 - 1)
        struct.pack_into(">I", blob, pos + 56, 512)
        struct.pack_into(">H", blob, pos + 60, rate)
        struct.pack_into(">I", blob, pos + 64, size)
    return bytes(blob)


class GcaxTests(unittest.TestCase):
    def test_absolute_offsets_rate_and_order(self):
        self.assertEqual(inspect_gcax(bank(False)), [
            {"index": 0, "offset": 0x420, "size": 8, "rate": 44100}])
        self.assertEqual(inspect_gcax(bank()), [
            {"index": 0, "offset": 0x430, "size": 16, "rate": 44100},
            {"index": 1, "offset": 0x420, "size": 8, "rate": 32000}])

    def test_invalid_or_truncated(self):
        raw = bank()
        for bad in (None, bytearray(raw), b"", b"DTPK" + raw[4:], raw[:-1], raw + b"x"):
            with self.assertRaises(ValueError):
                inspect_gcax(bad)

    def test_offsets_into_padding_are_not_audio(self):
        raw = bytearray(bank())
        struct.pack_into(">I", raw, 0x38c, 64)
        with self.assertRaises(ValueError):
            inspect_gcax(bytes(raw))

    def test_sections_and_ranges(self):
        for pos, value in ((16, 0), (24, 0), (28, 0xffffffff), (0xa8, 0xffffffff),
                           (0xb8, 0x400), (0xbc, 0), (0x344, 0xffffffff), (0x344, 0),
                           (0x27c, 0), (0x2a5, 0), (0x408, 0),
                           (0x400, 0), (0x40c, 96), (0x40c, 0xffffffff), (0x348, 24),
                           (0x348, 32), (0x348, 56), (0x348, 41), (0x34c, 1),
                           (0x350, 29), (0x384, 0), (0x388, 0), (0x388, 0xffffffff),
                           (0x38c, 48)):
            raw = bytearray(bank())
            struct.pack_into(">I", raw, pos, value)
            with self.subTest(pos=pos, value=value), self.assertRaises(ValueError):
                inspect_gcax(bytes(raw))
