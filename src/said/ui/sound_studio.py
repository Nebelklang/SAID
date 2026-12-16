"""Private, session-scoped sound jobs. Never write into a source or a project."""
from said._display_copy import messages as _said_display_copy
import array
import errno
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import uuid
from fractions import Fraction
from pathlib import Path

from ..core.jobs import JobLockedError, _while_shared, project_lock, rename_exclusive
from ..core.model_setup import _local_path
from ..core.pack_catalog import plain_path
from ..core.provenance import hash_file
from ..dialogue.readers import _bounded_output, decoded_clock, decoder_workdir
from ..game import foley, foley_worker, mdx_worker, tiger_worker
from ..game.disc import stamp
from ..review.audio import _decode_pcm, pcm_wav, read_pcm
from ..review.dialogue_spatial import LAYOUTS
from . import full_results
from .disc_session import choose

from . import media_preview
_FORMATS = media_preview.FORMATS
_DIALOGUE = ("tiger-dnr", mdx_worker.MODEL)
_LABELS = {mdx_worker.MODEL: [_said_display_copy['ui.sound_studio.message_1'], _said_display_copy['ui.sound_studio.message_2']],
           "tiger-speech": ["A (Mono)", "B (Mono)", "Rest (Mono)"],
           "tiger-dnr": ["Dialog", "Effekte", "Musik", "Rest"]}
_SFX = "sa3-sm-sfx"
_SURROUND = {"5.1": LAYOUTS[0x03F], "5.1(side)": LAYOUTS[0x60F], "7.1": LAYOUTS[0x63F]}


def require(condition):
    if not condition:
        raise ValueError("invalid_sound_request")


def integer(number, maximum):
    require(type(number) is int and 0 <= number <= maximum)
    return number


def source_args(path):
    return ["-protocol_whitelist", "file,pipe", "-f", _FORMATS[path.suffix.lower()], "-i", str(path.absolute())]


class TimelineError(ValueError):
    pass


def _film_clock(path, meta):
    """Read integer frame timestamps in bounded memory, independently of the PCM decode."""
    command = ["ffprobe", "-v", "error", "-threads", "1", "-select_streams", str(meta["index"]),
               "-show_frames", "-show_entries", "frame=pts,stream_index,nb_samples:frame_side_data=",
               "-of", "compact=p=0:nk=0", *source_args(path)]

    def frames(stream):
        while line := stream.readline(4097):
            require(len(line) <= 4096)
            if not line.strip():
                continue
            fields = {}
            for entry in line.strip().split(b"|"):
                name, _, value = entry.partition(b"=")
                if name in (b"pts", b"stream_index", b"nb_samples"):
                    fields[name.decode("ascii")] = int(value)
            yield fields

    try:
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as reader:
            try:
                clock = decoded_clock(frames(reader.stdout), meta["index"], meta["rate"], meta["time_base"])
                require(reader.wait() == 0)
                return clock
            except Exception:
                if reader.poll() is None:
                    reader.kill()
                raise
    except (ValueError, KeyError, ArithmeticError) as exc:
        raise TimelineError("Invalid or discontinuous decoded clock") from exc


def track_length(path, data, stream, rate):
    """Measure from the first decoded sample, excluding a container offset or declared MP3 padding."""
    clock = Fraction(stream["time_base"])
    start = int(stream.get("start_pts", 0)) * clock
    if "duration_ts" in stream:
        duration = int(stream["duration_ts"]) * clock
    elif path.suffix.lower() == ".mkv" and stream.get("tags", {}).get("DURATION"):
        hours, minutes, seconds = stream["tags"]["DURATION"].split(":")
        duration = int(hours)*3600 + int(minutes)*60 + Fraction(seconds) - start
    else:
        container = data["format"]
        duration = Fraction(container["duration"]) + Fraction(container.get("start_time", "0")) - start
    require(0 < duration <= 86400)
    if path.suffix.lower() in (".ogg", ".opus") and stream.get("codec_name") == "opus":
        # The Ogg granule position includes Opus pre-skip. End padding is already excluded.
        excerpt = _bounded_output(["ffprobe", "-v", "error", "-select_streams", "a",
                    "-read_intervals", "%+#1", "-show_packets", "-show_entries",
                    "packet=pts:packet_side_data=skip_samples", "-of", "json",
                    *source_args(path)], 65536, 20)
        packet = json.loads(excerpt)["packets"][0]
        duration -= Fraction(sum(int(s.get("skip_samples", 0)) for s in packet.get("side_data_list", [])), rate)
    elif path.suffix.lower() == ".mp3":
        # Limit the index read to both boundaries. On very short files use a single interval.
        intervals = "0%" if duration <= 2 else f"%+#1,{float(duration)-1:.6f}%+2"
        excerpt = _bounded_output(["ffprobe", "-v", "error", "-select_streams", "a",
                    "-read_intervals", intervals, "-show_packets", "-show_entries",
                    "packet=pts:packet_side_data=skip_samples,discard_padding",
                    "-of", "json", *source_args(path)], 262144, 20)
        packets = json.loads(excerpt)["packets"]
        for packet, field in ((packets[0], "skip_samples"), (packets[-1], "discard_padding")):
            duration -= Fraction(sum(int(s.get(field, 0)) for s in packet.get("side_data_list", [])), rate)
    return duration


