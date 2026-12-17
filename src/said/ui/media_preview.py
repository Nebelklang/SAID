"""On-demand local playback. Archive entries are never unpacked to the filesystem."""
import io
import json
import shutil
import mmap
import os
from pathlib import Path
import subprocess
import uuid
import wave
import zipfile

from said.dialogue.readers import _bounded_output, media_decoder as decoder
from said.game import port_audio, zip_assets
from said.game.port_afs import inspect_afs
from . import engine_preview

FORMATS = {
    ".wav":"wav", ".flac":"flac", ".mp3":"mp3", ".ogg":"ogg", ".opus":"ogg",
    ".mkv":"matroska", ".mp4":"mov", ".m4a":"mov", ".webm":"matroska", ".mov":"mov",
    ".avi":"avi", ".m4v":"mov", ".aif":"aiff", ".aiff":"aiff", ".aifc":"aiff",
    ".w64":"w64", ".caf":"caf", ".aac":"aac", ".ac3":"ac3", ".eac3":"eac3",
    ".dts":"dts", ".wma":"asf", ".wmv":"asf", ".wv":"wv", ".ape":"ape",
    ".bik":"bink", ".bk2":"bink", ".bik2":"bink", ".binka":"binka", ".smk":"smk",
    ".thp":"thp", ".moflex":"moflex", ".brstm":"brstm", ".bfstm":"bfstm",
    ".xwma":"xwma", ".oma":"oma", ".at3":"wav", ".xma":"wav", ".xma2":"wav",
    ".wem":"wav", ".fsb":"fsb", ".ast":"ast", ".vag":"vag", ".xvag":"xvag",
    ".msf":"msf", ".mca":"mca", ".adx":"adx", ".genh":"genh", ".aax":"aax",
}
BANKS = set(zip_assets.ARCHIVES) | {".afs"}
TELLTALE_AUDIO = {".vox", ".aud"}
DIRECT = {".dsp", ".fuz", ".xwm"} | TELLTALE_AUDIO
MAX_MEMBER = engine_preview.LIMIT
AUDIO_MEMBERS = DIRECT | {ext for ext, fmt in FORMATS.items() if fmt not in
                          {"mov","avi","matroska","bink","smk","thp","moflex","asf"}}


# Formats with a native vgmstream subsong selector. No scripts or playlists.
VGM = {"."+ext for ext in (
    "awb acb bank fsb brstm bfstm bcstm bfwav bcwav bwav idsp dsp vag xvag wem xma "
    "xwma hca hps adx at3 at9 bnsf bns strm ast bnk awc mus smp snd sap msf xa xag "
    "aax vpk sps xnb xwb rws").split()}


def vgm():
    value = os.getenv("SAID_VGMSTREAM_CLI") or shutil.which("vgmstream-cli")
    if value and Path(value).is_absolute() and not Path(value).as_posix().startswith("//") and Path(value).is_file():
        return value
    return None


def extensions():
    return set(FORMATS) | engine_preview.extensions() | BANKS | DIRECT | (VGM if vgm() else set())


def _vg_info(exe, path, index):
    raw = _bounded_output([exe,"-m","-I","-i","-s",str(index),str(path)], 65536, 12)
    return json.loads(raw)


def vgm_tracks(path):
    exe = vgm()
    if not exe:
        raise ValueError("Missing game decoder")
    info = _vg_info(exe,path,1)
    count = info["streamInfo"]["total"] or 1
    if type(count) is not int or not 1 <= count <= 4096:
        raise ValueError("Unsupported stream count")
    return {"name":path.name, "tracks":[
        dict(index=i, title="vgmstream", name=path.name, codec=path.suffix[1:].upper(),
             available=True, preview_only=True, vgm=True, revision=uuid.uuid4().hex)
        for i in range(1,count+1)]}


def _vg_clip(path, row, start):
    exe = vgm()
    if not exe:
        raise ValueError("Missing game decoder")
    index = row["index"]
    info = _vg_info(exe,path,index)
    rate, total = info["sampleRate"],info["numberOfSamples"]
    if (type(rate) is not int or type(total) is not int or not 8000 <= rate <= 192000
            or info["streamInfo"]["index"] not in (index,0 if index == 1 else index)):
        raise ValueError("Invalid game audio")
    first = start*rate//1000
    if first >= total or total > 2147483647:
        raise ValueError("Invalid playback position")
    args = [exe, "-p","-i","-W","1","-D","2","-s",str(index)]
    if first:
        args.extend(["-k",str(first)])
    raw = _bounded_output([*args,str(path)], 30*rate*4+65536, 35, prefix=True)
    with wave.open(io.BytesIO(raw)) as stream:
        if stream.getframerate()!=rate or stream.getsampwidth()!=2 or stream.getnchannels() not in (1,2):
            raise ValueError("Unexpected decoder format")
        return _wave(stream.readframes(min(total-first,rate*30)), rate, stream.getnchannels())


