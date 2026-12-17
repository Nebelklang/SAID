"""Synthetic nonmusical fixtures only. No game installation or network needed."""
import hashlib
import io
import shutil
import struct
import subprocess
import wave

import pytest

from said.game import telltale_audio as tt


def _voice(n=8, protected=False):
    first = tt._transform(True)(tt._COMMENT) if protected else tt._COMMENT
    # Mode 1 NB + two mode 1 sidebands, with the old writer's five padding bits.
    packet = ((1 << 115) | (9 << 73) | (9 << 37) | 14).to_bytes(15, "big")
    payload = first + packet * (n - 1)
    return (tt._VOICE + (b"1" if protected else b"0") +
            struct.pack("<f6I", n / 50, len(payload), 640, 32000, 2, 8 + n * 4, n) +
            struct.pack(f"<{n}I", 0, *(38 + 15 * i for i in range(n - 1))) + payload)


def _pcm(frames, rate=32000):
    raw = bytearray(frames * 2)
    if frames > 3000:
        struct.pack_into("<hhh", raw, 2 * 1700, -25000, 16000, 21000)
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", ""))
        stream.writeframes(raw)
    return out.getvalue()


def _tools(codec):
    if not shutil.which("ffmpeg"):
        pytest.skip("Optional FFmpeg not installed")
    for option in ("-decoders", "-encoders"):
        if codec not in subprocess.check_output(["ffmpeg", "-v", "error", option]):
            pytest.skip("Optional FFmpeg codec not installed")


def _legacy_library():
    try:
        tt._transform()
    except ValueError as exc:
        if str(exc) != "telltale_codec_missing":
            raise
        pytest.skip("Optional legacy format library absent")


def test_voice_table():
    raw = _voice()
    assert tt.is_voice_header(raw[:60])
    assert not tt.is_voice_header(raw[:59])
    assert tt.probe(raw) == dict(format="vox", rate=32000, channels=1, frames=7*640,
                                 codec="speex", bytes=len(raw), profile=None)
    assert tt.probe(raw, profile="sammax101") is None
    for bad in (raw[:-1], raw + b"x", raw[:31] + b"1" + raw[32:], raw[:60] + b"\1" + raw[61:],
                raw[:56] + bytes(4) + raw[60:], raw[:44] + bytes(4) + raw[48:],
                raw[:68] + bytes(4) + raw[72:]):
        assert tt.probe(bad) is None
        with pytest.raises(ValueError):
            tt.decode(bad)
    with pytest.raises(ValueError, match="telltale_grid"):
        tt.encode(raw, _pcm(7*640, 16000))
    with pytest.raises(ValueError, match="telltale_grid"):
        tt.encode(raw, _pcm(7*640 - 1))


def test_padding_and_truncation():
    packet = _voice()[-15:]
    assert tt._speech_packet(packet) == packet[:-1] + b"\x0f"
    assert tt._speech_packet(tt._speech_packet(packet), native=True) == packet
    for bad in (packet[:-1], packet + b"\0", packet[:-1] + b"\x07", bytes(15)):
        with pytest.raises(ValueError):
            tt._speech_packet(bad)


@pytest.mark.parametrize("protected", [False, True])
def test_vox_cycle(protected):
    _tools(b"libspeex")
    if protected:
        _legacy_library()
    voice = _voice(68, protected)
    if protected:
        assert tt.probe(voice)["profile"] == "sammax101"
        assert tt.probe(voice, profile="unrelated") is None
        assert tt.probe(voice[:334] + bytes(38) + voice[372:]) is None
    else:
        assert len(tt.decode(voice)) == 44 + 2 * 67 * 640
    pcm = _pcm(67 * 640)
    rebuilt = tt.encode(voice, pcm)
    assert tt.probe(rebuilt)["frames"] == 67 * 640
    with wave.open(io.BytesIO(tt.decode(rebuilt)), "rb") as stream:
        assert (stream.getframerate(), stream.getnchannels(), stream.getnframes()) == (32000, 1, 67*640)
        signal = struct.unpack("<42880h", stream.readframes(67*640))
        assert max(map(abs, signal)) > 0
        assert abs(max(range(len(signal)), key=lambda i: abs(signal[i])) - 1700) <= 16


