"""Local, bounded preview exports. No project paths cross the web boundary."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

from said.core.render_mark import make_record
from said.core.visual_mark import video_args

_GATE = threading.BoundedSemaphore(1)
MAX = 1024**3


def _probe(path):
    head = path.open("rb")
    with head:
        tag = head.read(16)
    if tag[4:8] == b"ftyp":
        fmt = "mov"
    elif tag.startswith(b"\x1aE\xdf\xa3"):
        fmt = "matroska"
    elif tag[:4] == b"RIFF" and tag[8:12] == b"WAVE":
        fmt = "wav"
    elif tag.startswith(b"fLaC"):
        fmt = "flac"
    elif tag.startswith(b"OggS"):
        fmt = "ogg"
    elif tag.startswith(b"ID3") or tag.startswith(b"\xff"):
        fmt = "mp3"
    else:
        raise ValueError("format")
    source = ["-protocol_whitelist", "file", "-f", fmt, "-i", str(path)]
    data = subprocess.check_output(["ffprobe", "-v", "error", *source, "-show_entries",
        "format=duration:stream=codec_type,width,height:stream_disposition=attached_pic", "-of", "json"],
        stderr=subprocess.DEVNULL, timeout=20)
    doc = json.loads(data)
    duration = float(doc["format"]["duration"])
    if not 0 < duration <= 86400:
        raise ValueError("duration")
    streams = [s for s in doc["streams"] if not s.get("disposition", {}).get("attached_pic")]
    if any(s.get("width", 0)*s.get("height", 0) > 34000000 for s in streams):
        raise ValueError("resolution")
    return source, duration, [s["codec_type"] for s in streams]


def _media_info(args):
    raw = subprocess.check_output(["ffprobe", "-v", "error", *args,
        "-show_data_hash", "sha256", "-show_entries",
        "chapter=id:stream=codec_type,codec_name,time_base,start_pts,duration_ts,nb_frames,"
        "width,height,extradata_hash,sample_aspect_ratio,pix_fmt,color_range,color_space,"
        "color_transfer,color_primaries,chroma_location,field_order,sample_rate,channels:"
        "stream_side_data=rotation,displaymatrix:stream_disposition=attached_pic", "-of", "json"],
        stderr=subprocess.DEVNULL, timeout=30)
    info = json.loads(raw)
    if info.get("chapters"):
        raise ValueError("layout")
    return info["streams"]


def _video_packets(args, root):
    # Compare compressed payloads and presentation/decode times in the original time base.
    with tempfile.TemporaryFile(dir=root) as report:
        subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", *args,
            "-show_packets", "-show_data_hash", "sha256", "-show_entries",
            "packet=pts,dts,duration,flags,data_hash", "-of", "compact"],
            check=True, stdout=report, stderr=subprocess.DEVNULL, timeout=300)
        report.seek(0)
        digest = hashlib.sha256()
        count = 0
        for line in report:
            if b"data_hash=SHA256:" in line:
                count += 1
            digest.update(line)
        if not count:
            raise ValueError("picture")
        return count, digest.digest()


def _pcm_digest(args):
    return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
        "-threads", "1", *args, "-map", "0:a:0", "-c:a", "pcm_s32le",
        "-f", "hash", "-hash", "sha256", "-"], stderr=subprocess.DEVNULL, timeout=300).strip()


def _full_mix(root, args, options):
    from fractions import Fraction
    from said.core.render_mark import read_export

    mix, _, _ = _probe(root / "voice")
    if "mov" not in args or "wav" not in mix or options.get("start", 0) != 0 or options.get("end") is not None:
        raise ValueError("layout")
    streams, master = _media_info(args), _media_info(mix)
    if (sorted(s["codec_type"] for s in streams) not in (["video"], ["audio", "video"])
            or len(master) != 1 or master[0]["codec_name"] not in ("pcm_s16le", "pcm_s24le")
            or master[0]["channels"] not in (1, 2)):
        raise ValueError("layout")
    video = next(s for s in streams if s["codec_type"] == "video")
    if (video["codec_name"] not in ("h264", "hevc") or video["disposition"]["attached_pic"]
            or video.get("start_pts") != 0 or not video.get("extradata_hash")):
        raise ValueError("layout")
    def length(stream):
        return Fraction(stream["time_base"]) * stream["duration_ts"]
    duration = length(video)
    rate = int(master[0]["sample_rate"])
    if rate <= 0 or not 0 < duration <= 3600 or abs(duration-length(master[0])) > Fraction(1, 2*rate):
        raise ValueError("sync")
    packets = _video_packets(args, root)
    if packets[0] != int(video["nb_frames"]):
        raise ValueError("picture")
    pcm = _pcm_digest(mix)
    if not pcm.startswith(b"SHA256=") or len(pcm) != 71:
        raise ValueError("voice")
    digest = hashlib.sha256(packets[1] + pcm).hexdigest()
    token, record = make_record(dict(workflow="share", mode="full_mix",
        length_ms=round(duration*1000), frames=packets[0]), digest, "mp4")
    out = root / "mix.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-threads", "1",
        *args, *mix, "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1",
        "-map_metadata:s", "-1", "-map_chapters", "-1", "-c:v", "copy", "-c:a", "alac",
        "-threads", "1", "-movflags", "+use_metadata_tags",
        "-metadata", "SAID_TOKEN="+token.hex(), "-metadata", "SAID_RECORD="+base64.b64encode(record).decode(),
        "-fs", str(MAX), str(out)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
    result, _, kinds = _probe(out)
    if out.stat().st_size >= MAX or kinds != ["video", "audio"]:
        raise ValueError("layout")
    picture, audio = _media_info(result)
    if picture != video or _video_packets(result, root) != packets:
        raise ValueError("picture")
    if (audio.get("start_pts") != 0 or length(audio) != length(master[0])
            or any(audio[key] != master[0][key] for key in ("sample_rate", "channels"))
            or _pcm_digest(result) != pcm):
        raise ValueError("sync")
    if read_export(out)["content_sha256"] != digest:
        raise ValueError("mark")
    return out


def encode(root, options):
    source = root / "source"
    args, duration, streams = _probe(source)
    if options["mode"] == "full_mix":
        return _full_mix(root, args, options)
    mode, limit = options["mode"], options["mb"]
    if mode not in ("video", "audio", "silent", "dub") or limit not in (8, 10, 20, 25, 50):
        raise ValueError("options")
    start = float(options.get("start", 0))
    end = float(options["end"]) if options.get("end") is not None else duration
    if not (0 <= start < end <= duration+.1):
        raise ValueError("range")
    length = min(end, duration)-start
    if not .1 <= length <= 3600:
        raise ValueError("range")
    picture = mode != "audio"
    if picture and "video" not in streams:
        raise ValueError("video")
    track = options.get("track", 0)
    if mode in ("audio", "video") and (type(track) is not int or not 0 <= track < streams.count("audio")):
        raise ValueError("audio")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1",
           "-ss", str(start), *args]
    if mode == "dub":
        dub, seconds, kinds = _probe(root / "voice")
        if "audio" not in kinds or seconds > length+.05:
            raise ValueError("voice")
        cmd += dub
    if picture:
        cmd += ["-map", "0:V:0"]
    if mode != "silent":
        cmd += ["-map", "1:a:0" if mode == "dub" else f"0:a:{track}"]
    if mode == "dub":
        cmd += ["-af", "apad"]
    cmd += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn", "-t", str(length)]
    cap = limit*1000000
    budget = min(4000000, int((cap-32000)*7.45/length))
    out = root / ("clip.mp4" if picture else "clip.m4a")
    digest = hashlib.sha256()
    for path in (source, root / "voice"):
        if path.exists():
            with path.open("rb") as f:
                digest.update(hashlib.file_digest(f, "sha256").digest())
    for attempt in range(4):
        audio = 0 if mode == "silent" else min(160000, budget if not picture else max(40000, budget//6))
        video = budget-audio if picture else 0
        if (picture and video < 90000) or (mode != "silent" and audio < 24000):
            raise ValueError("budget")
        height = 1080 if video >= 2600000 else 720 if video >= 1100000 else 480 if video >= 450000 else 360 if video >= 240000 else 240
        mark, packed = make_record(dict(workflow="share", mode=mode, start_ms=round(start*1000), length_ms=round(length*1000),
            video_bps=video, audio_bps=audio, track=track, limit_mb=limit), digest.hexdigest(), "mp4")
        tags = dict(SAID_TOKEN=mark.hex(), SAID_RECORD=base64.b64encode(packed).decode())
        run = cmd.copy()
        if picture:
            width = height*16//9
            scale = (f"scale=w='min(iw,{width})':h='min(ih,{height})':"
                     "force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1")
            run += ["-vf", scale, "-c:v", "libx264", "-threads", "3", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p", "-b:v", str(video), "-maxrate", str(video*12//10),
                    "-bufsize", str(video*2), "-fpsmax", "30", *video_args(tags)]
        if audio:
            run += ["-c:a", "aac", "-b:a", str(audio), "-ac", "1" if audio < 64000 else "2", "-ar", "48000"]
        for key, value in tags.items():
            run += ["-metadata", key+"="+value]
        run += ["-movflags", "+faststart+use_metadata_tags", "-fs", str(cap+65536), str(out)]
        subprocess.run(run, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        size = out.stat().st_size
        if 0 < size < cap:
            _, actual, kinds = _probe(out)
            if abs(actual-length) <= .15 and ("video" in kinds)==picture and ("audio" in kinds)==bool(audio):
                from said.core.render_mark import read_export
                if read_export(out)["settings"]["workflow"] != "share":
                    raise ValueError("mark")
                return out
        budget = int(budget*.76)
    raise ValueError("budget")


def handle(handler, size):
    if not size or size > MAX or not _GATE.acquire(False):
        handler.discard_rejected_body(size)
        return handler.json({"error":"share_busy"}, 409)
    try:
        options = json.loads(handler.one_header("X-SAID-Clip") or "{}")
        if not isinstance(options, dict):
            raise ValueError
        split = options["bytes"]
        if type(split) is not int or not 0 < split <= size or (split < size) != (options["mode"] in ("dub","full_mix")):
            raise ValueError
        with tempfile.TemporaryDirectory(prefix="said-share-") as name:
            root = Path(name)
            for filename, remaining in (("source",split), ("voice",size-split)):
                if not remaining:
                    continue
                with (root/filename).open("wb") as file:
                    while remaining:
                        chunk = handler.rfile.read(min(remaining, 262144))
                        if not chunk:
                            raise ValueError
                        file.write(chunk)
                        remaining -= len(chunk)
            result = encode(root, options)
            content = "video/mp4" if result.suffix==".mp4" else "audio/mp4"
            with result.open("rb") as file:
                handler.headers_for(200, content, result.stat().st_size)
                shutil.copyfileobj(file, handler.wfile)
    except ConnectionError:
        return
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, subprocess.SubprocessError) as exc:
        code = str(exc) if isinstance(exc, ValueError) else ""
        handler.json({"error":"share_"+(code if code in ("range","budget","voice","audio","video","layout","picture","sync") else "failed")}, 422)
    finally:
        _GATE.release()
