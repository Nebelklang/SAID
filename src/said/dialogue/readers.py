"""Read-only format adapters with exact locator resolution."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from types import MappingProxyType
from functools import lru_cache
import json
import os
import subprocess
import wave
from threading import Thread, Timer

from said.text.locres import LocresFile

from . import ink
from .catalogue import PRIVATE, asset_path, check_shape, indexed, read_json, require, schema, sha256
from .subtitles import MAX_SUBTITLE_BYTES, PARSERS, parse_cues, read_cues, read_srt_payloads


@dataclass(frozen=True)
class SourceText:
    value: str
    duration_ms: int | None = None
    window: tuple[int, int] | None = None

    def __post_init__(self):
        if self.window is not None:
            start, end = self.window
            require(type(start) is int and type(end) is int and 0 <= start < end, "Invalid source text window")
            require(self.duration_ms is None or self.duration_ms == end - start, "Source text duration differs")
            object.__setattr__(self, "duration_ms", end - start)


@dataclass(frozen=True)
class TextRecord:
    key: str
    source: SourceText
    namespace: str = ""


Reader = Callable[..., Iterable[TextRecord]]
PLUGIN_GROUP = "said.dialogue.readers"


@dataclass(frozen=True)
class LocatorReader:
    """Open a lazy source table supporting get((namespace, key))."""

    open_table: Callable

    def __call__(self, path, table, *, locale):
        require(table.get("key_mode") == "opaque_id", "Locator readers require opaque IDs")
        return self.open_table(path, MappingProxyType(table), locale=locale)


def raw_key_sha256(key: str) -> str:
    return sha256(key.encode("utf-8"))


def plugin(reader: Reader):
    """Adapt a trusted plugin; source keys become locators only inside SAID."""
    def read(path, table, *, locale):
        result = {}
        hashed = table.get("key_mode") == "hashed_key"
        for record in reader(path, MappingProxyType(table), locale=locale):
            require(isinstance(record, TextRecord) and isinstance(record.source, SourceText),
                    "Invalid dialogue reader row")
            require(isinstance(record.key, str) and record.key and isinstance(record.namespace, str),
                    "Invalid dialogue reader key")
            key = ("", raw_key_sha256(record.key)) if hashed else (record.namespace, record.key)
            require(key not in result, "Ambiguous dialogue reader key")
            result[key] = record.source
        return result

    require(callable(reader), "Dialogue reader must be callable")
    return read


def enable_plugins(names):
    registry = {}
    if names:
        installed = entry_points(group=PLUGIN_GROUP)
        for name in set(names):
            candidates = [entry for entry in installed if entry.name == name]
            require(name not in READERS and len(candidates) == 1, "Dialogue reader plugin is missing or ambiguous")
            try:
                reader = candidates[0].load()
            except (AttributeError, ImportError) as error:
                raise ValueError("Dialogue reader plugin could not be loaded") from error
            if isinstance(reader, LocatorReader):
                format_id, adapter = f"x-{name}", reader
            else:
                format_id, adapter = name, plugin(reader)
            require(format_id not in registry, "Dialogue reader format is already registered")
            registry[format_id] = adapter
    return registry


def locres_key(namespace, key):
    # NUL cannot occur in the public locator; length framing avoids pair ambiguity.
    return sha256(f"{len(namespace)}:{namespace}{key}".encode("utf-8"))


def _locres(path, table, *, locale):
    mode = table.get("key_mode")
    entries = {}
    for namespace, entry in LocresFile.load(path).entries():
        if mode == "hashed_key":
            locator = ("", raw_key_sha256(entry.key))
        elif mode == "sha256":
            locator = ("", locres_key(namespace, entry.key))
        else:
            locator = (namespace, entry.key)
        require(locator not in entries, "Ambiguous LOCRES key")
        entries[locator] = SourceText(entry.value)
    return entries


def _ink(path, table, *, locale):
    hashed = table.get("key_mode") == "hashed_key"
    entries = {}
    for record in ink.parse(path.read_text(encoding="utf-8-sig"))["records"]:
        if record["kind"] == "command":
            continue
        namespace = record["knot"] + (f".{record['stitch']}" if record["stitch"] else "")
        locator = ("", raw_key_sha256(record["id"])) if hashed else (namespace, record["id"])
        require(locator not in entries, "Ambiguous Ink key")
        entries[locator] = SourceText(record["text"])
    return entries


def _subtitle(path, table, *, locale):
    kind = table["format"]
    if "stream" not in table:
        rows = read_cues(path, kind)
    else:
        rows = embedded_cues(path, table["stream"], kind)
    return _subtitle_projection(rows)


BINK_VIDEO = (".bik", ".bk2", ".bik2")
PROJECT_VIDEO = (".mkv", ".mp4", ".mov", ".webm", *BINK_VIDEO)


def media_decoder(path, name="ffmpeg"):
    root = os.getenv("SAID_BINK_TOOLS")
    if root and path.suffix.lower() in BINK_VIDEO:
        base = Path(root)
        if not base.is_absolute() or base.as_posix().startswith("//"):
            raise ValueError("Invalid local Bink tools")
        return str((base / (name + (".exe" if os.name == "nt" else ""))).resolve(strict=True))
    return name


def _container_input(path):
    container = {**dict.fromkeys(BINK_VIDEO, "bink"), ".mkv": "matroska", ".webm": "matroska", ".mp4": "mov", ".mov": "mov",
                 ".m4a": "mov", ".m4b": "mov", ".mp3": "mp3", ".wav": "wav",
                 ".flac": "flac", ".ogg": "ogg", ".opus": "ogg"}.get(path.suffix.lower())
    require(container is not None, "Unsupported embedded subtitle container")
    return ["-protocol_whitelist", "file,pipe", "-f", container, "-i", str(path)]


def decoder_workdir(args):
    """Keep side files from optional native media tools out of the launch directory."""
    if os.environ.get("SAID_BINK_TOOLS") and Path(args[0]).is_absolute() and Path(args[0]).stem.lower() in ("ffmpeg", "ffprobe"):
        from tempfile import TemporaryDirectory
        return TemporaryDirectory(prefix="said-decoder-")
    return nullcontext(None)


def _bounded_output(args, limit, timeout, *, prefix=False, chunks=None):
    with decoder_workdir(args) as cwd, subprocess.Popen(args, cwd=cwd,
                          stdin=subprocess.PIPE if chunks is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE,
                          env={**os.environ, "SENTRY_DSN": ""}, stderr=subprocess.DEVNULL) as process:
        timer = Timer(timeout, process.kill)
        timer.start()
        errors = []
        def feed():
            try:
                with process.stdin:
                    for part in chunks:
                        process.stdin.write(part)
            except BrokenPipeError:
                pass  # The requested playback interval may end before the member does.
            except Exception as exc:
                errors.append(exc)
                process.kill()
        writer = Thread(target=feed, daemon=True) if chunks is not None else None
        if writer:
            writer.start()
        try:
            raw = process.stdout.read(limit + 1)
            if len(raw) > limit:
                process.kill()
                if prefix:
                    return raw[:limit]
                raise ValueError("Media result exceeds the size limit")
            code = process.wait()
            if writer:
                writer.join()
            if code or errors:
                raise ValueError("Could not read the selected media stream")
            return raw
        finally:
            timer.cancel()
            if writer and writer.is_alive():
                process.kill()
                writer.join()


def media_tracks(path, *, with_chapters=False):
    """Inventory only. Container language tags never establish an original language."""
    fields = "stream=index,codec_type,codec_name,channels,sample_rate,time_base:stream_disposition=attached_pic:stream_tags=language,title"
    if with_chapters:
        fields += ":chapter=time_base,start,end:chapter_tags=title:format=duration"
    raw = _bounded_output([media_decoder(path, "ffprobe"), "-v", "error", "-of", "json", "-show_entries", fields,
                           *_container_input(path)], (2048 if with_chapters else 256) * 1024, 20)
    probe = json.loads(raw)
    streams = probe["streams"]
    require(isinstance(streams, list) and 0 < len(streams) <= 256, "Invalid track count")
    formats = {"subrip": "srt", "ass": "ass", "webvtt": "webvtt", "mov_text": "srt"}
    tracks = []
    for stream in streams:
        index, kind = stream["index"], stream["codec_type"]
        require(type(index) is int and index >= 0 and not any(t["index"] == index for t in tracks),
                "Invalid track index")
        if kind == "video" and stream.get("disposition", {}).get("attached_pic"):
            continue
        language = stream.get("tags", {}).get("language", "")
        codec = stream.get("codec_name", "")
        title = stream.get("tags", {}).get("title", "")
        tracks.append({"index": index, "type": kind, "codec": codec,
                       **({"time_base": stream.get("time_base"), "sample_rate": stream.get("sample_rate"),
                           "title": title if title.isprintable() and len(title) <= 120 else ""} if kind == "audio" else {}),
                       "channels": stream.get("channels"),
                       "language": language if language and language.isprintable() and len(language) <= 40 else "",
                       "format": formats.get(codec) if kind == "subtitle" else None})
    if not with_chapters:
        return tracks
    try:
        duration_ms = round(float(probe.get("format", {}).get("duration", 0))*1000)
    except (ValueError,TypeError,OverflowError):
        duration_ms = 0
    if duration_ms > 0:
        for track in tracks:
            if track["type"]=="video":
                track["duration_ms"] = duration_ms
    from fractions import Fraction

    chapters = []
    markers = probe.get("chapters", [])
    require(isinstance(markers, list) and len(markers) <= 4096, "Invalid chapter count")
    for marker in markers:
        try:
            unit = Fraction(marker["time_base"])
            start, end = marker["start"], marker["end"]
            if type(start) is not int or type(end) is not int or end <= start or unit <= 0:
                continue
            title = marker.get("tags", {}).get("title", "")
            chapters.append({"start_ms": round(start * unit * 1000), "end_ms": round(end * unit * 1000),
                             "title": title[:160] if isinstance(title, str) and title.isprintable() else ""})
        except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    return tracks, chapters


def audio_decoder(path, default):
    if path.suffix.lower() in BINK_VIDEO and os.environ.get("SAID_BINK_TOOLS"):
        return Path(media_decoder(path))
    return default


def _frame_clock(path, track):
    """Verify every decoded frame without holding a feature's timestamps in RAM."""
    from fractions import Fraction

    index = track["index"]
    native = int(track["sample_rate"])
    require(8000 <= native <= 192000, "Invalid audio rate")
    args = [media_decoder(path, "ffprobe"), "-v", "error", "-select_streams", str(index),
            "-show_frames", "-show_entries", "frame=pts,stream_index,nb_samples,pkt_pos",
            "-of", "compact=p=0", *_container_input(path)]

    def frames(stream):
        previous_pos = next_pts = None
        for line in stream:
            if not line.startswith(b"stream_index="):
                continue
            fields = dict(item.split(b"=", 1) for item in line.rstrip().split(b"|") if b"=" in item)
            pos = fields.get(b"pkt_pos", b"")
            if (path.suffix.lower() in BINK_VIDEO and fields.get(b"pts") == b"N/A"
                    and pos.isdigit() and pos == previous_pos
                    and Fraction(track["time_base"]) * native == 1):
                # Multiple decoded blocks in a single Bink packet share one PTS.
                fields[b"pts"] = next_pts
            frame = {k:int(fields[k.encode()]) for k in ("stream_index","pts","nb_samples")}
            previous_pos, next_pts = pos, frame["pts"] + frame["nb_samples"]
            yield frame

    with decoder_workdir(args) as cwd, subprocess.Popen(
            args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={**os.environ, "SENTRY_DSN": ""}) as process:
        timer = Timer(600, process.kill)
        timer.start()
        try:
            first, count = decoded_clock(frames(process.stdout), index, native, track["time_base"])
            require(process.wait() == 0, "Audio clock scan failed")
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
    return first, count