def _wave(span,rate,channels):
    if not span:
        raise ValueError("Empty clip")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((channels,2,rate,0,"NONE",""))
        w.writeframes(span)
    return "audio/wav", out.getvalue()


def _bink_count(header):
    if len(header) != 44 or header[:3] not in (b"KB2", b"BIK"):
        return None
    count = int.from_bytes(header[40:44], "little")
    return count if count <= 256 else None


def _bank(path):
    if path.suffix.lower() == ".afs":
        with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            for row in inspect_afs(data):
                offset = row["offset"]
                count = _bink_count(data[offset:offset+44]) if row["size"] >= 44 else None
                if 0 < row["size"] <= (2**31 if count is not None else MAX_MEMBER):
                    yield row["index"], row["name"] or "AFS", offset, row["size"], count
    elif path.suffix.lower() in DIRECT:
        if path.stat().st_size <= MAX_MEMBER:
            if path.suffix.lower() in TELLTALE_AUDIO:
                from said.game import telltale_audio
                from said.review.files import read_stable_bytes
                info=telltale_audio.probe(read_stable_bytes(path,limit=MAX_MEMBER))
                if not info or info.get("issue"):
                    raise ValueError("Unsupported Telltale audio")
            yield 0, path.name, 0, path.stat().st_size, None
    else:
        with zipfile.ZipFile(path) as z:
            for i, entry in enumerate(z.infolist()):
                name = entry.filename
                if (not entry.flag_bits & 1 and zip_assets._safe(name) and 0 < entry.file_size <= 2**31
                        and Path(name).suffix.lower() in (set(FORMATS) | DIRECT)
                        and FORMATS.get(Path(name).suffix.lower()) not in
                        ("mov","avi","matroska","smk","thp","moflex","asf")):
                    count = None
                    if FORMATS.get(Path(name).suffix.lower()) == "bink":
                        with z.open(entry) as stream:
                            count = _bink_count(stream.read(44))
                        if count is None:
                            continue
                    if count is not None or entry.file_size <= MAX_MEMBER:
                        yield i, name.replace("\\", "/").split("/")[-1][-120:], None, entry.file_size, count


def bank_tracks(path):
    engine = engine_preview.tracks(path, AUDIO_MEMBERS)
    if engine is not None:
        return engine
    rows = []
    try:
        for index, title, offset, size, count in _bank(path):
            if len(rows) + (count or 1) > 4096:
                raise ValueError("Too many entries")
            if count is not None:
                for i in range(count or 1):
                    rows.append(dict(index=index, title=title, name=path.name, codec=f"Bink · {i+1}/{count}" if count else "Bink",
                                     revision=uuid.uuid4().hex, available=True, preview_only=True, member=True,
                                     size=size, offset=offset, video=0, audio=i+1 if count else None))
                continue
            rows.append(dict(index=index, title=title, name=path.name, codec="AFS" if path.suffix.lower()==".afs"
                             else Path(title).suffix[1:].upper(), revision=uuid.uuid4().hex, available=True,
                             preview_only=True, member=True, size=size, offset=offset))
    except (zipfile.BadZipFile, OverflowError, RuntimeError) as exc:
        raise ValueError("Unreadable bank") from exc
    if not rows:
        raise ValueError("No compatible entries")
    return {"name":path.name,"tracks":rows}


def _stream_entry(path, row):
    from contextlib import ExitStack
    with ExitStack() as stack:
        left = row["size"]
        if row["offset"] is not None:
            stream = stack.enter_context(path.open("rb"))
            stream.seek(row["offset"])
        else:
            z = stack.enter_context(zipfile.ZipFile(path))
            entry = z.infolist()[row["index"]]
            if entry.file_size != left:
                raise ValueError("Changed entry")
            stream = stack.enter_context(z.open(entry))
        while left:
            chunk = stream.read(min(left, 65536))
            if not chunk:
                raise ValueError("Truncated entry")
            left -= len(chunk)
            yield chunk


def _voice_payload(data, suffix):
    """Read the embedded RIFF stream without altering the lip data."""
    if suffix == ".fuz":
        if len(data) < 12 or data[:4] != b"FUZE":
            raise ValueError("Invalid voice container")
        offset = 12 + int.from_bytes(data[8:12], "little")
        data = data[offset:]
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] not in (b"XWMA", b"WAVE"):
        raise ValueError("Unsupported voice payload")
    size = int.from_bytes(data[4:8], "little") + 8
    if not 12 < size <= len(data):
        raise ValueError("Invalid voice payload length")
    return data[:size], "xwma" if data[8:12] == b"XWMA" else "wav"