def test_aud_crc_and_duration():
    _tools(b"libvorbis")
    pcm = _pcm(10000)
    ogg = tt._ffmpeg(pcm, ["-f", "wav", "-i", "pipe:0", "-c:a", "libvorbis", "-f", "ogg"], 1 << 20)
    aud = tt._AUDIO.ljust(102, b"\0") + struct.pack("<HHIIHHII", 1, 16, 32000, 64000, 2, 1, 0, 64000) + ogg
    assert tt.probe(aud)["frames"] == 10000
    assert len(tt.decode(aud)) == len(pcm)
    assert tt.probe(ogg) is None
    assert tt.probe(aud[:-1]) is None
    assert tt.probe(aud[:-1] + bytes([aud[-1] ^ 1])) is None
    assert tt.probe(aud[:106] + bytes(4) + aud[110:]) is None


def _archive(version, names=(b"say.vox", b"sfx.aud"), *, overlap=False, encrypted=False):
    payload = b"abc" * len(names)
    entries = [(name, 0 if overlap else 3*i) for i, name in enumerate(names)]
    if version == 2:
        table = struct.pack("<II", 0, len(entries))
        for name, pos in entries:
            table += struct.pack("<I", len(name)) + name + struct.pack("<III", 0, pos, 3)
        table += struct.pack("<II", len(table)+20, len(payload)) + bytes(8)
        return (struct.pack("<4I", 2, int(encrypted), 2, len(table)) +
                (tt._transform(True)(table) if encrypted else table) + payload)
    index = struct.pack("<4sII", b"4ATT", 65536, len(entries))
    strings = b""
    for name, pos in entries:
        index += struct.pack("<QQIIHH", 0, pos, 3, 0, 0, len(strings))
        strings += name + b"\0"
    body = index + strings.ljust(65536, b"\0") + payload
    return struct.pack("<4sQ", b"NCTT", len(body)) + body


@pytest.mark.parametrize("version", [2, 4])
def test_archive_bounds(tmp_path, version):
    path = tmp_path / "fixture"
    original = _archive(version)
    path.write_bytes(original)
    first, second = tt.archive_index(path)
    assert first["name"] == "say.vox" and second["name"] == "sfx.aud"
    assert tt.read_entry(path, second) == b"abc"
    assert path.read_bytes() == original
    with pytest.raises(ValueError):
        tt.read_entry(path, dict(first, offset=0))
    for raw in (original[:-1], _archive(version, overlap=True), _archive(version, (b"../x",)),
                _archive(version, (b"z/x", b"Z\\X")), b"ECTT" + original[4:]):
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            tt.archive_index(path)


def test_archive_profile(tmp_path):
    _legacy_library()
    path = tmp_path / "unbound.ttarch"
    path.write_bytes(_archive(2, encrypted=True))
    with pytest.raises(ValueError, match="telltale_profile"):
        tt.archive_index(path)
    listed = tt.archive_index(path, profile="sammax101")
    assert tt.read_entry(path, listed[0], profile="sammax101") == b"abc"


@pytest.mark.parametrize("kind", [0xFB4A1764, 0xEB794091, 0x64AFDEFB])
def test_legacy_resource(kind):
    _legacy_library()
    data = struct.pack("<I", kind) + bytes(range(128)) * 161 + b"tail"
    wrapped = tt.mbin_payload(data, encrypt=True)
    assert wrapped[:4] == data[:4] and wrapped[-4:] == b"tail"
    assert wrapped[132:260] == bytes(255-i for i in range(128))
    assert wrapped[4:132] == wrapped[4+160*128:-4] != data[4:132]
    assert wrapped[4+80*128:4+81*128] == data[4+80*128:4+81*128]
    assert tt.mbin_payload(wrapped) == data
    with pytest.raises(ValueError, match="unsupported_mbin"):
        tt.mbin_payload(b"NIBM" + data)


