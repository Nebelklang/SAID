"""Synthetic nonmusical PCM impulses, no game assets or filesystem access."""
import struct
import unittest

from said.game.port_afs import inspect_afs, replace_afs


def archive(pointer=32):
    data = bytearray(0x2000)
    # Index order differs from physical order and contains an unused slot.
    struct.pack_into("<4s7I", data, 0, b"AFS\0", 3, 4096, 4, 0, 0, 2048, 6)
    struct.pack_into("<3h", data, 2048, 0, 20, 0)
    struct.pack_into("<2h", data, 4096, -8, 0)
    data[4100:4104] = b"keep"
    if pointer is not None:
        struct.pack_into("<II", data, pointer, 6144, 144)
        for i, size in enumerate((4, 0, 6)):
            name = b"voice.pcm" if size else b""
            struct.pack_into("<32s6HI", data, 6144 + 48 * i, name, 2006, 2, 1, 0, 0, 0, size)
    return bytes(data)


def changed(raw, offset, value):
    return raw[:offset] + value + raw[offset + len(value):]


class AfsTests(unittest.TestCase):
    def test_directory_variants_preserve_metadata_and_holes(self):
        for pointer in (None, 32, 2040):
            raw = archive(pointer)
            name = None if pointer is None else "voice.pcm"
            self.assertEqual(inspect_afs(raw), [
                dict(index=0, offset=4096, size=4, name=name),
                dict(index=1, offset=0, size=0, name=None),
                dict(index=2, offset=2048, size=6, name=name)])
            a, b = struct.pack("<hh", 5, 0), struct.pack("<hhh", 0, -7, 0)
            self.assertEqual(replace_afs(raw, {0: a}), changed(raw, 4096, a))
            out = replace_afs(raw, {0: a, 2: b})
            self.assertEqual(out, changed(changed(raw, 4096, a), 2048, b))
            self.assertEqual(inspect_afs(out), inspect_afs(raw))
            self.assertIs(replace_afs(out, {0: a}), out)
            self.assertIs(replace_afs(raw, {}), raw)

    def test_invalid_changes(self):
        raw = archive()
        for bad in (None, [], {1: b""}, {-1: b"abcd"}, {3: b"abcd"}, {False: b"abcd"},
                    {"0": b"abcd"}, {0: bytearray(4)}, {0: bytes(3)}, {0: bytes(5)},
                    {0: bytes(4), 2: bytes(7)}):
            with self.assertRaises(ValueError):
                replace_afs(raw, bad)

    def test_bad_directory_and_slot_bounds(self):
        raw = archive()
        for offset, value in ((4, 0), (4, 0xffffffff), (8, 0), (8, 2048), (8, 8192),
                              (12, 2049), (20, 1), (28, 2049), (32, 4096), (32, 0),
                              (36, 0), (36, 143), (36, 145), (2040, 6144)):
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                inspect_afs(changed(raw, offset, struct.pack("<I", value)))
        for bad in (None, bytearray(raw), raw[:7], raw[:31], raw[:6287],
                    b"AFS0" + raw[4:], b"AFS2" + raw[4:], changed(raw, 6144, b"a\0b")):
            with self.assertRaises(ValueError):
                replace_afs(bad, {})