def audio_origin(path, track, rate, samples=None):
    from fractions import Fraction

    first, count = _frame_clock(path, track)
    native = int(track["sample_rate"])
    if samples is not None:
        require(abs(Fraction(count * rate, native) - samples) <= 1, "Audio length changed")
    return round(first * Fraction(track["time_base"]) * rate)


def decoded_clock(frames, index, rate, time_base):
    """Check decoded frames against the cumulative sample clock, allowing one source tick."""
    from fractions import Fraction

    tick = Fraction(time_base) * rate
    require(tick > 0, "Invalid audio clock")
    first = None
    count = 0
    for frame in frames:
        samples, timestamp = frame["nb_samples"], frame["pts"]
        require(frame["stream_index"] == index and type(samples) is int and samples > 0
                and type(timestamp) is int, "Invalid audio frame")
        if first is None:
            first = timestamp
        delta = (timestamp - first) * tick.numerator - count * tick.denominator
        require(abs(delta) <= tick.numerator, "Discontinuous audio clock")
        count += samples
        require(count <= 86400 * rate, "Audio exceeds the supported duration")
    require(first is not None, "Missing decoded audio")
    return first, count


def dialogue_pcm(path, track, output, decoder):
    """Decode only the chosen stream. Measure decoded PTS, never packet priming or subtitle time."""
    index, channels = track["index"], track["channels"]
    rate = int(track["sample_rate"])
    require(track["type"] == "audio" and 1 <= channels <= 8 and 8000 <= rate <= 192000,
            "Unsupported audio format")
    if path.suffix.lower() in BINK_VIDEO:
        first, count = _frame_clock(path, track)
        decoder = audio_decoder(path, decoder)
    else:
        raw = _bounded_output([media_decoder(path, "ffprobe"), "-v", "error", "-of", "json", "-select_streams", str(index),
                               "-show_frames", "-show_entries", "frame=pts,nb_samples,stream_index",
                               *_container_input(path)], 8 * 1024 * 1024, 60)
        frames = json.loads(raw)["frames"]
        first, count = decoded_clock(frames, index, rate, track["time_base"])
    size = 2 * channels * count
    require(count <= 300 * rate and size <= 160 * 1024 * 1024, "Audio exceeds the local clip limit")
    pcm = _bounded_output([str(decoder), "-nostdin", "-v", "error", *_container_input(path),
                           "-map", f"0:{index}", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"], size, 90)
    require(len(pcm) == size, "PCM frame count changed")
    # Path callers retain exclusive creation. The WebUI owns its rollback-aware stream.
    destination = output.open("xb") if isinstance(output, Path) else nullcontext(output)
    with destination as handle, wave.open(handle, "wb") as writer:
        writer.setparams((channels, 2, rate, count, "NONE", "not compressed"))
        writer.writeframes(pcm)
    return {"index": index, "time_base": track["time_base"], "first_pts": first,
            "sample_rate": rate, "samples": count, "format": "pcm_s16le"}


def embedded_cues(path, index, kind, *, mov_text=False, keep_timestamps=False):
    # Profiles require stream copy. Only a probed MP4 timed-text track opts in to conversion.
    require(type(index) is int and index >= 0 and kind in PARSERS, "Invalid subtitle selection")
    # Do not shift project cues by an earlier audio priming packet. Profile maps
    # retain their existing timing convention for compatibility.
    timing = ["-copyts"] if keep_timestamps else []
    args = ["ffmpeg", "-nostdin", "-v", "error", *timing, *_container_input(path),
            "-map", f"0:{index}", "-c:s", "srt" if mov_text else "copy", "-f", kind, "pipe:1"]
    return parse_cues(_bounded_output(args, MAX_SUBTITLE_BYTES, 120), kind)


def _subtitle_projection(rows):
    return {("", str(index)): SourceText(row["text"], row["end_ms"] - row["start_ms"],
                                        (row["start_ms"], row["end_ms"]))
            for index, row in enumerate(rows, 1)}


class _LosslessSrt:
    def __init__(self, rows, payloads):
        self._projection = _subtitle_projection(rows)
        self._payloads = dict(zip(self._projection, payloads, strict=True))

    def get(self, locator):
        return self._projection.get(locator)

    def raw(self, locator):
        return self._payloads.get(locator)


def lossless_srt(path, table, *, locale):
    """Open one sidecar snapshot for both normalized verification and raw lookup."""
    require("stream" not in table, "Lossless SRT requires a sidecar")
    return _LosslessSrt(*read_srt_payloads(path))


READERS = {"locres": _locres, "ink-json": _ink, **{kind: _subtitle for kind in PARSERS}}


class Sources:
    def __init__(self, dialogue, root=None, private_pack=None, *, registry=None):
        self.dialogue = dialogue
        self.root = root
        self.registry = {**READERS, **(registry or {})}
        self.private = None
        # A bounded per-invocation cache avoids reparsing a table for each line.
        self._loaded = lru_cache(maxsize=32)(self._load_table)
        self._locations = lru_cache(maxsize=128)(self._find_table)
        if private_pack is not None:
            data = read_json(private_pack.read_bytes())
            check_shape(data, "private-text", schema()["$defs"])
            require(data["schema"] == PRIVATE and data["work"] == dialogue.manifest["work"],
                    "Private text pack belongs to a different work")
            self.private = {}
            for row in data["entries"]:
                table = dialogue.tables.get(row["table"])
                require(table and table["format"] == "private", "Private text pack has an undeclared table")
                key = (row["locale"], row["table"], row.get("namespace", ""), row["key"])
                require(key not in self.private, "Duplicate private text locator")
                self.private[key] = SourceText(row["text"])

    def _load_table(self, path, table_id, locale):
        table = self.dialogue.tables[table_id]
        try:
            return self.registry[table["format"]](path, table, locale=locale)
        except (ValueError, OSError, TypeError, KeyError):
            # Keep failures local and avoid reparsing the same unreadable table for every key.
            return None

    def _find_table(self, locale, table_id):
        if self.root is None:
            return None
        table = self.dialogue.tables[table_id]
        path = asset_path(self.root, table["pattern"], locale)
        return path if path.is_file() else None

    def exists(self, locale, table):
        if table["format"] == "private":
            return self.private is not None
        return self._locations(locale, table["id"]) is not None

    def locate(self, locale, ref):
        """Return the installed path, reader, locator and projected text for a reference."""
        table = self.dialogue.tables[ref["table"]]
        path = self._locations(locale, table["id"]) if table["format"] != "private" else None
        if path is None:
            return None
        rows = self._loaded(path, ref["table"], locale)
        require(rows is not None, "Dialogue table is unreadable or has no enabled reader")
        key = (ref.get("namespace", ""), ref.get("kh", ref.get("key")))
        value = rows.get(key)
        require(value is None or isinstance(value, SourceText), "Invalid dialogue reader row")
        return None if value is None else (path, rows, key, value)

    def __call__(self, locale, ref):
        table = self.dialogue.tables[ref["table"]]
        if table["format"] == "private":
            key = (locale, ref["table"], ref.get("namespace", ""), ref.get("kh", ref.get("key")))
            return (self.private or {}).get(key)
        located = self.locate(locale, ref)
        return located[3] if located is not None else None
