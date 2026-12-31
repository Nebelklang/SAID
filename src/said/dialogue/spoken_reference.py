"""Cache private, source-clock speech observations independently of subtitles."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from hashlib import sha256
from importlib.metadata import version
import math
from pathlib import Path
from shutil import which
import wave

from said.core import diagnostics
from said.core.provenance import hash_json

from . import service, takes
from .catalogue import asset_path, require


METHOD = "faster-whisper-cpu-int8-window-v1"


@dataclass(frozen=True)
class Window:
    path: Path
    generation: tuple
    sha256: str
    sample_rate: int
    sample_width: int
    channels: int
    start_sample: int
    end_sample: int
    exact_samples: bool = False

    @property
    def length(self):
        return self.end_sample - self.start_sample

    @property
    def key(self):
        return [self.sha256, self.sample_rate, self.sample_width, self.channels, self.length]


def wav_window(path, job, hashes):
    return pcm_window(path, job.reference["sha256"], hashes, job.reference.get("speech"),
                      job.reference.get("clip", {}).get("start_ms", 0),
                      speech_samples=job.reference.get("speech_samples"))


def pcm_window(path, expected, hashes, speech=None, clip_start=0, *, speech_samples=None):
    from .asr_backend import regular_file_generation, verified_source_hash

    identity = {"reference": path.name, "purpose": "original dialogue audio"}
    generation = regular_file_generation(path, **identity)
    if verified_source_hash(path, hashes).lower() != expected:
        raise service.AudioMismatch()
    digest = sha256()
    with wave.open(str(path), "rb") as reader:
        channels, width, rate, frames = reader.getparams()[:4]
        start, end = 0, frames
        if speech_samples is not None:
            require(speech is None and not clip_start and speech_samples["sample_rate"] == rate,
                    "Native speech range must match the source sample rate and file clock")
            start, end = speech_samples["start_sample"], speech_samples["end_sample"]
        elif speech is not None:
            start = (clip_start + speech["start_ms"]) * rate // 1000
            end = ((clip_start + speech["end_ms"]) * rate + 999) // 1000
        require(0 <= start < end <= frames, "Original speech window is outside the PCM file")
        reader.setpos(start)
        for offset in range(start, end, 65536):
            count = min(65536, end - offset)
            pcm = reader.readframes(count)
            require(len(pcm) == count * width * channels, "Original PCM data is truncated")
            digest.update(pcm)
    if regular_file_generation(path, **identity) != generation:
        raise service.AudioMismatch()
    return Window(path, generation, digest.hexdigest(), rate, width, channels, start, end,
                  exact_samples=speech_samples is not None)


def cue_key(dialogue_binding, job):
    return hash_json([dialogue_binding, job.identity, job.reference["id"]])


def _word_windows(spans, window):
    output = []
    for span in spans:
        for word in span.words:
            if not all(math.isfinite(value) for value in (word.start_seconds, word.end_seconds)):
                continue
            start = max(0, round(word.start_seconds * window.sample_rate))
            end = min(window.length, round(word.end_seconds * window.sample_rate))
            if start < end and word.text.strip():
                output.append({"start_sample": start, "end_sample": end, "text": word.text.strip()})
    return output


class Recognizer:
    def __init__(self, model, *, segments=False):
        from .asr_backend import (
            faster_whisper_artifact_hashes,
            resolve_faster_whisper_model,
        )

        from .asr_backend import verified_source_hash

        ffmpeg = which("ffmpeg")
        require(ffmpeg is not None, "A local FFmpeg installation is required")
        self.ffmpeg = Path(ffmpeg).resolve(strict=True)
        self.model = resolve_faster_whisper_model(model)
        self.hashes = {}
        self.artifacts = faster_whisper_artifact_hashes(self.model, self.hashes)
        self.decoder_hash = verified_source_hash(self.ffmpeg, self.hashes)
        versions = {name: version(name) for name in ("faster-whisper", "ctranslate2", "numpy")}
        self.identity = hash_json([METHOD, self.artifacts, self.decoder_hash, versions])
        from .asr_backend import BACKEND
        if BACKEND != "studio":
            self.identity = hash_json([self.identity, BACKEND])
        self.segments = segments
        if segments:
            self.identity = hash_json([self.identity, "segments-v1"])
        self.engine = None
        self._recent = {}
        self._recent_lock = Lock()

    def __call__(self, job, window):
        with diagnostics.job("whisper") as run:
            return self._transcribe(job, window, run)

    def _transcribe(self, job, window, run):
        from .asr_backend import (
            LocalFasterWhisper,
            faster_whisper_artifact_hashes,
        )
        from .asr_backend import regular_file_generation, verified_source_hash

        if self.engine is None:
            from ..runtime_tune.model_benchmark import active_threads
            threads = active_threads("asr", self.model)
            self.engine = LocalFasterWhisper(self.model, device="cpu", compute_type="int8",
                                             file_hash_cache=self.hashes,
                                             **({"cpu_threads": threads} if threads else {}))
        if window.exact_samples:
            bounds = {"sample_window": (window.start_sample, window.end_sample)}
        else:
            bounds = {"start": window.start_sample / window.sample_rate, "end": window.end_sample / window.sample_rate}
        run.step("infer")
        if getattr(job, "detect_language", False):
            from .asr_backend import BACKEND
            if BACKEND != "studio":
                bounds["detect_language"] = True
        # For short standalone recordings, keep only model observations in
        # memory. Rebuild the text and word coordinates for every occurrence.
        key = None
        spans = None
        if (bounds.get("detect_language") and not self.segments
                and window.start_sample == 0 and window.length <= 15 * window.sample_rate
                and (window.sample_rate,window.sample_width,window.channels)==(16000,2,1)):
            key = (tuple(window.key),window.exact_samples,job.locale,self.identity)
            with self._recent_lock:
                spans = self._recent.get(key)
        cached = spans is not None
        # Only deterministic model decisions are reusable within this batch.
        # Never retain exceptions, setup failures or an unverified observation.
        reviews = getattr(job,"batch_reviews",None) if key is not None else None
        issue = reviews.get(key) if reviews is not None else None
        if not cached and issue is None:
            try:
                spans = self.engine.transcribe_window(window.path, job.locale.split("-")[0], ffmpeg_bin=self.ffmpeg, **bounds)
            except ValueError as exc:
                if reviews is None or str(exc) not in ("voice_language","voice_review","no_activity"):
                    raise
                issue = str(exc)
        run.step("validate")
        if regular_file_generation(window.path, reference=window.path.name,
                                   purpose="original dialogue audio") != window.generation:
            raise service.AudioMismatch()
        require(faster_whisper_artifact_hashes(self.model, self.hashes) == self.artifacts,
                "The ASR model changed during transcription")
        require(verified_source_hash(self.ffmpeg, self.hashes) == self.decoder_hash,
                "The audio decoder changed during transcription")
        if issue is not None and not cached:
            if key not in reviews and len(reviews) >= 128:
                reviews.pop(next(iter(reviews)))
            reviews[key] = issue
            raise ValueError(issue)
        result = {"text": " ".join(span.text.strip() for span in spans).strip(),
                  "words": _word_windows(spans, window)}
        if job.locale == "auto" and spans:
            result["language"] = getattr(spans[0], "detected_language", None)
        if self.segments:
            result["segments"] = []
            for span in spans:
                start = max(0, round(span.start_seconds * window.sample_rate))
                end = min(window.length, round(span.end_seconds * window.sample_rate))
                if start < end and span.text.strip():
                    result["segments"].append({"start_sample": start, "end_sample": end, "text": span.text.strip()})
        if key is not None and not cached and result["text"] and result["words"]:
            with self._recent_lock:
                if len(self._recent) >= 128:
                    self._recent.pop(next(iter(self._recent)))
                self._recent[key] = spans
        return result


def observe(cache, recognize, job, audio, cue, *, container=None):
    """Reuse recognition by PCM and model, bind the source coordinates per occurrence."""
    binding = recognize.binding(job) if callable(getattr(type(recognize), "binding", None)) else recognize.identity
    model_binding = hash_json([binding, "native-sample-decode-v1"]) if audio.exact_samples else binding
    identity = hash_json([audio.key, job.locale, model_binding])
    stored = cache.spoken_result(identity)
    cached = stored is not None
    if not cached:
        stored = recognize(job, audio)
        cache.store_spoken_result(identity, stored)
    source = {
        "sample_rate": audio.sample_rate,
        "source_start_sample": audio.start_sample,
        "source_end_sample": audio.end_sample,
        "sha256": job.reference["sha256"],
        "window_pcm_sha256": audio.sha256,
        "model_binding": model_binding,
        "methods": {"window": "declared_pcm_sample_range", "words": "asr_estimated"},
        "word_coordinates": "window_relative_samples",
        "audio_content": "unclassified",
    }
    if audio.exact_samples:
        source["methods"]["window"] = "native_pcm_samples"
    if container is not None:
        source["container"] = container
        source["audio_content"] = "user_declared_dialogue"
        source["methods"].update(window="decoded_track", segments="asr_estimated")
    cache.link_spoken_result(cue, identity, source)
    return stored, cached


def transcribe(dialogue, cache, recognize, audio_root, locales=()):
    result = service.Result()
    dialogue_binding = takes.binding(dialogue)
    verified_files = {}
    cache.create_spoken_reference_tables()
    for job in service._eligible_jobs(dialogue, service._locales(dialogue, locales), result, reference_audio=True):
        location = {"line": job.line, "locale": job.locale, "take": job.reference["id"]}
        try:
            path = asset_path(audio_root, job.pattern, job.locale, job.reference["key"])
            audio = wav_window(path, job, verified_files)
            stored, cached = observe(cache, recognize, job, audio, cue_key(dialogue_binding, job))
            result.counts["cached" if cached else "generated"] += 1
            if stored.get("review_required"):
                result.counts["review_required"] += 1
            if not stored["text"]:
                result.counts["no_model_words"] += 1
        except (ValueError, RuntimeError, OSError, ImportError, EOFError, wave.Error) as error:
            result.error(getattr(error, "kind", "spoken_reference_unavailable"), **location)
    return result.output(generated=result.counts["generated"], cached=result.counts["cached"],
                         no_model_words=result.counts["no_model_words"])


def show(dialogue, cache, line, locales=()):
    view = service.show(dialogue, cache, line, include_text=True, locales=locales)
    dialogue_binding = takes.binding(dialogue)
    references = []
    for job in service._eligible_jobs_for_line(dialogue, view["line"], service._locales(dialogue, locales),
                                                 reference_audio=True):
        linked = cache.spoken_reference(cue_key(dialogue_binding, job))
        if linked is not None:
            references.append({"locale": job.locale, "take": job.reference["id"],
                               "occurrences": list(job.occurrence_ids), **linked})
    view["spoken_references"] = references
    return view
