"""Read a selected sound without mounting a game or writing unpacked files."""
import hashlib
import importlib.util
import os
from pathlib import Path
import struct
import uuid
import zlib

from said.core.pack_catalog import plain_path
from said.game import unrealpak_assets as pak, zip_assets
from said.game.disc import stamp
from said.review.files import read_stable_bytes

UNITY = {".assets", ".bundle", ".unity3d", ".assetbundle", ".unityfs"}
COOKED = {".uexp", ".ubulk"}
SAMPLES = {".sample", ".mp3str", ".oggstr", ".oggvorbisstr"}
LIMIT = 32 << 20


def available(module):
    return importlib.util.find_spec(module) is not None


def extensions():
    return ({".pck", ".pak", ".vpk", ".ba2", ".bsa", ".ttarch", ".ttarch2"} | SAMPLES | COOKED | (UNITY if available("UnityPy") else set())
            | ({".utoc"} if available("blake3") else set()))


def _bsa(path):
    """Named, little-endian folder blocks. Do not touch payloads during discovery."""
    with path.open("rb") as stream:
        magic, version, base, flags, folders, count, folder_bytes, file_bytes, _ = struct.unpack(
            "<4s8I", stream.read(36))
        if (magic != b"BSA\0" or version not in (103, 104, 105) or base != 36
                or flags & 3 != 3 or flags & 0x40 or not 0 < folders <= count <= 500000
                or not count <= file_bytes <= 64 << 20 or folder_bytes > 32 << 20):
            raise ValueError("Unsupported BSA layout")
        stride = 24 if version == 105 else 16
        end = os.fstat(stream.fileno()).st_size
        table = base + folders * stride + folder_bytes + folders + count * 16
        if table + file_bytes > end:
            raise ValueError("Short BSA directory")
        blocks = stream.read(stride * folders)
        stream.seek(table)
        names = stream.read(file_bytes)
        stream.seek(base + len(blocks))
        index = cursor = 0
        for i in range(folders):
            total, = struct.unpack_from("<I", blocks, stride*i + 8)
            length, = struct.unpack("<B", stream.read(1))
            folder = stream.read(length)
            if not folder.endswith(b"\0") or index + total > count:
                raise ValueError("Invalid BSA folder")
            prefix = folder[:-1].decode("utf-8", "replace")
            for _ in range(total):
                _, field, offset = struct.unpack("<QII", stream.read(16))
                stop = names.find(b"\0", cursor)
                if stop < cursor or stop - cursor > 4096:
                    raise ValueError("Invalid BSA filename")
                name = names[cursor:stop].decode("utf-8", "replace")
                cursor = stop + 1
                size = field & 0x3fffffff
                compressed = bool(flags & 4) != bool(field & 0x40000000)
                embedded = version >= 104 and bool(flags & 0x100)
                if (name and not field & 0x80000000 and 0 < size <= LIMIT
                        and table + file_bytes <= offset <= end - size):
                    yield index, (prefix + "/" if prefix else "") + name, size, (
                        "BSA", offset, embedded, version if compressed else 0)
                index += 1
        if index != count or cursor != file_bytes or stream.tell() != table:
            raise ValueError("Inconsistent BSA directory")


def _inflate_sound(data, size, *, frame=False):
    if not 0 < size <= LIMIT:
        raise ValueError("Invalid sound size")
    if frame:
        from lz4.frame import LZ4FrameDecompressor
        decoder = LZ4FrameDecompressor()
    else:
        decoder = zlib.decompressobj()
    raw = decoder.decompress(data, size + 1)
    if len(raw) != size or not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid compressed sound")
    return raw


