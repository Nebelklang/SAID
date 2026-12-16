"""Synthetic silence and isolated PCM impulses in memory, no game assets."""
import json
import unittest

from said.game.port_dat import inspect_dat, replace_dat


def table(*entries):
    return json.dumps({"Files": list(entries)}).encode()


FIRST = {"Name": "A.bin", "Offset": 0, "SizeBytes": 4}
LAST = {"Name": "B.bin", "Offset": 2048, "SizeBytes": 2}
DATA = bytes(4) + b"\x55" * 2044 + bytes(2) + b"\xaa\xbb"
META = table(FIRST, LAST)


class TestPortDat(unittest.TestCase):
    def test_byte_offsets_and_zero(self):
        self.assertEqual(inspect_dat(DATA, b"\xef\xbb\xbf" + META), [
            {"index": 0, "offset": 0, "size": 4, "name": "A.bin"},
            {"index": 1, "offset": 2048, "size": 2, "name": "B.bin"},
        ])
        self.assertEqual(replace_dat(DATA, META, {}), DATA)
        patched = replace_dat(DATA, META, {1: b"\x01\x00", 0: b"\x02\x00\x00\x00"})
        self.assertEqual(patched, b"\x02\x00\x00\x00" + DATA[4:2048] + b"\x01\x00\xaa\xbb")
        self.assertEqual(DATA[:4], bytes(4))

    def test_index_follows_json_order_and_adjacent_ranges(self):
        adjacent = dict(LAST, Offset=4)
        meta = table(adjacent, FIRST)
        self.assertEqual(replace_dat(bytes(6), meta, {0: b"\x01\x00"}), bytes(4) + b"\x01\x00")

    def test_invalid_tables(self):
        for bad in (
            b"", b"\xff", b"[]", b"null", b'{"Files":{},"Files":[]}', table(), table(None),
            META.replace(b'"Offset": 0', b'"Offset": 3, "Offset": 0'),
            b"[" * 2000 + b"]" * 2000, b" " * (2 * 1024 * 1024) + META,
            table({"Name": "a", "Offset": 0}), table(dict(FIRST, Extra=1)),
            table(FIRST, dict(LAST, Name="a.BIN")), table(dict(LAST, Offset=3), FIRST),
            table(FIRST, dict(LAST, Offset=0)), table(*([FIRST] * 16385)),
        ):
            with self.assertRaises(ValueError):
                inspect_dat(DATA, bad)
        for key, values in {
            "Name": ["", None, "..", "../a", "a\\b", "D:a", "a\x00", "a" * 256],
            "Offset": [-1, True, 0.0, "0", len(DATA) - 3],
            "SizeBytes": [0, -1, False, 4.0, "4", len(DATA) + 1],
        }.items():
            for value in values:
                with self.assertRaises(ValueError):
                    inspect_dat(DATA, table(dict(FIRST, **{key: value})))

    def test_invalid_replacements(self):
        for bad in (None, [], {-1: bytes(2)}, {True: bytes(2)}, {2: bytes(2)}, {"1": bytes(2)},
                    {0: bytes(4), 1: bytes(3)}, {0: bytes(3)}, {1: bytearray(2)}, {1: "xx"}):
            with self.assertRaises(ValueError):
                replace_dat(DATA, META, bad)
        with self.assertRaises(ValueError):
            replace_dat(DATA, table(FIRST, dict(LAST, Offset=2)), {})