def _member_preview(path, row, start):
    data = engine_preview.read(path, row) if "_ref" in row else b"".join(_stream_entry(path, row))
    suffix = Path(row["title"]).suffix.lower()
    fmt = FORMATS.get(suffix)
    if suffix in TELLTALE_AUDIO:
        from said.game import telltale_audio
        data=telltale_audio.decode(data)
        fmt="wav"
    if suffix in (".fuz", ".xwm"):
        data, fmt = _voice_payload(data, suffix)
    if "_ref" in row and row["_ref"][0].startswith("Unreal") and Path(row["title"]).suffix.lower() in engine_preview.COOKED:
        data, ext = engine_preview.cooked_audio(data)
        fmt = FORMATS[ext]
    if data.startswith(b"RSRC"):
        data, audio = engine_preview.resource(data)
        if isinstance(audio, tuple):
            rate, channels, width = audio
            first = start*rate//1000
            frame = channels*width
            pcm = data[first*frame:(first+rate*30)*frame]
            if width == 1:
                raw = bytearray(len(pcm)*2)
                raw[1::2] = pcm
                pcm = bytes(raw)
            return _wave(pcm, rate, channels)
        fmt = audio
    if "_ref" in row and row["_ref"][0] == "Unity":
        fmt = {b"RIFF":"wav", b"OggS":"ogg", b"fLaC":"flac"}.get(data[:4])
    info = port_audio.describe(data)
    if not info.get("issue"):
        pcm = port_audio.decode(data, info)
        rate, channels = info["rate"], info["channels"]
        first = start*rate//1000
        frame = channels*2
        span = pcm[first*frame:(first+rate*30)*frame]
        return _wave(span,rate,channels)
    if not fmt or fmt in ("mov","avi","matroska","bink","smk","thp","moflex","asf"):
        raise ValueError("Unsupported entry")
    command = ["ffmpeg","-v","error","-nostdin","-threads","1","-protocol_whitelist","pipe",
               "-f",fmt,"-i","pipe:0","-ss",str(start/1000),"-map","0:a:0","-vn","-t","30",
               "-ac","2","-ar","48000","-c:a","pcm_s16le","-f","wav","pipe:1"]
    result = _bounded_output(command, 6 << 20, 30, chunks=(data,))
    if len(result) <= 80:
        raise ValueError("Empty clip")
    return "audio/wav", result


def play(path, row, start, with_picture):
    if row.get("vgm"):
        return _vg_clip(path,row,start)
    bank_video = row.get("member") and "video" in row
    if row.get("member") and not bank_video:
        try:
            return _member_preview(path, row, start)
        except (zipfile.BadZipFile, IndexError, subprocess.SubprocessError) as exc:
            raise ValueError("Invalid preview") from exc
    picture = row.get("video") if with_picture else None
    audio = row["audio"] if bank_video else row["index"] if row["channels"] else None
    if picture is None and audio is None:
        raise ValueError("Missing video")
    args = [decoder(Path("clip.bk2") if bank_video else path), "-v", "error", "-nostdin", "-threads", "2",
            "-filter_threads", "1", "-protocol_whitelist", "pipe" if bank_video else "file,pipe",
            "-f", "bink" if bank_video else FORMATS[path.suffix.lower()]]
    seek = ["-ss", str(start/1000)] if start else []
    args += (["-i", "pipe:0", *seek] if bank_video else [*seek, "-i", str(path.absolute())])
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-t", "30"]
    if picture is not None:
        args += ["-map", f"0:{picture}", "-vf", "scale=w='min(iw,960)':h='min(ih,540)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                 "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                 "-crf", "20", "-maxrate", "5M", "-bufsize", "10M", "-g", "50"]
    if audio is not None:
        args += ["-map", f"0:{audio}", "-ac", "2", "-ar", "48000",
                 "-c:a", "aac" if picture is not None else "pcm_s16le"]
    if picture is None:
        args += ["-f", "wav"]
    else:
        args += ["-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4"]
    result = _bounded_output([*args, "pipe:1"], 32 << 20, 45,
                             chunks=_stream_entry(path,row) if bank_video else None)
    if len(result) <= 80 or (picture is not None and b"moof" not in result):
        raise ValueError("No playable frames")
    return ("video/mp4" if picture is not None else "audio/wav"), result