def _ba2(path):
    """Read general archive names and offsets only, never extract the game."""
    with path.open("rb") as stream:
        magic, version, kind, count, names = struct.unpack("<4sI4sIQ", stream.read(24))
        if (magic != b"BTDX" or version not in (1, 7, 8) or kind != b"GNRL"
                or not 0 < count <= 500000):
            raise ValueError("Unsupported BA2 directory")
        record = struct.Struct("<I4sIIQIII")
        start = 24 + record.size * count
        if not start <= names <= os.fstat(stream.fileno()).st_size - count * 2:
            raise ValueError("Invalid BA2 name table")
        directory = stream.read(start - 24)
        if len(directory) != start - 24:
            raise ValueError("Short BA2 directory")
        stream.seek(names)
        for index, (_, ext, _, _, offset, packed, size, _) in enumerate(record.iter_unpack(directory)):
            length, = struct.unpack("<H", stream.read(2))
            if length > 4096 or stream.tell() + length - names > 128 << 20:
                raise ValueError("Invalid BA2 name length")
            raw = stream.read(length)
            if len(raw) != length:
                raise ValueError("Short BA2 name")
            name = raw.decode("utf-8", errors="replace")
            if (not name or not 0 < size <= LIMIT or packed > LIMIT
                    or offset < start or offset + (packed or size) > names
                    or Path(name).suffix[1:].lower() != ext.rstrip(b"\0").decode("ascii", "replace").lower()):
                continue
            yield index, name, size, ("BA2", offset, packed)


def _pck(path):
    # Preview reads the directory only. Checking all payloads would read the entire game.
    size = path.stat().st_size
    with path.open("rb") as stream:
        magic, version, major, _, _, flags, base, directory = struct.unpack("<4s5IQQ", stream.read(40))
        if magic != b"GDPC" or (version, major) not in {(1,3),(2,4),(3,4),(4,4)} or flags & ~2:
            raise ValueError("Unsupported or protected PCK")
        if version == 1:
            directory, base = 84, 0
        elif version == 2:
            directory = 96
        if directory < (104 if version >= 3 else 84) or directory + 4 > size:
            raise ValueError("Bad directory")
        stream.seek(directory)
        count, = struct.unpack("<I", stream.read(4))
        if count > 500000:
            raise ValueError("Oversized directory")
        first = size
        for i in range(count):
            length, = struct.unpack("<I", stream.read(4))
            if not 0 < length <= 4096 or stream.tell() - directory > 64 << 20:
                raise ValueError("Bad name")
            name = stream.read(length).rstrip(b"\0").decode().removeprefix("res://")
            pos, length, digest = struct.unpack("<QQ16s", stream.read(32))
            entry_flags = struct.unpack("<I", stream.read(4))[0] if version >= 2 else 0
            if entry_flags or not length:
                continue
            pos += base
            if pos + length > (directory if version >= 3 else size) or pos < (104 if version >= 3 else stream.tell()):
                raise ValueError("Bad payload range")
            first = min(first, pos)
            yield i, name, length, ("Godot", pos, digest)
        if version < 3 and stream.tell() > first:
            raise ValueError("Overlapping directory")


def _cooked(head, size):
    """Recognize self-contained audio or a sized inline Unreal bulk payload."""
    for signature, fmt in ((b"OggS\0", ".ogg"), (b"RIFF", ".wav")):
        pos = head.find(signature)
        if pos < 0:
            continue
        if pos:
            if pos < 20:
                continue
            flags, count, length = struct.unpack_from("<III", head, pos-20)
            if flags != 0x48 or not count or count != length or pos+length != size-20:
                continue
        else:
            length = size
        if fmt == ".wav":
            if head[pos+8:pos+12] != b"WAVE" or int.from_bytes(head[pos+4:pos+8],"little")+8 != length:
                continue
        elif head[pos+5:pos+6] != b"\x02" or not (b"\x01vorbis" in head[pos:pos+320] or
                                                   b"OpusHead" in head[pos:pos+320]):
            continue
        return pos, length, fmt
    return None


def cooked_audio(data):
    match = _cooked(data[:4096], len(data))
    if not match:
        raise ValueError("Unsupported cooked audio")
    pos, length, ext = match
    if pos and data[-4:] != b"\xc1\x83\x2a\x9e":
        raise ValueError("Incomplete inline sound")
    return data[pos:pos+length], ext