def probe(path):
    identity = stamp(plain_path(path))
    suffix = path.suffix.lower()
    if suffix == ".vpk":
        from said.game.valve_vpk import MAGIC
        with path.open("rb") as stream:
            if stream.read(4) == MAGIC:
                meta = media_preview.bank_tracks(path)
                require(identity == stamp(plain_path(path)))
                return identity, meta
    if suffix in media_preview.VGM and media_preview.vgm() and (suffix not in _FORMATS or suffix in {".fsb",".wem",".aax"}):
        try:
            meta = media_preview.vgm_tracks(path)
        except (ValueError, KeyError, TypeError):
            if suffix not in _FORMATS and suffix not in media_preview.DIRECT:
                raise
        else:
            require(identity == stamp(plain_path(path)))
            return identity, meta
    if suffix in media_preview.BANKS | media_preview.DIRECT | media_preview.engine_preview.extensions():
        meta = media_preview.bank_tracks(path)
        require(identity == stamp(plain_path(path)))
        return identity, meta
    require(suffix in _FORMATS)
    data = json.loads(_bounded_output([media_preview.decoder(path,"ffprobe"), "-v", "error",
                      "-show_entries", "stream=index,codec_type,codec_name,sample_rate,channels,channel_layout,duration_ts,time_base,start_pts:stream_disposition=attached_pic:stream_tags=DURATION,title,language:format=duration,start_time",
                      "-of", "json", *source_args(path)], 65536, 20))
    video = next((s for s in data["streams"] if s.get("codec_type")=="video"
                  and not s.get("disposition",{}).get("attached_pic")), None)
    streams = [s for s in data["streams"] if s.get("codec_type","audio")=="audio"]
    if video and not streams:
        seconds = float(data["format"]["duration"])
        require(0 < seconds <= 86400 and identity == stamp(plain_path(path)))
        return identity, dict(name=path.name, video=video["index"], codec=video["codec_name"],
                              revision=uuid.uuid4().hex, available=True, preview_only=True,
                              channels=0, seconds=seconds, limit_ms=math.ceil(seconds*1000))
    require(0 < len(streams) <= 256)
    tracks = []
    seen = set()
    for stream in streams:
        index = stream["index"]
        require(type(index) is int and index >= 0 and index not in seen)
        seen.add(index)
        tags = stream.get("tags", {})
        track = {"index": index, "name": path.name, "codec": stream.get("codec_name", ""),
                 "channels": stream.get("channels"), "available": False}
        for field, limit in (("language", 40), ("title", 120)):
            value = tags.get(field, "")
            track[field] = value if value.isprintable() and len(value) <= limit else ""
        if video:
            track["video"] = video["index"]
        tracks.append(track)
        try:
            rate, channels = int(stream["sample_rate"]), int(stream["channels"])
            require(8000 <= rate <= 96000 and 1 <= channels <= 8)
            if channels == 2:
                track["channel_choices"] = ["#1", "#2"]
                track["layout"] = "stereo" if stream.get("channel_layout") == "stereo" else ""
            elif channels > 2:
                layout = stream.get("channel_layout", "")
                names = _SURROUND.get(layout)
                if names is not None:
                    require(len(names) == channels)
                track["layout"] = layout if names else ""
                track["channel_choices"] = list(names) if names else [f"#{i+1}" for i in range(channels)]
            duration = track_length(path, data, stream, rate)
            require(duration > 0)
        except (ValueError, KeyError, TypeError, ArithmeticError, IndexError):
            continue
        track.update(limit_ms=math.ceil(duration*1000), frames=round(duration*rate),
                     first_pts=stream.get("start_pts"), time_base=stream["time_base"],
                     seconds=float(duration), rate=rate, channels=channels,
                     revision=uuid.uuid4().hex, available=True)
    require(identity == stamp(plain_path(path)))
    if len(tracks) == 1 and tracks[0]["available"]:
        return identity, tracks[0]
    return identity, {"name": path.name, "tracks": tracks}


def extract(source, data, stage):
    path, identity, meta = source
    require(identity == stamp(plain_path(path)))
    start, end = data["start_ms"], data["end_ms"]
    rate, channels = meta["rate"], meta["channels"]
    selection = ""
    if channels > 2 or "channel" in data:
        choices = meta["channel_choices"]
        selected = choices.index(data["channel"])
        # Use the decoded channel ordinal only. No matrix coefficients or layout inference.
        selection = f",pan=mono|c0=c{selected}"
        data["source_channels"] = channels
        data["channel_index"] = selected
        data["channel_layout"] = meta["layout"]
        channels = 1
    first = round(Fraction(start * rate, 1000))
    stop = round(Fraction(end * rate, 1000))
    if end == meta["limit_ms"] and path.suffix.lower() in (".mp4", ".m4a"):
        stop = min(stop, meta["frames"])
    frames = stop - first
    require(frames > 0)
    limit = (frames + 1) * 4 * channels
    raw = _bounded_output([media_preview.decoder(path), "-nostdin", "-v", "error", "-xerror",
                           *(["-guess_layout_max", "0"] if selection else []),
                           *source_args(path), "-map", f"0:{meta['index']}", "-vn", "-sn", "-dn",
                           "-af", f"atrim=start_sample={first}:end_sample={stop}{selection}",
                           "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"], limit, 60)
    require(identity == stamp(plain_path(path)) and len(raw) % (channels*4) == 0)
    actual = len(raw) // (channels*4)
    require(actual == frames or (end == meta["limit_ms"] and 0 < actual <= frames
                                 and frames-actual <= math.ceil(rate/1000)))
    data["stream_index"] = meta["index"]
    data["window"] = {"start_sample": first, "end_sample": first+actual, "rate": rate,
                      "track_first_pts": meta["first_pts"], "time_base": meta["time_base"]}
    with (stage/"0.wav").open("xb") as file:
        file.write(pcm_wav({"sample_rate": rate, "channels": channels}, raw))
    return raw


def mono_loss_windows(pcm, rate):
    """Review only. Positions are relative to the extracted stereo clip."""
    frames = len(pcm)//8
    hop = max(1, round(rate/20))
    size = min(frames, hop*2)
    result = []
    view = memoryview(pcm)

    def energies(first, end):
        stereo = mono = 0.0
        for left, right in struct.iter_unpack("<ff", view[first*8:end*8]):
            stereo += left*left + right*right
            mono += (left+right)*(left+right)
        return stereo/2, mono/4

    def check(first, stereo, mono):
        if stereo <= size*1e-6 or mono > stereo*10**(-1.2):
            return
        end = first + size
        if result and result[-1]["end"] >= first:
            result[-1]["end"] = end
        else:
            result.append({"first": first, "end": end})

    if frames <= size:
        check(0, *energies(0, frames))
    else:
        previous = energies(0, hop)
        for end in range(size, frames+1, hop):
            current = energies(end-hop, end)
            check(end-size, previous[0]+current[0], previous[1]+current[1])
            previous = current
        if frames % hop:
            check(frames-size, *energies(frames-size, frames))
    return result


def cancels_in_mono(pcm):
    """Only reject exact cancellation of a non-silent stereo signal."""
    active = False
    for left, right in struct.iter_unpack("<ff", pcm):
        if left != -right:
            return False
        if left:
            active = True
    return active


def configured(name):
    value = os.environ.get("SAID_"+name)
    if value and Path(value).is_absolute():
        return Path(value)
    return None