@pytest.mark.parametrize("version, encrypted", [(2, False), (2, True), (4, False)])
def test_replace_changes_sizes_preserves_unselected_and_order(tmp_path, version, encrypted):
    if encrypted:
        _legacy_library()
    profile = "sammax101" if encrypted else None
    src, dst = tmp_path / "input", tmp_path / "new"
    original = _archive(version, (b"one", b"two", b"three"), encrypted=encrypted)[:-9] + b"123456789"
    if version == 4:
        # A nontrivial resource hash and table order independent of physical order.
        original = bytearray(original)
        struct.pack_into("<QQ", original, 24, 0x1122334455667788, 6)
        struct.pack_into("<Q", original, 24 + 2 * 28 + 8, 0)
        original = bytes(original)
    src.write_bytes(original)
    changes = {"one": b"larger", "two": b"!"}
    report = tt.replace_members(src, changes, dst, profile=profile)
    actual = dst.read_bytes()
    assert report == dict(members=3, replaced=2, bytes=len(original) + 1,
                          sha256=hashlib.sha256(actual).hexdigest())
    assert actual.endswith(b"123!larger" if version == 4 else b"larger!789")
    if version == 4:
        assert actual[24:32] == original[24:32]
        assert actual[24 + 3*28:-10] == original[24 + 3*28:-9]
    index = tt.archive_index(dst, profile=profile)
    assert [row["name"] for row in index] == ["one", "two", "three"]
    before = tt.archive_index(src, profile=profile)
    for row, old in zip(index, before):
        assert tt.read_entry(dst, row, profile=profile) == changes.get(
            row["name"], tt.read_entry(src, old, profile=profile))
    for existing in (src, dst):
        with pytest.raises(FileExistsError):
            tt.replace_members(src, changes, existing, profile=profile)
    assert src.read_bytes() == original and dst.read_bytes() == actual


def test_replace_refuses_unknown_flags_gaps_and_unbound_names(tmp_path):
    src, dst = tmp_path / "input", tmp_path / "new"
    src.write_bytes(_archive(4))
    for invalid in ({}, {"unknown": b"x"}, {"say.vox": b""}, {"SAY.VOX": b"x"}):
        with pytest.raises(ValueError, match="invalid_member"):
            tt.replace_members(src, invalid, dst)
    for pos in (24 + 20, 24 + 16):
        raw = bytearray(_archive(4))
        struct.pack_into("<I", raw, pos, 1)
        src.write_bytes(raw)
        with pytest.raises(ValueError, match="unsupported_archive"):
            tt.replace_members(src, {"say.vox": b"x"}, dst)
    raw = bytearray(_archive(2))
    raw[-7] ^= 1
    src.write_bytes(raw)
    with pytest.raises(ValueError, match="unsupported_archive"):
        tt.replace_members(src, {"say.vox": b"x"}, dst)
    assert list(tmp_path.iterdir()) == [src]


def test_replace_rechecks_staged_payload_before_publication(tmp_path, monkeypatch):
    src, dst = tmp_path / "input", tmp_path / "new"
    src.write_bytes(_archive(2))
    blocks = tt._blocks
    first = True

    def broken(*args):
        nonlocal first
        for data in blocks(*args):
            yield bytes(len(data)) if first else data
        first = False

    monkeypatch.setattr(tt, "_blocks", broken)
    with pytest.raises(ValueError, match="archive_verification"):
        tt.replace_members(src, {"say.vox": b"test"}, dst)
    assert list(tmp_path.iterdir()) == [src]
    assert src.read_bytes() == _archive(2)