def _unreal(path):
    size = path.stat().st_size
    with path.open("rb") as stream:
        footer, rows, width = pak._load(stream, size)
        if not footer["valid_index"] and any(footer["index_sha1"]):
            raise ValueError("Changed index")
        probes, budget = 8192, 64 << 20
        for i, (name, _, record) in enumerate(rows):
            length = record["usize"]
            if record["encrypted"] or not pak._is_zlib(footer, record["method"]) or not 0 < length <= LIMIT:
                continue
            if Path(name).suffix.lower() in COOKED:
                if probes <= 0:
                    continue
                probes -= 1
                if record["method"]:
                    if length > budget:
                        continue
                    budget -= length
                    head = pak._data(stream, size, footer, record, LIMIT)[:4096]
                else:
                    stream.seek(record["offset"] + record["span"])
                    head = stream.read(min(4096, length))
                if not _cooked(head, length):
                    continue
            yield i, name, length, ("Unreal", footer, record, width)


def _iostore(path):
    from said.game.iostore_chunks import Container
    bank = Container(path)
    for i, (key, (start, size, _, name)) in enumerate(bank.entries.items()):
        if not name or size > LIMIT:
            continue
        block = bank.fields["block_size"]
        if any(bank.table[n*12+11] for n in range(start//block, (start+size-1)//block+1)):
            continue
        yield i, name.removeprefix(bank.mount), size, ("IoStore", key)


def _unity_file(path):
    from said.game import adapters
    data = read_stable_bytes(path, limit=256 << 20)
    if not data.startswith(b"UnityFS\0"):
        if len(data) < 20 or not 1 <= int.from_bytes(data[8:12], "big") <= 30:
            raise ValueError("Unknown serialized file")
    return adapters.require("unity").load(data)


def _clip_ref(path, env, clip, index, sides):
    if clip.m_AudioData:
        return len(clip.m_AudioData), ("Unity", index, None)
    res = clip.m_Resource
    if not res or not 0 < res.m_Size <= LIMIT or res.m_Offset < 0:
        return None
    name = res.m_Source.replace("\\", "/").split("/")[-1]
    if not name.lower().endswith((".resource", ".ress")):
        return None
    if env.get_cab(name) is not None:
        return res.m_Size, ("Unity", index, None)
    # Never resolve an arbitrary resource path supplied by a game file.
    if name != res.m_Source or name.lower() not in {
            (path.stem + ".resource").lower(), (path.name + ".ress").lower(),
            (path.stem + ".ress").lower()}:
        return None
    if name not in sides:
        side = path.with_name(name)
        try:
            sides[name] = (side, stamp(plain_path(side)))
        except (ValueError, OSError):
            sides[name] = None
    if not sides[name] or res.m_Offset + res.m_Size > sides[name][1][2]:
        return None
    return res.m_Size, ("Unity", index, (*sides[name], res.m_Offset))


def _unity(path):
    env, sides = _unity_file(path), {}
    for i, obj in enumerate(env.objects):
        if obj.type.name != "AudioClip":
            continue
        try:
            clip = obj.read()
            item = _clip_ref(path, env, clip, i, sides)
            if item and 0 < item[0] <= LIMIT:
                label = str(clip.m_Name).replace("\\", "/").split("/")[-1] or "AudioClip"
                yield i, label, item[0], (*item[1], clip.m_Channels, clip.m_Frequency)
        except (AttributeError, ValueError, TypeError, IndexError, struct.error):
            continue


def _unity_bytes(path, ref, size):
    _, index, side, channels, rate = ref
    if side:
        sibling, identity, offset = side
        with sibling.open("rb") as stream:
            current = plain_path(sibling)
            if not os.path.samestat(os.fstat(stream.fileno()), current) or stamp(current) != identity:
                raise ValueError("Changed resource")
            stream.seek(offset)
            data = stream.read(size)
            if stamp(plain_path(sibling)) != identity:
                raise ValueError("Changed resource")
    else:
        env = _unity_file(path)
        clip = env.objects[index].read()
        if clip.m_AudioData:
            data = bytes(clip.m_AudioData)
        else:
            res = clip.m_Resource
            reader = env.get_cab(res.m_Source.replace("\\", "/").split("/")[-1])
            reader.Position = res.m_Offset
            data = reader.read_bytes(size)
    if len(data) != size:
        raise ValueError("Incomplete clip")
    if data.startswith(b"FSB5"):
        if not (1 <= channels <= 8 and 8000 <= rate <= 192000 and data[8:12] == b"\1\0\0\0"):
            raise ValueError("Unsupported sound bank")
        from fmod_toolkit import raw_to_wav
        decoded, = raw_to_wav(data, "clip", channels, rate).values()
        return decoded
    return data


def _telltale(path):
    from said.game import telltale_audio
    for i,entry in enumerate(telltale_audio.archive_index(path)):
        name,size=entry["name"],entry["size"]
        if 0<size<=LIMIT:
            yield i,name,size,("Telltale",entry)


def tracks(path, supported):
    ext = path.suffix.lower()
    if ext == ".pak":
        with path.open("rb") as f:
            if zip_assets.claims(path.name, f.read(4)):
                return None
    readers = {".bsa": _bsa, ".ba2": _ba2, ".pak": _unreal, ".utoc": _iostore, ".pck": _pck,
               ".ttarch": _telltale, ".ttarch2": _telltale}
    if ext == ".vpk":
        from said.game import valve_vpk
        entries = valve_vpk.sounds(path, supported, LIMIT)
    elif ext in COOKED:
        with path.open("rb") as stream:
            if not _cooked(stream.read(4096), path.stat().st_size):
                raise ValueError("Unsupported cooked asset")
        entries = [(0, path.name, path.stat().st_size, ("Unreal audio", 0, None))]
    elif ext in SAMPLES:
        entries = [(0, path.name, path.stat().st_size, ("Godot", 0, None))]
    elif ext in UNITY:
        entries = _unity(path)
    elif ext in readers:
        entries = readers[ext](path)
    else:
        return None
    rows = []
    capped = False
    missing_lz4 = 0
    has_lz4 = ext != ".bsa" or available("lz4")
    try:
        for index, name, size, ref in entries:
            suffix = Path(name).suffix.lower()
            if not 0 < size <= LIMIT or not zip_assets._safe(name):
                continue
            if ref[0] != "Unity" and suffix not in supported | SAMPLES and not (
                    suffix in COOKED and ref[0] in ("Unreal", "Unreal audio")):
                continue
            if not has_lz4 and ref[0] == "BSA" and ref[3] == 105:
                missing_lz4 += 1
                continue
            if len(rows) >= 4096:
                capped = True
                continue
            normalized = name.replace("\\", "/")
            title = (normalized if ref[0] in ("BA2", "BSA") else normalized.split("/")[-1])[-120:]
            codec = "AudioClip" if ref[0] == "Unity" else suffix[1:].upper()
            rows.append(dict(index=index, title=title, name=path.name, codec=ref[0]+" · "+codec,
                             revision=uuid.uuid4().hex, available=True, preview_only=True, member=True,
                             size=size, _ref=ref))
    except Exception as exc:
        raise ValueError("Cannot read game archive") from exc
    if not rows and not missing_lz4:
        raise ValueError("No compatible sounds")
    result = dict(name=path.name, tracks=rows, capped=capped)
    if missing_lz4:
        result["missing_lz4"] = missing_lz4
    return result


# Ogg uses the non-reflected CRC-32 with zero seed and no final complement.
_REVERSE = bytes(int(f"{n:08b}"[::-1], 2) for n in range(256))


def _vorbis(cur, names, string, data):
    offsets = []
    for _ in range(2):
        string()
        offsets.append(cur.number(False))
    if not cur.pos <= offsets[0] < offsets[1] < len(data):
        raise ValueError("Invalid packet offsets")
    cur.pos = offsets[0]
    if string() != "OggPacketSequence" or cur.number() != 4:
        raise ValueError("Missing sequence")

    def field(name, tag):
        if cur.number() != names.index(name) or cur.number() != tag:
            raise ValueError("Unexpected packet field")

    field("packet_data", 30)
    count = cur.number()
    if not 3 <= count <= 16384:
        raise ValueError("Unsupported page count")
    pages = []
    for i in range(count):
        tag, n = cur.unpack("<II")
        if tag != 30 or not 1 <= n <= 255:
            raise ValueError("Bad packet count")
        lace, payload = bytearray(), bytearray()
        for _ in range(n):
            tag, length = cur.unpack("<II")
            if tag != 31 or length > 65024 or cur.pos + length > offsets[1]:
                raise ValueError("Bad packet length")
            full, tail = divmod(length, 255)
            lace.extend(b"\xff"*full + bytes([tail]))
            if len(lace) > 255:
                raise ValueError("Split packet")
            payload.extend(data[cur.pos:cur.pos+length])
            cur.pos += (length+3) & ~3
        if i < 2 and not payload.startswith((b"\x01" if i == 0 else b"\x03")+b"vorbis"):
            raise ValueError("Invalid Vorbis headers")
        pages.append((lace, payload))
    field("granule_positions", 48)
    if cur.number() != count:
        raise ValueError("Mismatched positions")
    positions = cur.unpack(f"<{count}Q")
    field("sampling_rate", 4)
    cur.number()
    field("script", 1)
    if cur.pos != offsets[1] or string() != "AudioStreamOggVorbis":
        raise ValueError("Invalid stream")
    if not 1 <= cur.number() <= 16:
        raise ValueError("Invalid stream properties")
    field("packet_sequence", 24)
    if cur.unpack("<II") != (2, 0) or not data.endswith(b"RSRC"):
        raise ValueError("Invalid packet sequence reference")
    out = bytearray()
    for i, (lace, payload) in enumerate(pages):
        flags = 2 if not i else 4 if i == count-1 else 0
        page = bytearray(struct.pack("<4sBBQIIIB", b"OggS", 0, flags, positions[i], 1, i, 0, len(lace)))
        page.extend(lace)
        page.extend(payload)
        crc = zlib.crc32(page.translate(_REVERSE), 0xffffffff) ^ 0xffffffff
        page[22:26] = crc.to_bytes(4, "big").translate(_REVERSE)
        out.extend(page)
    return bytes(out), "ogg"


def resource(data):
    """Read data fields and a local Ogg sequence only. Never load scripts."""
    from said.game.unreal_index import Cursor
    cur = Cursor(data)

    def string():
        length = cur.number()
        if not 1 <= length <= 4096:
            raise ValueError("Invalid resource string")
        return cur.unpack(f"{length}s")[0].rstrip(b"\0").decode()

    magic, endian, _, major, _, version = cur.unpack("<4s5I")
    if magic != b"RSRC" or endian or major not in (3, 4) or version > 6:
        raise ValueError("Unsupported resource")
    kind = string()
    if kind not in ("AudioStreamOggVorbis", "AudioStreamSample", "AudioStreamWAV", "AudioStreamMP3", "AudioStreamOGGVorbis"):
        raise ValueError("Unsupported audio class")
    _, flags, _ = cur.unpack("<QIQ")
    if flags & ~7:
        raise ValueError("Unsupported resource flags")
    cur.pos += 44
    count = cur.number()
    if count > 256:
        raise ValueError("Unsupported field count")
    names = [string() for _ in range(count)]
    external, internal = cur.unpack("<II")
    if not external and internal == 2 and kind == "AudioStreamOggVorbis":
        return _vorbis(cur, names, string, data)
    if external or internal != 1:
        raise ValueError("External or nested resources")
    string()
    pos = cur.number(False)
    if pos < cur.pos:
        raise ValueError("Overlapping resource")
    cur.pos = pos
    if string() != kind:
        raise ValueError("Changed audio class")
    fields = {}
    count = cur.number()
    if count > 256:
        raise ValueError("Too many fields")
    for _ in range(count):
        index, tag = cur.unpack("<II")
        if index >= len(names) or names[index] in fields:
            raise ValueError("Invalid field")
        if tag == 1:
            value = None
        elif tag in (2, 3, 4):
            value = cur.number()
        elif tag in (40, 41):
            value = cur.number(False)
        elif tag == 5:
            value = string()
        elif tag == 31:
            n = cur.number()
            if n > len(data) - cur.pos:
                raise ValueError("Incomplete audio")
            value = data[cur.pos:cur.pos+n]
            cur.pos += (n+3) & ~3
        else:
            raise ValueError("Unsupported resource property")
        fields[names[index]] = value
    payload = fields.get("data")
    if not isinstance(payload, bytes) or not payload or data[cur.pos:] != b"RSRC":
        raise ValueError("Missing audio")
    if kind in ("AudioStreamMP3", "AudioStreamOGGVorbis"):
        return payload, "mp3" if kind == "AudioStreamMP3" else "ogg"
    rate, stereo, fmt = fields.get("mix_rate", 44100), fields.get("stereo", 0), fields.get("format", 0)
    if type(rate) is not int or not 8000 <= rate <= 192000 or stereo not in (0, 1) or fmt not in (0, 1):
        raise ValueError("Unsupported sample encoding")
    if len(payload) % ((stereo+1)*(fmt+1)):
        raise ValueError("Truncated sample")
    return payload, (rate, stereo+1, fmt+1)


def read(path, row):
    ref, size = row["_ref"], row["size"]
    try:
        if ref[0] == "Valve":
            from said.game import valve_vpk
            return valve_vpk.read(path, ref)
        if ref[0] == "Unity":
            return _unity_bytes(path, ref, size)
        if ref[0] == "Telltale":
            from said.game import telltale_audio
            data=telltale_audio.read_entry(path,ref[1])
            if len(data)!=size:
                raise ValueError("Changed Telltale entry")
            return data
        if ref[0] == "IoStore":
            from said.game.iostore_chunks import Container
            return Container(path).read(ref[1])
        with path.open("rb") as stream:
            if ref[0] == "BSA":
                _, offset, embedded, compression = ref
                if not 0 < size <= LIMIT:
                    raise ValueError("Invalid BSA entry")
                stream.seek(offset)
                data = stream.read(size)
                if len(data) != size:
                    raise ValueError("Short BSA entry")
                if embedded:
                    data = data[1 + data[0]:]
                if not data:
                    raise ValueError("Empty BSA entry")
                if compression:
                    expected, = struct.unpack_from("<I", data)
                    return _inflate_sound(data[4:], expected, frame=compression == 105)
                return data
            if ref[0] == "BA2":
                _, offset, packed = ref
                if not 0 < size <= LIMIT or not 0 <= packed <= LIMIT:
                    raise ValueError("Invalid sound size")
                stream.seek(offset)
                data = stream.read(packed or size)
                if len(data) != (packed or size):
                    raise ValueError("Truncated BA2 sound")
                return _inflate_sound(data, size) if packed else data
            if ref[0] == "Unreal":
                _, footer, record, width = ref
                if footer["version"] != 11:
                    pak._local_digest(stream, footer, record, width)
                return pak._data(stream, path.stat().st_size, footer, record, LIMIT)
            _, pos, digest = ref
            stream.seek(pos)
            data = stream.read(size)
            if len(data) != size or digest and hashlib.md5(data).digest() != digest:
                raise ValueError("Damaged sound")
            return data
    except Exception as exc:
        raise ValueError("Cannot read sound") from exc
