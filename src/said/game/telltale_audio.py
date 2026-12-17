"""Bounded Telltale NIBM speech and Vorbis adapters, plus read-only archive indices.

Format references: bgbennyboy/Telltale-Speech-Extractor (uTelltaleAudioManager.pas),
Telltale-Modding-Group/ttarch-docs, RFC 3533 and the Speex Ogg mapping.
Never infer spoken content from an AUD container or a file extension.
"""
import array
import hashlib
import io
import math
import os
from pathlib import Path
import shutil
import struct
import wave
import zlib

from said.core.jobs import atomic_new
from said.core.pack_catalog import plain_path
from said.dialogue.readers import _bounded_output
from said.review.audio import _wave_parts
from said.review.files import _identity

MAX_BYTES = 16 << 20
MAX_SAMPLES = 24_000_000
_VOICE = b"NIBM\x01\0\0\0\x0f\0\0\0class VoiceData\xdd\xbd\x08\xd4"
_AUDIO = (b"NIBM\x02\0\0\0\x0f\0\0\0class AudioData\x77\x06\x3a\xa9"
          b"\x1a\0\0\0struct AudioData::Streamed\x2c\x43\x5e\x94")
_COMMENT = b"\x1e\0\0\0Encoded with Speex speex-1.0.4\0\0\0\0"
# Culture Shock only. Public legacy file-format parameter, not the generic
# profile or a list of profiles to try. Check the exact packet before use.
_CULTURE = bytes.fromhex("92CA9A8185E46473A3BFD6D17FC6CB88995B80D8AAC297E79651A0A89AD9AE95D7766280B4C4A6B9D6ECA99C6885B3DC92C49E64A0A392")
_COMMENT_SHA = "2930c3d3fdcc4df420f3aac0050204cbcf4d51b79e1d399d61b3e4f2a4049715"


def _require(ok, reason="invalid_telltale"):
    if not ok:
        raise ValueError(reason)


def _swap(data):
    words = array.array("I")
    words.frombytes(data)
    words.byteswap()
    return words.tobytes()


def _transform(encrypt=False):
    """Legacy files store complete cipher blocks with little-endian words."""
    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
        from cryptography.hazmat.primitives.ciphers import Cipher, modes
    except ImportError:
        try:
            from Crypto.Cipher import Blowfish
        except ImportError as exc:
            raise ValueError("telltale_codec_missing") from exc
        cipher = Blowfish.new(_CULTURE, Blowfish.MODE_ECB)
        update = cipher.encrypt if encrypt else cipher.decrypt
    else:
        cipher = Cipher(Blowfish(_CULTURE), modes.ECB())
        update = (cipher.encryptor() if encrypt else cipher.decryptor()).update

    def apply(data):
        end = len(data) // 8 * 8
        return _swap(update(_swap(data[:end]))) + data[end:]
    return apply


def is_voice_header(data: bytes) -> bool:
    """Candidate from a 60-byte prefix. The full packet table is checked separately."""
    if len(data) < 60 or not data.startswith(_VOICE) or data[31] not in b"01":
        return False
    seconds, size, frame, rate, mode, table, count = struct.unpack_from("<f6I", data, 32)
    return ((frame, rate, mode) == (640, 32000, 2) and 2 <= count <= 1 + MAX_SAMPLES // frame
            and table == 8 + count * 4 and 38 < size <= MAX_BYTES - 52 - table
            and math.isclose(seconds, count / 50, abs_tol=.0001))


def _voice(data, profile):
    _require(is_voice_header(data))
    size, _, _, _, table, count = struct.unpack_from("<6I", data, 36)
    start = 52 + table
    _require(start + size == len(data))
    offsets = struct.unpack_from(f"<{count}I", data, 60) + (size,)
    _require(offsets[:2] == (0, 38) and all(0 < b - a <= 254 for a, b in zip(offsets, offsets[1:])))
    comment = data[start:start+38]
    protected = data[31] == ord("1")
    if protected:
        _require(profile in (None, "sammax101") and hashlib.sha256(comment).hexdigest() == _COMMENT_SHA,
                 "telltale_profile")
    else:
        _require(profile is None and comment == _COMMENT, "telltale_profile")
    # Speex's in-band stereo request is not a mono sample.
    _require(data[start+38] != 0x74, "unsupported_telltale")
    return dict(format="vox", codec="speex", channels=1, rate=32000,
                frames=(count - 1) * 640, bytes=len(data),
                profile="sammax101" if protected else None), start, offsets


