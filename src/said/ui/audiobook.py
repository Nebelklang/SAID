"""Bounded local transcription. Each response commits at most one section."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from shutil import which
from tempfile import NamedTemporaryFile
import wave

from ..core.jobs import project_lock, write_receipt
from ..core.provenance import hash_file, hash_json
from ..dialogue import readers
from .workspaces import local_path, plain

RATE = 16000
SECONDS = 240


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _decode(path, index, decoder, start, previous):
    # Seek with pre-roll, then verify the overlap before trusting the new clock.
    # Containers with imprecise seeks fall back to counting decoded samples.
    guard = min(RATE, start)
    length = SECONDS * RATE + 1
    # Identical silence at unrelated timestamps cannot prove a seek landed
    # correctly. Count from the beginning in that case, even after a restart.
    seekable = start and previous != _digest(bytes(2 * guard))
    for fast in ((True, False) if seekable else (False,)):
        seek = max(0, (start - guard) // RATE - 3) if fast else 0
        skip = start - guard - seek * RATE
        args = [str(decoder), "-nostdin", "-v", "error", "-xerror"]
        if seek:
            args.extend(["-ss", str(seek)])
        args.extend([*readers._container_input(path), "-map", f"0:{index}", "-vn",
                     "-af", f"aformat=sample_fmts=s16:sample_rates={RATE}:channel_layouts=mono,"
                            f"atrim=start_sample={skip}:end_sample={skip+guard+length}",
                     "-f", "s16le", "pipe:1"])
        try:
            raw = readers._bounded_output(args, 2 * (guard + length), 120 if fast else 600)
        except ValueError:
            if fast:
                continue
            raise
        if not len(raw) % 2 and len(raw) > guard * 2 and (
                not guard or _digest(raw[:guard * 2]) == previous):
            return raw[guard * 2:]
    raise ValueError("Unverified audio boundary")


def _section(raw):
    limit = SECONDS * RATE
    if len(raw) <= limit * 2:
        return raw, True
    # Prefer the last quiet 100 ms within four seconds of the boundary.
    step = RATE // 10
    samples = memoryview(raw).cast("h")
    def peak(end):
        return max(map(abs, samples[end-step:end]))
    best, lowest = limit, 32769
    for end in range(limit, max(step, limit - RATE * 4), -step):
        amplitude = peak(end)
        if amplitude < lowest:
            best, lowest = end, amplitude
        if amplitude <= 64:
            break
    return raw[:2 * (best if lowest == 0 else best - step // 2)], False


class OfflineWhisper:
    """Optional standalone runtime. Use only a configured local model."""
    def __init__(self, path):
        from importlib.metadata import version
        import faster_whisper
        from ..core.model_setup import FASTER_WHISPER_FILES
        self.ffmpeg = Path(which("ffmpeg") or "").resolve(strict=True)
        self.model = Path(path)
        self.engine = None
        files = set(FASTER_WHISPER_FILES) | {"preprocessor_config.json", "vocabulary.json", "vocabulary.txt"}
        self.identity = hash_json(["book-whisper-int8-v1", hash_file(self.ffmpeg),
            {name: hash_file(self.model / name) for name in sorted(files) if (self.model / name).is_file()},
            version("faster-whisper"), version("ctranslate2")])

    def segment(self, pcm, locale):
        import numpy as np
        from faster_whisper import WhisperModel
        if self.engine is None:
            self.engine = WhisperModel(str(self.model), device="cpu", compute_type="int8",
                                       local_files_only=True)
        audio = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
        spans, _ = self.engine.transcribe(audio, language=locale.split("-")[0].lower(), vad_filter=True)
        return [{"start_sample":max(0,round(s.start*RATE)),
                 "end_sample":min(len(audio),round(s.end*RATE)), "text":s.text.strip()}
                for s in spans if s.text.strip() and s.start < s.end]


def _recognize(engine, root, pcm, source, index, locale):
    if not pcm.strip(b"\x00"):
        return []
    if isinstance(engine, OfflineWhisper):
        return engine.segment(pcm, locale)
    from ..dialogue import spoken_reference as spoken, service
    with NamedTemporaryFile(dir=root, suffix=".wav", delete_on_close=False) as handle:
        with wave.open(handle, "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        handle.close()
        path = Path(handle.name)
        digest = hash_file(path)
        window = spoken.pcm_window(path, digest, engine.hashes)
        ref = {"sha256":digest, "id":str(index)}
        job = service.AsrJob(source, ref["id"], locale, ref, path.name, (), ())
        result = engine(job, window)
        if result.get("review_required"):
            return [dict(span, review_required=True) for span in result["segments"]]
        return result["segments"]


class Book:
    def __init__(self, parent, path, index, locale, engine, *, captions=False, separator=None, model_id=None):
        self.engine, self.path, self.index, self.locale = engine, path, index, locale
        self.source = hash_file(path)
        self.key = hash_json(["sections-v2", self.source, index, locale, engine.identity, SECONDS, RATE])
        self.decoder = engine.ffmpeg
        if path.suffix.lower() in readers.BINK_VIDEO:
            self.decoder = readers.audio_decoder(path, self.decoder)
            self.key = hash_json([self.key, hash_file(Path(self.decoder))])
        self.captions, self.separator = captions, separator
        if captions:
            from ..dialogue.speech_windows import VERSION
            from importlib.metadata import version
            self.key = hash_json([self.key, VERSION, version("faster-whisper"), model_id])
        self.root = local_path(parent, ".audiobooks/" + self.key)
        self.root.mkdir(parents=True, exist_ok=True)
        plain(self.root)
        self.done = False
        self.rows = []
        self.missed = []
        self.position = self.count = 0
        self.tail = None

    def _accept(self, part):
        if (part["book"] != self.key or part["start"] != self.position
                or not self.position < part["end"] <= self.position + SECONDS * RATE
                or type(part["final"]) is not bool):
            raise ValueError("Invalid audiobook section")
        rows = []
        for span in part["segments"]:
            a, b = span["start_sample"], span["end_sample"]
            if not (type(a) is int and type(b) is int and 0 <= a < b <= part["end"]-self.position
                    and isinstance(span["text"], str) and span["text"].strip()):
                raise ValueError("Invalid transcription")
            a += self.position
            b += self.position
            rows.append({"id":f"asr/{self.index}/{len(self.rows)+len(rows)+1}", "text":span["text"],
                         "start_sample":a, "end_sample":b,
                         **({"comparison":span["comparison"]} if self.captions else {}),
                         "start_ms":round(a*1000/RATE), "end_ms":round(b*1000/RATE)})
        for a,b in part.get("missed", []):
            if not (type(a) is int and type(b) is int and 0 <= a < b <= part["end"]-self.position):
                raise ValueError("Invalid speech window")
            self.missed.append((a+self.position,b+self.position))
        self.rows.extend(rows)
        self.position, self.tail = part["end"], part["tail"]
        self.count += 1
        self.done = part["final"]

    def advance(self, validate):
        with project_lock(self.root, "audiobook", write_status=False):
            while not self.done:
                receipt = local_path(self.root, f"{self.count:08}.json")
                if not receipt.exists():
                    break
                record = json.loads(receipt.read_bytes())
                if record["sha256"] != hash_json(record["section"]):
                    raise ValueError("Invalid audiobook checkpoint")
                self._accept(record["section"])
            if self.done:
                validate()
                return
            raw = _decode(self.path, self.index, self.decoder, self.position, self.tail)
            pcm, final = _section(raw)
            def decode(block):
                return _recognize(self.engine, self.root, block, self.source, self.index, self.locale)
            missed = []
            if self.captions:
                from ..dialogue.speech_windows import recognize
                from contextlib import nullcontext
                from ..dialogue.cascade import Cascade
                context = self.engine.resident(keep_warm=not final) if isinstance(self.engine, Cascade) else nullcontext()
                with context:
                    segments = recognize(pcm, decode, separate=self.separator, missed=missed)
            else:
                segments = decode(pcm)
            part = {"book":self.key, "start":self.position, "end":self.position+len(pcm)//2,
                    "tail":_digest(pcm[-RATE*2:]), "pcm":_digest(pcm), "final":final, "segments":segments, "missed":missed}
            validate()
            # Publish only a validated, complete section. On a write error the
            # caller discards the in-memory cursor and reloads the durable prefix.
            self._accept(part)
            write_receipt(receipt, {"section":part, "sha256":hash_json(part)}, create_only=True)