def worker(python, module, *args, progress=None):
    require(python and python.is_file())
    command = [python, "-I", "-B", Path(module.__file__).absolute(), *args]
    gpu=module is tiger_worker and "scene-cuda" in args
    if os.environ.get("SAID_CPU_ADMISSION"):
        hub = configured("CPU_ADMISSION")
        host = configured("HUB_PYTHON")
        require(host and hub and host.is_file() and hub.is_file())
        wait_s = "3600" if module is mdx_worker and len(args) == 3 else ("180" if gpu else "600")
        command = [host, "-I", "-B", hub, "--name", "said-sound-functional", "--ram-mib", "5800",
                   "--vram-mib", "4096" if gpu else "0", *([] if gpu else ["--cpu-only"]),
                   "--warte-s", wait_s, "--nachlauf-s", "5", "--", *command]
    # Retain only fixed admission and progress signals, never worker text.
    granted = not os.environ.get("SAID_CPU_ADMISSION")
    if progress:
        progress("processing" if granted else "queued")
    with subprocess.Popen(command, env=dict(os.environ, CUDA_VISIBLE_DEVICES=os.getenv("CUDA_VISIBLE_DEVICES","0") if gpu else "-1", HF_HUB_OFFLINE="1",
                          OMP_NUM_THREADS="2"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        while line := proc.stdout.readline(8192):
            if granted and module in (mdx_worker,tiger_worker) and line.startswith(b"SAID_MDX_FRAMES ") and progress:
                _, done, total = line.split()
                progress((int(done), int(total)))
            if granted and module is mdx_worker and line.strip() == b"SAID_MDX_BATCH" and progress:
                progress("mdx_batch")
            if not granted and line.startswith(b"Exklusiver Slot erteilt" if gpu else b"CPU-only-Slot erteilt"):
                granted = True
                if progress:
                    progress("processing")
        status = proc.wait()
    if status:
        if not granted:
            raise AdmissionError("CPU admission unavailable")
        raise subprocess.CalledProcessError(status, command)


class AdmissionError(RuntimeError):
    """The host did not report a CPU slot before its launcher exited."""


def _scene_bounds(cues):
    start = max(0, min(c["at_ms"] for c in cues) - 1000)
    positions = set()
    for cue in cues:
        trim = cue.get("trim_frames", 0)
        origin = cue["at_ms"]*48 - trim
        require(0 <= trim < cue["length48"] and (cue["id"], origin) not in positions)
        require(origin + cue["length48"] <= (start+30000)*48)
        positions.add((cue["id"], origin))
    return start


def scene_audio(cues, fetch):
    """Audition effects on a 48 kHz clock. Keep each original take intact."""
    start = _scene_bounds(cues)
    decoded = {}
    mix = array.array("d")
    for cue in cues:
        if cue["id"] not in decoded:
            raw = fetch(cue["id"], "0.wav")
            require(hashlib.sha256(raw).hexdigest() == cue["sha256"])
            info, pcm, _ = _decode_pcm(Path("0.wav"), raw, require_pcm16=True)
            rate, channels = info["sample_rate"], info["channels"]
            require(rate in (44100, 48000) and channels in (1, 2) and 0 < info["frames"] <= 5*rate)
            if rate != 48000:
                pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-f", "f32le",
                                      "-ar", str(rate), "-ac", str(channels), "-i", "pipe:0",
                                      "-ar", "48000", "-f", "f32le", "pipe:1"],
                                     input=pcm, capture_output=True,
                                     timeout=15, check=True).stdout
            samples = array.array("f", pcm)
            if sys.byteorder != "little":
                samples.byteswap()
            decoded[cue["id"]] = rate, channels, samples
        rate, channels, samples = decoded[cue["id"]]
        offset = (cue["at_ms"] - start)*48
        frames = len(samples)//channels
        require(len(samples) == frames*channels and frames == cue["length48"])
        trim = cue.get("trim_frames", 0)
        if trim:
            require(rate == 48000 and trim == cue["contact_frames"] and not any(samples[:trim*channels]))
        end = offset + frames - trim
        cue.update(offset_frames=offset, source_rate=rate, source_channels=channels)
        if end*2 > len(mix):
            mix.extend(array.array("d", [0.0])*(end*2-len(mix)))
        factor = cue.get("percent", 100)/100
        for i in range(trim, frames):
            j = (offset+i-trim)*2
            mix[j] += samples[i*channels]*factor
            mix[j+1] += samples[i*channels+channels-1]*factor
    require(all(math.isfinite(v) for v in mix))
    gain = 1.0/max(1.0, max(map(abs, mix)))
    result = array.array("f", (v*gain for v in mix))
    if sys.byteorder != "little":
        result.byteswap()
    clock = {"start_ms": start, "sample_rate": 48000, "frames": len(mix)//2, "channels": 2, "gain": gain}
    return clock, pcm_wav(clock, result.tobytes())


class SoundStudio:
    def __init__(self, base):
        self.base = base / "sound-studio"
        self.busy = threading.Lock()
        self.sources = {}
        self.jobs = {}
        self.hashes = {}
        self.dialogues = {}
        self.last_scene=None
        self.effects = {}
        self.root, self.python = configured("TIGER_ROOT"), configured("TIGER_PYTHON")
        self.mdx_python, self.mdx_root = configured("MDX_PYTHON"), configured("MDX_ROOT")
        self.runtime, self.models = configured("SFX_RUNTIME"), configured("SFX_MODELS")

        self.setup = None
        self.workspaces = {}
        self.tiger_home = self.base.parent / "models" / "tiger"
        self.dialogue_root = self.root or self.tiger_home
        if not self.python:
            import sys
            from importlib.util import find_spec
            if all(find_spec(k) for k in ("torch","safetensors","soundfile","scipy","einops")):
                self.python = Path(sys.executable)

    def preferences(self, data):
        from ..core.jobs import project_lock, write_receipt
        from ..review.files import read_stable_bytes
        scope = data.get("workspace","")
        require(isinstance(scope,str) and (not scope or scope in self.workspaces))
        require(set(data) <= {"action","workspace","value","auto","revision","prepare"})
        path = self.base/"dialogue-defaults.json"
        def read():
            if not os.path.lexists(path):
                return {"revision":0,"default":"tiger-dnr","overrides":{},"auto":True}
            plain_path(path)
            return json.loads(read_stable_bytes(path,limit=4*1024**2))
        if "value" in data or "auto" in data:
            self.base.mkdir(mode=0o700,parents=True,exist_ok=True)
            plain_path(self.base,directory=True)
            with project_lock(self.base,"dialogue-defaults",write_status=False):
                cfg=read()
                require(data.get("revision")==cfg["revision"])
                if "auto" in data:
                    require(not scope and type(data["auto"]) is bool)
                    cfg["auto"]=data["auto"]
                if "value" in data:
                    value=data["value"]
                    if scope and value=="inherit":
                        cfg["overrides"].pop(scope,None)
                    else:
                        require(value in _DIALOGUE)
                        if scope:
                            cfg["overrides"][scope]=value
                        else:
                            cfg["default"]=value
                cfg["revision"]+=1
                write_receipt(path,cfg)
        cfg=read()
        selected=cfg["overrides"].get(scope,"inherit") if scope else cfg["default"]
        model=cfg["default"] if selected=="inherit" else selected
        require(model in _DIALOGUE)
        state="ready" if self.available(model) else "missing"
        if model=="tiger-dnr" and state=="missing" and self.setup and not self.setup.read_only:
            setup=self.setup
            with setup.lock:
                row=next((r for r in setup.downloads.rows if r["kind"]=="tiger"),None)
                if row:
                    state=row["state"] if row["state"]!="installed" else "runtime"
                elif cfg["auto"] and data.get("prepare") is True and not (self.tiger_home/"DnR").exists():
                    try:
                        setup._begin_install(dict(install="tiger",variant="tiger-dnr",
                            parent=str(self.tiger_home),revision=setup.revision),describe=False)
                        state="queued"
                    except (ValueError,OSError,RuntimeError):
                        state="blocked"
        return dict(model=model,selection=selected,auto=cfg["auto"],revision=cfg["revision"],state=state)

    def available(self, model):
        try:
            if model == mdx_worker.MODEL:
                return mdx_worker.installed(self.mdx_python, self.mdx_root)
            if model == _SFX:
                return bool(self.runtime and self.models and foley_worker.installed(self.runtime, self.models))
            if self.python and self.python.is_file() and (self.root or model=="tiger-dnr"):
                if model=="tiger-dnr":
                    if self.root and self.root!=self.tiger_home:
                        try:
                            tiger_worker.inputs(self.root, model)
                            self.dialogue_root=self.root
                            return True
                        except (OSError,ValueError):
                            pass
                    from ..core.tiger_assets import runtime
                    if not (self.tiger_home/"DnR").is_dir():
                        return False
                    runtime(self.tiger_home)
                    self.dialogue_root=self.tiger_home
                else:
                    tiger_worker.inputs(self.root, model)
                return True
        except (ValueError, KeyError, OSError):
            pass
        return False

    def scene_dialogue(self, samples, rate, model="tiger-dnr"):
        """One short, isolated job. Keep only the estimated speech in memory."""
        import numpy as np
        import soundfile as sf
        import tempfile
        if model not in _DIALOGUE or not self.available(model):
            raise ValueError("scene_model")
        mdx=model==mdx_worker.MODEL
        if mdx and (len(samples)>30*rate or samples.shape[1]>2):
            raise ValueError("mdx_scene_size")
        key=(model,samples.shape,rate,hashlib.sha256(samples.tobytes()).digest())
        if self.last_scene and self.last_scene[0]==key:
            return self.last_scene[1],dict(self.last_scene[2],cached=True)
        self.base.mkdir(mode=0o700,parents=True,exist_ok=True)
        plain_path(self.base,directory=True)
        use_gpu=(os.environ.get("CUDA_VISIBLE_DEVICES")!="-1" and
                 (shutil.which("nvidia-smi") or os.getenv("SAID_SCENE_CUDA")=="1"))
        devices=("cuda","cpu") if use_gpu and not mdx else ("cpu",)
        for device in devices:
            with tempfile.TemporaryDirectory(prefix="dialogue-",dir=self.base) as temp:
                stage=Path(temp)
                sf.write(stage/"0.wav",samples,rate,subtype="FLOAT")
                try:
                    if mdx:
                        worker(self.mdx_python,mdx_worker,self.mdx_root,stage)
                    else:
                        worker(self.python,tiger_worker,self.dialogue_root,model,stage,"scene-"+device)
                    voice,hz=sf.read(stage/"1.wav",dtype="float32",always_2d=True)
                except (AdmissionError,subprocess.CalledProcessError,OSError,RuntimeError):
                    if device=="cuda":
                        continue
                    raise ValueError("scene_model") from None
                if hz!=rate or voice.shape!=samples.shape or not np.isfinite(voice).all():
                    raise ValueError("scene_model")
                proof=dict(engine=model,device=device,
                           weights=mdx_worker.WEIGHT_SHA if mdx else tiger_worker.PINS[model][2],
                           runtime=mdx_worker.RUNTIME if mdx else tiger_worker.RUNTIME)
                if voice.nbytes<=32*1024**2:
                    self.last_scene=(key,voice,proof)
                return voice,proof

    def describe(self, query):
        if query:
            require(set(query) == {"id"} and len(query["id"]) == 1)
            return self.jobs[query["id"][0]]
        models = []
        for key, name, task in (("tiger-speech", "TIGER Speech", "speakers"),
                                ("tiger-dnr", "TIGER DnR", "dialogue"),
                                (mdx_worker.MODEL, "MDX23C · CPU", "dialogue"),
                                (_SFX, "Stable Audio 3 Small-SFX", "effects")):
            ok = self.available(key)
            item = {"id": key, "name": name, "task": task, "available": ok,
                        "reason": "" if ok else _said_display_copy['ui.sound_studio.message_4']}
            if key == _SFX:
                item["effect_ids"] = list(foley_worker.EFFECT_IDS)
            models.append(item)
        effects = foley.effects() + [{"id": k, "name": n, "model_only": True, "examples": []}
                                     for k, n in (("door-close", _said_display_copy['ui.sound_studio.message_7']), ("footstep", _said_display_copy['ui.sound_studio.message_8']))]
        from . import dialogue_bed
        return {"models": models, "effects": effects, "limit_seconds": 30, "extract": True,
                "speech_bed":dialogue_bed.available(),"dialogue_defaults":True,
                "playback": {"extensions": sorted(media_preview.extensions()), "vgmstream": bool(media_preview.vgm()),
                             "bink_tools": bool(os.getenv("SAID_BINK_TOOLS"))}}

    def action(self, data):
        if data.get("action")=="dialogue_preferences":
            return self.preferences(data)
        if data.get("action") in ("voice_take","voice_status") and getattr(self,"media_setup",None):
            self.media_setup.wait_lava()
        if data == {"action":"voice_status"}:
            from .. import voice_finish
            return voice_finish.action(data)
        require(self.busy.acquire(False))
        started = False
        try:
            if data.get("action") in ("voice_finish","voice_origin","voice_take","voice_scene"):
                from .. import voice_finish
                from ..core import diagnostics
                try:
                    with diagnostics.job("sound_studio") as run:
                        run.step("prepare")
                        run.step("infer")
                        if data["action"]=="voice_scene":
                            from .. import voice_scene
                            packet=dict(data)
                            scope=packet.pop("workspace","")
                            if packet.get("scene_mode")=="mix":
                                pref=self.preferences({"workspace":scope,"prepare":True})
                                require(packet.pop("model",pref["model"])==pref["model"])
                                return voice_scene.action(packet, separate=lambda x,hz:self.scene_dialogue(x,hz,pref["model"]))
                            return voice_scene.action(packet, separate=self.scene_dialogue)
                        return voice_finish.action(data)
                except ImportError:
                    return {"problem": "audio_missing"}
                except ValueError as exc:
                    return {"problem": str(exc) if str(exc) in ("lava_model", "moss_missing", "moss_failed", "voice_reference",
                            "scene_layout","scene_stereo","scene_grid","scene_unclear","scene_size","scene_model","mdx_scene_size") else "voice_input"}
            if data == {"action": "pick"}:
                path = choose("sound")
                if not path:
                    return {"cancelled": True}
                path = Path(_local_path(path))
                self.sources = {}
                identity, meta = probe(path)
                self.sources = {t["revision"]: (path, identity, t) for t in meta.get("tracks", [meta]) if t["available"]}
                if any("_ref" in t for t in meta.get("tracks", ())):
                    return {**meta, "tracks": [{k:v for k,v in t.items() if k != "_ref"} for t in meta["tracks"]]}
                return meta
            if data.get("action") == "listen":
                require(set(data) == {"action","revision","start_ms","picture","confirmed"}
                        and data["confirmed"] is True and type(data["picture"]) is bool)
                path, identity, track = self.sources[data["revision"]]
                start = integer(data["start_ms"], track.get("limit_ms", 86400000)-1)
                require(identity == stamp(plain_path(path)))
                result = media_preview.play(path, track, start, data["picture"])
                require(identity == stamp(plain_path(path)))
                return result
            source = None
            if data.get("action") == "separate_full":
                require(set(data)-{"speech_bed"} == {"action", "model", "revision", "confirmed"} and data["confirmed"] is True
                        and type(data.get("speech_bed",False)) is bool
                        and data["model"] in _DIALOGUE and self.available(data["model"]))
                source = self.sources.get(data["revision"])
                require(source is not None and not source[2].get("preview_only"))
            elif data.get("action") == "swap":
                require(set(data)-{"fade_frames"} == {"action", "parent", "first", "end", "confirmed"}
                        and data["confirmed"] is True)
                parent = data["parent"]
                require(isinstance(parent, str) and parent in self.jobs)
                previous = self.jobs[parent]
                require(previous.get("can_swap") is True and previous["state"] == "ready")
                grid = previous["comparison"]
                require(type(data["first"]) is int and type(data["end"]) is int
                        and 0 <= data["first"] < data["end"] <= grid["frames"])
                fade = data.get("fade_frames", 0)
                edges = int(data["first"] > 0) + int(data["end"] < grid["frames"])
                require(type(fade) is int and (fade == 0 or
                        (edges and fade >= 3 and edges*fade <= data["end"]-data["first"])))
                if fade:
                    data = {**data, "curve": "raised-cosine-v1"}
                names = ["1.wav", "2.wav"]
                data = {**data, "root": grid["root"], "parent_tracks": names,
                        "parent_hashes": [self.hashes[parent][name] for name in names],
                        "window": {"rate": grid["rate"], "start_sample": grid["first"],
                                   "end_sample": grid["first"]+grid["frames"]}}
            elif data.get("action") == "scene":
                legacy = "ids" in data
                field = "ids" if legacy else "placements"
                rows = data.get(field)
                require(set(data) == {"action", field} and isinstance(rows, list) and 1 <= len(rows) <= 16)
                cues = []
                for row in rows:
                    if not legacy:
                        require(isinstance(row, dict) and set(row)-{"contact"} == {"id", "at_ms", "percent"})
                    k = row if legacy else row["id"]
                    require(isinstance(k, str) and k in self.effects and self.jobs[k]["state"] == "ready")
                    cue = dict(self.effects[k])
                    if not legacy:
                        cue["original_ms"] = cue["at_ms"]
                        cue["at_ms"] = integer(row["at_ms"], 86400000)
                        cue["percent"] = integer(row["percent"], 200)
                        require(cue["percent"] > 0 and type(row.get("contact", False)) is bool)
                        if row.get("contact"):
                            require("contact_frames" in cue)
                            cue.update(contact=True, trim_frames=cue["contact_frames"])
                    cues.append(cue)
                _scene_bounds(cues)
                data = {"action": "scene", "cues": cues}
            elif data.get("action") in ("split_dialogue", "split_original"):
                require(set(data) - {"split_channel"} == {"action", "parent", "confirmed"} and data["confirmed"] is True)
                parent = data["parent"]
                require(isinstance(parent, str) and parent in self.dialogues and self.available("tiger-speech"))
                track = "1.wav" if data["action"] == "split_dialogue" else "0.wav"
                if "split_channel" in data:
                    require(data["split_channel"] in ("#1", "#2") and self.dialogues[parent]["dialogue_channels"] == 2)
                data = {**data, **self.dialogues[parent], "model": "tiger-speech",
                        "parent_track": track, "parent_sha256": self.hashes[parent][track]}
            elif data.get("action") in ("separate", "extract"):
                fields = {"action", "revision", "start_ms", "end_ms", "confirmed"}
                if data["action"] == "separate":
                    fields.add("model")
                source = self.sources.get(data.get("revision"))
                require(source is not None and not source[2].get("preview_only"))
                if source[2]["channels"] > 2 or (source[2]["channels"] == 2 and "channel" in data):
                    fields.add("channel")
                    require(data.get("channel") in source[2]["channel_choices"])
                require(set(data) == fields and data["confirmed"] is True)
                maximum = source[2]["limit_ms"]
                require(0 < integer(data["end_ms"], maximum)-integer(data["start_ms"], maximum) <= 30000)
                if data["action"] == "separate":
                    require(data["model"] in _LABELS and self.available(data["model"]))
            else:
                require(data.get("action") == "effect" and
                        set(data)-{"model"} == {"action", "effect", "prompt", "at_ms", "seed"})
                integer(data["at_ms"], 86400000)
                integer(data["seed"], 2147483647)
                require(isinstance(data["prompt"], str) and len(data["prompt"]) <= 300)
                if "model" in data:
                    require(data["model"] == _SFX and self.available(_SFX) and not data["prompt"]
                            and data["effect"] in foley_worker.EFFECT_IDS)
                else:
                    require(data["effect"] in {e["id"] for e in foley.effects()})
                    require(data["effect"] != "auto" or data["prompt"].strip())
            key = uuid.uuid4().hex
            self.jobs[key] = {"id": key, "state": "running", "tracks": [], "message": "", "folder": ""}
            threading.Thread(target=self.process, args=(key, dict(data), source), daemon=False).start()
            started = True
            return self.jobs[key]
        finally:
            if not started:
                self.busy.release()

    def _swap(self, stage, data):
        # Both inputs belong to the same verified pair. Swap complete float32
        # words in [first, end), relative to the original comparison window.
        window = data["window"]
        stems = []
        for name, digest in zip(data["parent_tracks"], data["parent_hashes"], strict=True):
            raw = self.audio(data["parent"], name)
            info, pcm, _ = _decode_pcm(stage/name, raw, include_file_sha256=True)
            require(info["file_sha256"] == digest and info["channels"] == 1
                    and info["sample_rate"] == window["rate"]
                    and info["frames"] == window["end_sample"]-window["start_sample"])
            stems.append(bytearray(pcm))
        a, b = stems
        region = slice(data["first"]*4, data["end"]*4)
        a[region], b[region] = b[region], a[region]
        fade = data.get("fade_frames", 0)
        if fade:
            # Mirror comp_seams' complementary raised cosine in the standalone
            # SDK. Both sides share the same weights in reverse order.
            edges = []
            if data["first"]:
                edges.append((data["first"], 1))
            if data["end"] < window["end_sample"]-window["start_sample"]:
                edges.append((data["end"]-1, -1))
            for j in range(fade-1):
                w = .5 - .5*math.cos(math.pi*j/(fade-1))
                for start, step in edges:
                    offset = (start+step*j)*4
                    x = struct.unpack_from("<f", a, offset)[0]
                    y = struct.unpack_from("<f", b, offset)[0]
                    struct.pack_into("<f", a, offset, w*x+(1-w)*y)
                    struct.pack_into("<f", b, offset, w*y+(1-w)*x)
        hashes = []
        for i, samples in enumerate(stems, 1):
            wav = pcm_wav({"sample_rate": window["rate"], "channels": 1}, bytes(samples))
            hashes.append(hashlib.sha256(wav).hexdigest())
            with (stage/f"{i}.wav").open("xb") as file:
                file.write(wav)
        return hashes

    def _full_track(self, key, source, data, stage, progress):
        path, identity, meta = source
        rate, channels = meta["rate"], meta["channels"]
        require(stamp(plain_path(path)) == identity)
        # Keep the actual decoded sample count, never the rounded container duration.
        first_pts, expected = meta["first_pts"], None
        if path.suffix.lower() in (".mkv", ".mp4", ".m4a"):
            first_pts, expected = _film_clock(path, meta)
        progress("lookup")
        decode = [media_preview.decoder(path), "-nostdin", "-n", "-v", "error", "-xerror", "-threads", "1",
                  "-guess_layout_max", "0", *source_args(path), "-map", f"0:{meta['index']}",
                  "-vn", "-sn", "-dn", "-map_metadata", "-1", "-c:a", "pcm_f32le"]
        with decoder_workdir(decode) as cwd:
            line = subprocess.check_output([*decode, "-f", "hash", "-hash", "sha256", "pipe:1"],
                                           cwd=cwd, env={**os.environ, "SENTRY_DSN": ""},
                                           stderr=subprocess.DEVNULL).decode("ascii").strip()
        require(line.startswith("SHA256=") and len(line)==71 and stamp(plain_path(path))==identity)
        tiger=data["model"]=="tiger-dnr"
        root=self.dialogue_root if tiger else self.mdx_root
        device="cuda" if os.environ.get("CUDA_VISIBLE_DEVICES")!="-1" and (shutil.which("nvidia-smi") or os.getenv("SAID_SCENE_CUDA")=="1") else "cpu"
        context = full_results.identity(meta, first_pts, expected, line[7:], self.python if tiger else self.mdx_python,
                                        tiger_device=device if tiger else None)
        folder = full_results.destination(self.base, context)
        layout = meta.get("layout", "")
        lfe = _SURROUND[layout].index("LFE") if layout in _SURROUND else -1

        protect=data.pop("speech_bed",False)
        def ready(frames, reused, resumed=0):
            extra={}
            if protect:
                from . import dialogue_bed
                progress((0,2*frames))
                progress("speech_bed")
                try:
                    extra=dialogue_bed.render(folder,frames,rate,channels,lfe,progress)
                except (ImportError,RuntimeError,ValueError,OSError,KeyError,TypeError):
                    extra={"bed_issue":True}
            # Never route film-sized WAVs into the bounded preview or reference APIs.
            self.jobs[key] = {"id": key, "state": "ready", "folder": str(folder), "tracks": [],
                              "full_track": True, "frames": frames, "rate": rate, "channels": channels,
                              "stream_index": meta["index"], "message": "", "reused": reused, "resumed_frames": resumed,**extra}

        if os.path.lexists(folder):
            try:
                frames = full_results.read(folder, context, lfe, root)
            except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
                raise full_results.InvalidResult(str(folder)) from exc
            require(stamp(plain_path(path)) == identity)
            ready(frames, True)
            return
        pending = self.base / ("resume-" + folder.name + ".pending")
        if os.path.lexists(pending):
            try:
                if os.path.lexists(pending / "receipt.sha256"):
                    frames = full_results.read(pending, context, lfe, root)
                    require(stamp(plain_path(path)) == identity)
                    self._finish_publish(pending, folder)
                    ready(frames, True)
                    return
                progress("checkpoint")
                remaining, saved = full_results.pending_space(pending, context)
                self.jobs[key] = {**self.jobs[key], "checkpoint_frames": saved, "rate": rate}
            except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
                raise full_results.InvalidResult(str(pending)) from exc
        else:
            needed = (4 if protect else 3) * (expected or meta["frames"]) * channels * 4
            if shutil.disk_usage(self.base).free < needed + 64 * 1024**2:
                raise OSError(errno.ENOSPC, "Insufficient space for full-track WAVs")
            stage.mkdir(mode=0o700)
            original = stage / "0.wav"
            with decoder_workdir(decode) as cwd:
                subprocess.run([*decode, "-rf64", "auto", "-f", "wav", str(original.absolute())], check=True,
                               cwd=cwd, env={**os.environ, "SENTRY_DSN": ""},
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            require(stamp(plain_path(path)) == identity)
            if expected is not None:
                try:
                    mdx_worker._header(original, expected * channels * 4)
                except ValueError as exc:
                    raise TimelineError("Decoded sample count differs") from exc
            remaining = 2 * plain_path(original).st_size
            rename_exclusive(stage, pending)
        stage = pending
        if protect:
            remaining += plain_path(stage / "0.wav").st_size
        if shutil.disk_usage(stage).free < remaining + 64 * 1024**2:
            raise OSError(errno.ENOSPC, "Insufficient space after decoding")
        if not os.path.lexists(stage / "model.json"):
            try:
                if tiger:
                    worker(self.python,tiger_worker,root,"tiger-dnr",stage,"scene-"+device,str(lfe),progress=progress)
                else:
                    worker(self.mdx_python, mdx_worker, root, stage, str(lfe), progress=progress)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                if os.path.lexists(stage / "checkpoint.json"):
                    try:
                        saved = full_results.interrupted_frames(stage, channels)
                    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
                        raise full_results.InvalidResult(str(stage)) from exc
                    self.jobs[key] = {**self.jobs[key], "checkpoint_frames": saved, "rate": rate}
                raise
        else:
            plain_path(stage / "model.json")
            if tiger:
                tiger_worker.inputs(root,"tiger-dnr")
            else:
                mdx_worker.verify(root)
        progress("verify")
        report = json.loads((stage / "model.json").read_bytes())
        frames = report["samples"]
        require(stamp(plain_path(path)) == identity)
        proofs = full_results.proofs(stage, report, context, lfe)
        data["identity"] = context
        data.update(stream_index=meta["index"], channel_layout=layout,
                    window={"start_sample": 0, "end_sample": frames, "rate": rate,
                            "track_first_pts": first_pts, "time_base": meta["time_base"]})
        require(stamp(plain_path(path)) == identity)
        self._publish(stage, folder.name, data, proofs, report)
        ready(frames, False, report.get("resumed_frames", 0))

    def _publish(self, stage, key, data, proofs, report):
        receipt = stage/"receipt.json"
        payload = {"request": data, "tracks": proofs, "model": report, "review_required": True}
        if data.get("action") == "separate_full":
            if os.path.lexists(receipt):
                plain_path(receipt)
                require(receipt.stat().st_size <= 131072 and json.loads(receipt.read_bytes()) == payload)
            else:
                temp = stage / ("receipt-" + uuid.uuid4().hex)
                with temp.open("x", encoding="utf8") as file:
                    json.dump(payload, file, allow_nan=False)
                rename_exclusive(temp, receipt)
            temp = stage / ("seal-" + uuid.uuid4().hex)
            with temp.open("x", encoding="ascii") as seal:
                seal.write(hash_file(receipt))
            rename_exclusive(temp, stage/"receipt.sha256")
        else:
            with receipt.open("x", encoding="utf8") as file:
                json.dump(payload, file, allow_nan=False)
        return self._finish_publish(stage, self.base/key)

    def _finish_publish(self, stage, folder):
        created = stage.lstat()

        def publish():
            require(os.path.samestat(created, stage.lstat()))
            rename_exclusive(stage, folder)

        _while_shared(publish, 10.0)
        return folder

    def process(self, key, data, source):
        from ..core import diagnostics
        with diagnostics.job("sound_studio") as run:
            run.step("prepare")
            return self._process_traced(key, data, source, run)

    def _process_traced(self, key, data, source, run):
        def progress(step):
            if isinstance(step, tuple):
                self.jobs[key] = {**self.jobs[key], "processed": step[0], "total": step[1]}
            elif step == "mdx_batch":
                self.jobs[key] = {**self.jobs[key], "batches": self.jobs[key].get("batches", 0) + 1}
            else:
                self.jobs[key] = {**self.jobs[key], "phase": step, "full_track": data["action"] == "separate_full"}

        phase = "prepare"
        try:
            stage = self.base/(key+".pending")
            if data["action"] != "separate_full":
                stage.mkdir(mode=0o700, parents=True)
            model = data.get("model")
            labels = [_said_display_copy['ui.sound_studio.message_3']]
            prompt = data.pop("prompt", "")
            phase = "render"
            if data["action"] == "separate_full":
                phase = "full_track"
                run.step("separate")
                self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
                plain_path(self.base,directory=True)
                with project_lock(self.base,"full-track",write_status=False):
                    self._full_track(key, source, data, stage, progress)
                return
            swap = data["action"] == "swap"
            if swap:
                phase = "dialogue"
                changed = self._swap(stage, data)
                labels = _LABELS["tiger-speech"][:2]
            elif data["action"] == "scene":
                phase = "scene"
                data["clock"], wav = scene_audio(data["cues"], self.audio)
                labels = [_said_display_copy['ui.sound_studio.message_5']]
                with (stage/"0.wav").open("xb") as file:
                    file.write(wav)
            elif source or "parent_track" in data:
                if source:
                    pcm = extract(source, data, stage)
                    labels = ["Original " + data["channel"] if "channel" in data else "Original"]
                else:
                    phase = "dialogue"
                    raw = self.audio(data["parent"], data["parent_track"])
                    require(hashlib.sha256(raw).hexdigest() == data["parent_sha256"])
                    if "split_channel" in data:
                        info, pcm, _ = _decode_pcm(stage/"0.wav", raw)
                        window = data["window"]
                        require(info["channels"] == 2 and info["sample_rate"] == window["rate"]
                                and info["frames"] == window["end_sample"] - window["start_sample"])
                        # Select intact four-byte words without float conversion or resampling.
                        words = memoryview(pcm).cast("I")
                        require(words.itemsize == 4)
                        index = 0 if data["split_channel"] == "#1" else 1
                        raw = pcm_wav({"sample_rate": info["sample_rate"], "channels": 1}, words[index::2].tobytes())
                        data["split_sha256"] = hashlib.sha256(raw).hexdigest()
                        del words, pcm
                    with (stage/"0.wav").open("xb") as file:
                        file.write(raw)
                    labels = ["Dialog" if data["parent_track"] == "1.wav" else "Original"]
                    if "split_channel" in data:
                        labels[0] += " " + data["split_channel"]
                    phase = "render"
                if model == "tiger-speech" and "channel" not in data and "split_channel" not in data:
                    channels = source[2]["channels"] if source else data["dialogue_channels"]
                    if channels == 2:
                        if not source:
                            _, pcm, _ = _decode_pcm(stage/"0.wav", raw)
                        if cancels_in_mono(pcm):
                            phase = "mono_cancel"
                            raise ValueError(phase)
                if source:
                    del pcm
                if model:
                    phase = "separation"
                    run.step("separate")
                    if model == mdx_worker.MODEL:
                        worker(self.mdx_python, mdx_worker, self.mdx_root, stage, progress=progress)
                    else:
                        worker(self.python, tiger_worker, self.dialogue_root if model=="tiger-dnr" else self.root, model, stage, progress=progress)
                    labels.extend(_LABELS[model])
            elif model == _SFX:
                run.step("generate")
                python = self.runtime/".venv/Scripts/python.exe"
                require(hashlib.sha256(python.read_bytes()).hexdigest() ==
                        "909bee13773beb499d629c759d164c09747a785d7b7b6104783b444bd074862d")
                worker(python, foley_worker, self.runtime, self.models, data["effect"], str(data["seed"]), stage,
                       progress=progress)
            else:
                data["resolved"], wav = foley.render(data["effect"], prompt, data["seed"])
                with (stage/"0.wav").open("xb") as file:
                    file.write(wav)
            phase = "verify"
            run.step("verify")
            report = json.loads((stage/"model.json").read_bytes()) if model else {}
            expected_channels = 1 if "split_channel" in data else data.get("dialogue_channels")
            if source:
                expected_channels = 1 if "channel" in data else source[2]["channels"]
            tracks, proofs = [], {}
            for i, label in enumerate(labels):
                name = f"{i+1 if swap else i}.wav"
                path = stage/name
                require(plain_path(path).st_size <= 25_000_000)
                info, decoded, _ = read_pcm(path, include_file_sha256=True)
                info.pop("path", None)
                proofs[name] = info
                if swap:
                    require(info["file_sha256"] == changed[i])
                if "parent_sha256" in data and not i:
                    require(info["file_sha256"] == data.get("split_sha256", data["parent_sha256"]))
                if expected_channels and not i:
                    window = data["window"]
                    require(info["frames"] == window["end_sample"] - window["start_sample"]
                            and info["channels"] == expected_channels and info["sample_rate"] == window["rate"])
                if model in _LABELS:
                    require(report["model"] == model)
                    if model in _DIALOGUE:
                        require(report["channels"] == expected_channels)
                    if model == mdx_worker.MODEL:
                        require(report["weights"] == mdx_worker.WEIGHT_SHA and report["config"] == mdx_worker.CONFIG_SHA
                                and report["runtime"] == mdx_worker.RUNTIME and report["device"] == "cpu"
                                and report["model_rate"] == mdx_worker.RATE)
                    else:
                        require(report["weights"] == tiger_worker.PINS[model][2] and report["runtime"] == tiger_worker.RUNTIME)
                    require(info["frames"] == report["samples"] and info["sample_rate"] == report["rate"])
                    require(info["channels"] == (expected_channels if not i else report["channels"]))
                elif model:
                    require(report["fp"] == foley_worker.MODEL_FP and report["effect_id"] == data["effect"]
                            and report["seed"] == data["seed"] and report["sha256"] == info["file_sha256"])
                track = {"label": label, "url": f"/api/sound-studio/{key}/{name}", "channels": info["channels"]}
                if swap or (model == "tiger-speech" and i in (1, 2)) or (model in _DIALOGUE and i == 1):
                    track["reference_sha256"] = info["file_sha256"]
                if source and info["channels"] == 2 and (i == 0 or (model in _DIALOGUE and i == 1)):
                    loss = mono_loss_windows(decoded, info["sample_rate"])
                    if loss:
                        track["mono_loss"] = proofs[name]["mono_loss"] = loss
                del decoded
                tracks.append(track)
            comparison = None
            if swap or model in _LABELS or tracks[0].get("mono_loss"):
                window = data["window"]
                root = data["root"] if swap else data.get("parent", key)
                comparison = {"root": root, "rate": window["rate"], "first": window["start_sample"],
                              "frames": window["end_sample"]-window["start_sample"], "route": data["action"]}
                if "parent" in data:
                    parent = self.jobs[root]["comparison"]
                    require(all(comparison[k] == parent[k] for k in ("root", "first", "frames", "rate")))
            phase = "publish"
            run.step("publish")
            folder = self._publish(stage, key, data, proofs, report)
            self.hashes[key] = {n: v["file_sha256"] for n, v in proofs.items()}
            if model in _DIALOGUE:
                self.dialogues[key] = {k: data[k] for k in ("window", "stream_index", "channel", "channel_index",
                                         "channel_layout", "source_channels") if k in data}
                self.dialogues[key]["dialogue_channels"] = proofs["1.wav"]["channels"]
            if data["action"] == "effect":
                self.effects[key] = {"id": key, "at_ms": data["at_ms"], "sha256": self.hashes[key]["0.wav"],
                                     "length48": math.ceil(Fraction(info["frames"]*48000, info["sample_rate"]))}
                if not model and data["resolved"] in foley.CONTACT_EFFECTS:
                    self.effects[key]["contact_frames"] = foley.CONTACT_FRAME
            self.jobs[key] = {"id": key, "state": "ready", "clock": data.get("clock"),
                              "cue": dict(self.effects[key]) if key in self.effects else None,
                              "placements": [{k: c[k] for k in ("id", "at_ms", "percent", "original_ms", "contact") if k in c}
                                             for c in data.get("cues", []) if "percent" in c],
                              "tracks": tracks, "message": "", "folder": str(folder),
                              **({"split_channel": data["split_channel"]} if "split_channel" in data else {}),
                              **({"fade_frames": data["fade_frames"]} if data.get("fade_frames") else {}),
                              "can_swap": swap or (model == "tiger-speech" and report["channels"] == 1),
                              "full_mix_split": bool(source and model in _DIALOGUE and "channel" not in data
                                                     and not any(t.get("mono_loss") for t in tracks)),
                              "can_split_dialogue": key in self.dialogues, "comparison": comparison}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if isinstance(exc, full_results.InvalidResult):
                phase = "invalid_result"
            if isinstance(exc, JobLockedError):
                phase = "full_busy"
            if isinstance(exc, TimelineError):
                phase = "timeline"
            if phase == "full_track" and isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                phase = "space"
            if isinstance(exc, AdmissionError):
                phase = "admission"
            run.failure("timeout" if isinstance(exc,subprocess.TimeoutExpired) else phase)
            self.jobs[key] = {"id": key, "state": "failed", "tracks": [], "folder": "",
                              "exit_code": getattr(exc, "returncode", None),
                              "check_folder": str(exc) if isinstance(exc, full_results.InvalidResult) else "",
                              "checkpoint_frames": self.jobs[key].get("checkpoint_frames", 0) if phase == "full_track" else 0,
                              "rate": self.jobs[key].get("rate"),
                              "failure": phase, "os_error": getattr(exc, "winerror", None) or getattr(exc, "errno", None),
                              "message": _said_display_copy['ui.sound_studio.message_6'] if phase == "invalid_result" else
                              _said_display_copy['ui.sound_studio.message_9'] if phase == "full_busy" else
                              _said_display_copy['ui.sound_studio.message_10'] if phase == "timeline" else
                              _said_display_copy['ui.sound_studio.message_11'] if phase == "space" else
                              _said_display_copy['ui.sound_studio.message_12']
                              if phase == "mono_cancel" else _said_display_copy['ui.sound_studio.message_13']
                              if phase == "admission" else _said_display_copy['ui.sound_studio.message_14']
                              if phase == "publish" else _said_display_copy['ui.sound_studio.message_15'] if phase == "dialogue"
                              else _said_display_copy['ui.sound_studio.message_16']}
        finally:
            self.busy.release()

    def audio(self, key, name):
        require(self.jobs[key]["state"] == "ready")
        expected = self.hashes[key][name]
        path = self.base/key/name
        require(plain_path(path).st_size <= 25_000_000)
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected)
        return raw
