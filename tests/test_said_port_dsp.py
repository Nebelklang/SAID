"""Synthetic nonmusical PCM, without disk access or playback."""
import math
import random
import struct
import unittest

from said.game.port_dsp import decode_dsp, encode_dsp, inspect_dsp


def template(frames=280, rate=32000):
    blocks = (frames + 13) // 14
    nibbles = frames + 2 * blocks
    data = bytearray(96 + blocks * 8)
    struct.pack_into(">IIIHHIII", data, 0, frames, nibbles, rate, 0, 0, 2, nibbles - 1, 2)
    struct.pack_into(">16h", data, 28, 0, 0, 2048, 0, 1024, 0, 3072, -1024,
                     1536, 0, 1792, 0, 0, 1024, 1024, 512)
    return bytes(data)


def noise():
    rng = random.Random(115)
    value = 0
    values = []
    for _ in range(280):
        value = (value * 7) // 8 + rng.randint(-2400, 2400)
        values.append(value)
    return values


def quality(values):
    data = template(len(values))
    fmt = f"<{len(values)}h"
    decoded = struct.unpack(fmt, decode_dsp(encode_dsp(data, struct.pack(fmt, *values))))
    errors = [abs(a - b) for a, b in zip(values, decoded)]
    mse = sum(e * e for e in errors) / len(values)
    snr = 10 * math.log10(sum(x * x for x in values) / len(values) / mse) if mse else math.inf
    return snr, math.sqrt(mse), max(errors)


class DspTests(unittest.TestCase):
    def test_fixed_vector_nibbles_and_history(self):
        raw = bytearray(template(16))
        raw[63] = raw[96] = 0x11
        raw[97] = 0x7f
        raw[104:106] = b"\x10\x81"
        struct.pack_into(">hh", raw, 64, 3, 0)
        self.assertEqual(struct.unpack("<16h", decode_dsp(bytes(raw))), (17,) + (15,) * 13 + (7, 8))

    def test_second_coefficient_rounding_and_saturation(self):
        raw = bytearray(template(2))
        raw[63] = raw[96] = 0x60
        struct.pack_into(">hh", raw, 64, -3, 3)
        self.assertEqual(decode_dsp(bytes(raw)), struct.pack("<hh", 2, -1))
        raw[63] = raw[96] = 0x0d
        raw[97] = 0x78
        self.assertEqual(decode_dsp(bytes(raw)), struct.pack("<hh", 32767, -32768))

    def test_exact_residual_and_state_update(self):
        raw = template(14)
        samples = struct.pack("<14h", *([1000] * 14))
        # A nonzero initial history allows the second predictor to encode a constant exactly.
        old = bytearray(raw)
        struct.pack_into(">h", old, 64, 1000)
        result = encode_dsp(bytes(old), samples)
        self.assertEqual(result[96], 0x10)
        self.assertEqual(result[62:64], b"\0\x10")
        self.assertEqual(result[:62], old[:62])
        self.assertEqual(result[64:96], old[64:96])
        self.assertEqual(decode_dsp(result), samples)

    def test_lengths_and_last_nibble(self):
        for frames in (1, 2, 13, 14, 15, 27, 28, 29, 280):
            raw = bytearray(template(frames, 22050))
            used = 96 + (frames + 1) // 2 + (frames + 13) // 14
            if frames % 2:
                raw[used - 1] = 5
            for data in (bytes(raw), bytes(raw[:used]), bytes(raw) + bytes(-len(raw) % 32)):
                self.assertEqual(inspect_dsp(data), {"frames": frames, "rate": 22050, "channels": 1})
                pcm = bytes(frames * 2)
                self.assertEqual(decode_dsp(data), pcm)
                self.assertEqual(encode_dsp(data, pcm), data)

    def test_known_encoding_and_zero_initial_address(self):
        raw = bytearray(template(4))
        raw[24:60] = bytes(36)
        pcm = struct.pack("<4h", 14, -16, -2, 0)
        encoded = encode_dsp(bytes(raw), pcm)
        self.assertEqual(encoded[96:99], b"\x01\x78\xf0")
        self.assertEqual(encoded[62:64], b"\0\1")
        self.assertEqual(decode_dsp(encoded), pcm)

    def test_quality(self):
        snr, rms, peak = quality(noise())
        self.assertGreater(snr, 22)
        self.assertLess(rms, 220)
        self.assertLess(peak, 600)

    def test_invalid_headers_and_payloads(self):
        data = template()
        for pos, byte in ((0, 1), (4, 1), (8, 1), (13, 1), (15, 1), (24, 1),
                          (61, 1), (63, 1), (69, 1), (75, 2), (104, 0x80)):
            with self.assertRaises(ValueError):
                decode_dsp(data[:pos] + bytes([byte]) + data[pos + 1:])
        for bad in (None, b"", data[:95], data[:-1], data + b"x", bytearray(data)):
            with self.assertRaises(ValueError):
                inspect_dsp(bad)
        for bad in (None, b"", bytes(559), bytes(561), bytearray(560)):
            with self.assertRaises(ValueError):
                encode_dsp(data, bad)