# Ogg uses the non-reflected CRC polynomial, with both initial and final XOR zero.
_REVERSE = bytes(int(f"{n:08b}"[::-1], 2) for n in range(256))


def _crc(page):
    reflected = zlib.crc32(page.translate(_REVERSE), 0xffffffff) ^ 0xffffffff
    return reflected.to_bytes(4, "big").translate(_REVERSE)


def _pages(data):
    pos = 0
    serial = None
    sequence = 0
    ended = False
    while pos < len(data):
        _require(not ended and sequence < 65536 and len(data) - pos >= 27)
        magic, version, flags, granule, stream, seq, crc, count = struct.unpack_from("<4sBBqII4sB", data, pos)
        if serial is None:
            serial = stream
        _require(magic == b"OggS" and not version and flags < 8 and bool(flags & 2) == (pos == 0)
                 and stream == serial and seq == sequence and pos + 27 + count <= len(data))
        lacing = data[pos+27:pos+27+count]
        body = pos + 27 + count
        end = body + sum(lacing)
        _require(end <= len(data) and _crc(data[pos:pos+22] + bytes(4) + data[pos+26:end]) == crc)
        yield granule, lacing, data[body:end]
        sequence += 1
        pos, ended = end, bool(flags & 4)
    _require(ended)


def _audio(data):
    _require(len(data) >= 184 and data.startswith(_AUDIO))
    channels, bits, rate, speed, align, kind, _, duplicate = struct.unpack_from("<HHIIHHII", data, 102)
    _require(channels in (1, 2) and bits == 16 and align == channels * 2 and kind == 1
             and 8000 <= rate <= 96000 and speed == duplicate == rate * align)
    pages = _pages(data[126:])
    _, lacing, head = next(pages)
    _require(lacing == b"\x1e" and head.startswith(b"\x01vorbis" + bytes(4))
             and struct.unpack_from("<BI", head, 11) == (channels, rate))
    frames = 0
    for frames, _, _ in pages:
        pass
    _require(0 < frames <= MAX_SAMPLES // channels)
    return dict(format="aud", codec="vorbis", channels=channels, rate=rate,
                frames=frames, bytes=len(data), profile=None)


def probe(data: bytes, *, profile=None) -> dict | None:
    """Validate the complete native structure, without invoking a decoder."""
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        return None
    try:
        if data.startswith(_VOICE):
            return _voice(data, profile)[0]
        if data.startswith(_AUDIO) and profile is None:
            return _audio(data)
    except (ValueError, struct.error, StopIteration):
        return None
    return None


def _speech_packet(packet, *, native=False):
    """Keep every coded bit. Adapt only the alignment bits after one UWB frame.

    The legacy writer terminates five spare bits with 01110, which FFmpeg's
    libspeex decoder reads as another frame instead of the Ogg terminator 01111.
    Speex NB and sideband allocations include their mode tags (Xiph modes.c,
    modes_wb.c). Count both sidebands before considering padding.
    """
    nb = packet[0] >> 3
    _require(1 <= nb <= 8)
    bits = (0, 43, 119, 160, 220, 300, 364, 492, 79)[nb]
    word = int.from_bytes(packet, "big")
    for maximum in (12, 9):
        shift = len(packet) * 8 - bits - 4
        _require(shift >= 0)
        band = (word >> shift) & 15
        _require(8 <= band <= maximum)
        bits += (4, 36, 112, 192, 352)[band - 8]
    spare = len(packet) * 8 - bits
    _require(0 <= spare <= 8)
    padded = ((1 << (spare - 1)) - 1) if spare else 0
    _require((word & ((1 << spare) - 1)) in (padded, padded & ~1))
    payload = word >> spare
    if native:
        spare = 8 - bits % 8
        padded = ((1 << (spare - 1)) - 1) & ~1
    return ((payload << spare) | padded).to_bytes((bits + spare) // 8, "big")


def _ogg_voice(data, info, start, offsets):
    transform = _transform() if info["profile"] else None
    _require(not transform or transform(data[start:start+38]) == _COMMENT, "telltale_profile")
    stream = bytearray()

    def page(number, flags, samples, packets):
        lengths = bytes(map(len, packets))
        head = struct.pack("<4sBBqII4xB", b"OggS", 0, flags, samples, 1, number, len(lengths))
        raw = head + lengths + b"".join(packets)
        stream.extend(raw[:22] + _crc(raw) + raw[26:])

    header = struct.pack("<8s20s13i", b"Speex   ", b"1.0.4", 1, 80, 32000, 2, 4, 1, -1, 640, 1, 1, 0, 0, 0)
    page(0, 2, 0, [header])
    page(1, 0, 0, [_COMMENT])
    packets = []
    for i in range(1, len(offsets) - 1):
        packet = data[start+offsets[i]:start+offsets[i+1]]
        packets.append(_speech_packet(transform(packet) if transform and i % 64 == 0 else packet))
        last = i == len(offsets) - 2
        if last or len(packets) == 50:
            page(2 + (i - 1) // 50, 4 if last else 0, i * 640, packets)
            packets.clear()
    return bytes(stream)


def _ffmpeg(data, options, limit):
    exe = shutil.which("ffmpeg")
    _require(exe, "ffmpeg_missing")
    try:
        return _bounded_output([exe, "-hide_banner", "-v", "error", "-nostdin", "-xerror",
                                "-protocol_whitelist", "pipe", *options, "pipe:1"],
                               limit, 40, chunks=(data,))
    except (ValueError, OSError) as exc:
        raise ValueError("telltale_codec_failed") from exc


def decode(data: bytes, *, profile=None) -> bytes:
    """Return one bounded PCM16 WAV. No inferred voice assignment or disk output."""
    _require(isinstance(data, bytes) and len(data) <= MAX_BYTES)
    if data.startswith(_VOICE):
        info, start, offsets = _voice(data, profile)
        ogg = _ogg_voice(data, info, start, offsets)
        opts = ["-c:a", "libspeex"]
    else:
        info = probe(data, profile=profile)
        _require(info)
        ogg = data[126:]
        # Keep the complete last Vorbis block. Trim it at the exact EOS granule.
        opts = ["-flags2", "+skip_manual", "-c:a", "libvorbis"]
    length = info["frames"] * info["channels"] * 2
    pcm = _ffmpeg(ogg, ["-f", "ogg", *opts, "-i", "pipe:0", "-map", "0:a:0", "-f", "s16le"],
                  length + (32768 if info["format"] == "aud" else 0))
    _require(len(pcm) >= length, "telltale_length")
    result = io.BytesIO()
    with wave.open(result, "wb") as w:
        w.setparams((info["channels"], 2, info["rate"], 0, "NONE", ""))
        w.writeframes(pcm[:length])
    return result.getvalue()


def encode(template: bytes, wav: bytes, *, profile=None) -> bytes:
    """Lossy VOX review candidate with the identical grid. No file writes or game approval.

    libspeex 1.2 UWB has 349 samples encoder lookahead plus 160 samples of
    synthesis delay. Supply one extra frame and discard its packet. Refuse an
    encoder whose timing, packet count or bitstream mode differs.
    """
    _require(isinstance(template, bytes) and len(template) <= MAX_BYTES and
             isinstance(wav, bytes) and len(wav) <= 2 * MAX_SAMPLES + MAX_BYTES)
    info, _, offsets = _voice(template, profile)
    tag, channels, rate, bits, _, pcm = _wave_parts(wav, strict=True, require_pcm16=True, chunks=[])
    _require((tag, channels, rate, bits, len(pcm)) == (1, 1, 32000, 16, 2 * info["frames"]),
             "telltale_grid")
    lookahead, frame = 349, 640
    delay = lookahead + 160
    ogg = _ffmpeg(bytes((frame - delay) * 2) + pcm + bytes(delay * 2),
                  ["-f", "s16le", "-ar", "32000", "-ac", "1", "-i", "pipe:0",
                   "-c:a", "libspeex", "-frames_per_packet", "1", "-cbr_quality", "10",
                   "-f", "ogg"], MAX_BYTES)
    pages = _pages(ogg)
    _, lengths, head = next(pages)
    _require(lengths == b"\x50" and head.startswith(b"Speex   ") and
             struct.unpack_from("<4I", head, 36) == (32000, 2, 4, 1) and
             struct.unpack_from("<3I", head, 56) == (640, 0, 1), "telltale_grid")
    _require(next(pages, None) is not None, "telltale_grid")
    transform = _transform(True) if info["profile"] else None
    packets = []
    granule = 0
    for granule, lengths, body in pages:
        start = 0
        for size in lengths:
            _require(0 < size < 255, "telltale_grid")
            packet = _speech_packet(body[start:start+size], native=True) if packets else _COMMENT
            if transform and len(packets) % 64 == 0:
                packet = transform(packet)
            packets.append(packet)
            start += size
    _require(len(packets) == len(offsets) - 1 and granule == info["frames"] + frame - lookahead,
             "telltale_grid")
    result = bytearray(template[:60])
    total = 0
    for packet in packets:
        result.extend(struct.pack("<I", total))
        total += len(packet)
    struct.pack_into("<I", result, 36, total)
    result.extend(b"".join(packets))
    result = bytes(result)
    _require(len(decode(result, profile=profile)) == len(pcm) + 44, "telltale_grid")
    return result


_INVERT = bytes(range(255, -1, -1))


def mbin_payload(data: bytes, *, encrypt=False) -> bytes:
    """Transform a Culture Shock MBIN member, retaining its four-byte type.

    The three legacy layouts share a 128-byte cadence (TTG-Tools, Methods.cs).
    The caller must bind the game edition and validate the inner resource.
    """
    _require(isinstance(data, bytes) and 4 <= len(data) <= MAX_BYTES and type(encrypt) is bool
             and int.from_bytes(data[:4], "little") in (0xFB4A1764, 0xEB794091, 0x64AFDEFB),
             "unsupported_mbin")
    output = bytearray(data)
    transform = _transform(encrypt)
    for i in range((len(data) - 4) // 128):
        begin = 4 + i * 128
        end = begin + 128
        if i % 32 == 0:
            output[begin:end] = transform(data[begin:end])
        elif i % 80:
            output[begin:end] = data[begin:end].translate(_INVERT)
    return bytes(output)


def _label(raw):
    """Archive paths are identifiers only. No path joins or filesystem extraction."""
    _require(0 < len(raw) <= 512, "invalid_archive")
    name = raw.decode("utf-8").replace("\\", "/")
    _require(name.isprintable() and ":" not in name
             and all(part not in ("", ".", "..") and not part.endswith((".", " "))
                     for part in name.split("/")), "unsafe_member")
    return name


def _read(stream, n):
    _require(0 <= n <= MAX_BYTES, "invalid_archive")
    data = stream.read(n)
    _require(len(data) == n, "invalid_archive")
    return data


def _legacy_index(stream, header, size, profile, edit=None):
    version, protected, scheme, length = struct.unpack_from("<4I", header)
    _require(version == 2 and scheme == 2 and protected in (0, 1), "unsupported_archive")
    _require(24 <= length <= size - 16, "invalid_archive")
    stream.seek(16)
    raw = _read(stream, length)
    if protected:
        _require(profile == "sammax101", "telltale_profile")
        raw = _transform()(raw)
    # The locator strings before the file list describe the build environment.
    # Skip them entirely, especially absolute paths from the original builder.
    table = io.BytesIO(raw)

    def number():
        return int.from_bytes(_read(table, 4), "little")

    dirs = number()
    _require(dirs <= 4096, "invalid_archive")
    for _ in range(dirs):
        length_hint = number()
        _require(length_hint <= 4096, "invalid_archive")
        _read(table, length_hint)
    count = number()
    _require(0 < count <= 100_000, "invalid_archive")
    rows = []
    positions = {}
    for _ in range(count):
        name_length = number()
        _require(0 < name_length <= 512, "invalid_archive")
        name = _label(_read(table, name_length))
        if edit is not None:
            positions[name] = table.tell() + 4
        reserved, offset, n = struct.unpack("<III", _read(table, 12))
        _require(reserved == 0, "invalid_archive")
        rows.append((name, offset, n))
    _require(table.tell() == length - 16 and number() == length + 4
             and number() == size - length - 16, "invalid_archive")
    if edit is not None:
        # Leave unknown tail variants read-only. The two retail indices use
        # different rotations of the repeated sentinel after the data length.
        _require(raw[-8:] in (bytes(8), bytes.fromhex("fecefaed") * 2, bytes.fromhex("faedfece") * 2),
                 "unsupported_archive")
        edit.update(table=bytearray(raw), positions=positions, header=header[:16], protected=protected)
    return 16 + length, rows


def _nctt_index(stream, header, size, edit=None):
    # Plain, uncompressed TTARCH2. The total name table may span 64 KiB pages.
    declared, version, name_bytes, count = struct.unpack_from("<Q4sII", header, 4)
    _require(version == b"4ATT", "unsupported_archive")
    _require(declared == size - 12 and 0 < count <= 100_000
             and 0 < name_bytes <= MAX_BYTES and name_bytes % 65536 == 0, "invalid_archive")
    records = _read(stream, count * 28)
    names = _read(stream, name_bytes)
    rows = []
    positions = {}
    for _, offset, n, flags, page, index in struct.iter_unpack("<QQIIHH", records):
        pos = page * 65536 + index
        _require(pos < name_bytes and (not pos or not names[pos-1]), "invalid_archive")
        end = names.find(b"\0", pos, pos + 513)
        _require(end > pos, "invalid_archive")
        name = _label(names[pos:end])
        if edit is not None:
            _require(not flags, "unsupported_archive")
            positions[name] = 28 * len(rows) + 8
        rows.append((name, offset, n))
    if edit is not None:
        edit.update(table=bytearray(records), positions=positions, header=header, names=names)
    return stream.tell(), rows


def _profile(path, profile):
    if profile is None and path.name.lower() in ("sammax101_english.ttarch", "sammax101_german.ttarch"):
        return "sammax101"
    return profile


def _index(stream, size, profile, edit=None):
    head = _read(stream, 24)
    if head[:4] == b"NCTT":
        base, rows = _nctt_index(stream, head, size, edit)
    else:
        base, rows = _legacy_index(stream, head, size, profile, edit)
    _require(len({name.casefold() for name, _, _ in rows}) == len(rows), "ambiguous_member")
    end = 0
    for _, offset, length in sorted(rows, key=lambda row: row[1]):
        _require(0 < length and end <= offset and offset + length <= size - base, "invalid_archive")
        if edit is not None:
            _require(offset == end, "unsupported_archive")
        end = offset + length
    if edit is not None:
        _require(base + end == size, "unsupported_archive")
        edit["base"] = base
    return [dict(name=name, offset=base + offset, size=length) for name, offset, length in rows]


def _archive(path, profile, entry):
    initial = _identity(plain_path(path))
    with path.open("rb") as stream:
        opened = _identity(os.fstat(stream.fileno()))
        _require(opened[:4] == initial[:4], "archive_changed")
        index = _index(stream, opened[2], _profile(path, profile))
        result = index
        if entry is not None:
            match = next((item for item in index if item == entry), None)
            _require(match is not None and match["size"] <= MAX_BYTES, "invalid_member")
            stream.seek(match["offset"])
            result = _read(stream, match["size"])
        _require(opened == _identity(os.fstat(stream.fileno())) and initial == _identity(plain_path(path)),
                 "archive_changed")
        return result


def archive_index(path: Path, *, profile=None) -> list[dict]:
    """Absolute byte spans. Resource-specific encoding inside a member is retained."""
    return _archive(path, profile, None)


def read_entry(path: Path, entry: dict, *, profile=None) -> bytes:
    """Revalidate the index before reading one bounded member. No arbitrary offsets."""
    _require(type(entry) is dict, "invalid_member")
    return _archive(path, profile, entry)


def _rewrite_index(edit, index, physical, changes):
    """Keep the original record order, IDs, strings, build metadata and padding."""
    header, table = edit["header"], edit["table"]
    modern = "names" in edit
    expected = {}
    offset = 0
    for row in physical:
        name = row["name"]
        size = len(changes[name]) if name in changes else row["size"]
        if not modern:
            _require(offset + size <= 0xffffffff, "archive_too_large")
        struct.pack_into("<QI" if modern else "<II", table, edit["positions"][name], offset, size)
        expected[name] = dict(name=name, offset=edit["base"] + offset, size=size)
        offset += size
    total = edit["base"] + offset
    if modern:
        prefix = header[:4] + struct.pack("<Q", total - 12) + header[12:] + table + edit["names"]
    else:
        struct.pack_into("<I", table, len(table) - 12, offset)
        prefix = header + (_transform(True)(table) if edit["protected"] else table)
    _require(len(prefix) == edit["base"], "invalid_archive")
    return prefix, total, [expected[row["name"]] for row in index]


def _blocks(stream, physical, changes):
    for row in physical:
        replacement = changes.get(row["name"])
        if replacement is not None:
            yield replacement
            continue
        stream.seek(row["offset"])
        remaining = row["size"]
        while remaining:
            block = _read(stream, min(remaining, 1 << 20))
            yield block
            remaining -= len(block)


def replace_members(source: Path, replacements: dict[str, bytes], output: Path, *, profile=None) -> dict:
    """Rebuild a supported, contiguous archive into an exclusively new file.

    Replacement payloads are complete, already encoded native members. This
    verifies the directory and all file bytes, not in-game resource semantics.
    """
    _require(type(replacements) is dict and 0 < len(replacements) <= 100_000, "invalid_member")
    changes = replacements.copy()
    _require(all(type(name) is str and type(raw) is bytes and 0 < len(raw) <= MAX_BYTES
                 for name, raw in changes.items()), "invalid_member")
    _require(output.name and ":" not in output.name and not output.name.endswith((" ", ".")),
             "invalid_destination")
    plain_path(output.parent, directory=True)
    if os.path.lexists(output):
        raise FileExistsError(output)
    profile = _profile(source, profile)
    initial = _identity(plain_path(source))
    with source.open("rb") as stream:
        opened = _identity(os.fstat(stream.fileno()))
        _require(opened[:4] == initial[:4], "archive_changed")
        edit = {}
        index = _index(stream, opened[2], profile, edit)
        _require(changes.keys() <= edit["positions"].keys(), "invalid_member")
        physical = sorted(index, key=lambda row: row["offset"])
        prefix, total, expected = _rewrite_index(edit, index, physical, changes)
        _require(shutil.disk_usage(output.parent).free >= total, "insufficient_disk_space")
        digest = hashlib.sha256()

        def write_verified(stage):
            with stage.open("xb") as target:
                target.write(prefix)
                for block in _blocks(stream, physical, changes):
                    target.write(block)
                target.flush()
                os.fsync(target.fileno())
                stamp = _identity(os.fstat(target.fileno()))
            _require(stamp[2] == total, "archive_verification")
            with stage.open("rb") as check:
                verified = _identity(os.fstat(check.fileno()))
                _require(verified[:3] == stamp[:3] and _index(check, total, profile) == expected,
                         "archive_verification")
                check.seek(0)
                _require(check.read(len(prefix)) == prefix, "archive_verification")
                digest.update(prefix)
                # Independent pass over every original span, including those
                # that moved. Verify each replacement against its caller bytes.
                for block in _blocks(stream, physical, changes):
                    _require(_read(check, len(block)) == block, "archive_verification")
                    digest.update(block)
                _require(check.tell() == total and _identity(os.fstat(check.fileno())) == verified
                         and _identity(plain_path(stage))[:4] == verified[:4], "archive_verification")
            _require(opened == _identity(os.fstat(stream.fileno())) and initial == _identity(plain_path(source)),
                     "archive_changed")

        atomic_new(output, write_verified)
    return dict(members=len(index), replaced=len(changes), bytes=total, sha256=digest.hexdigest())
