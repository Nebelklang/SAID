"""Adapt an authenticated SAID PCM window to the local CPU Parakeet worker."""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from said.core import diagnostics
from said.core.project import canonical_locale
from said.core.provenance import hash_json
from said.review.audio import pcm_wav

from ..core.model_setup import PARAKEET_FILE as CHECKPOINT
from ..core.model_setup import PARAKEET_SHA
from . import service
from .spoken_reference import Window, pcm_window

PYTHON = Path(os.environ.get("SAID_PARAKEET_PYTHON") or sys.executable)
RATE = 16000


def _check_source(window: Window) -> None:
    from .asr_backend import regular_file_generation, verified_source_hash

    generation = regular_file_generation(window.path, reference=window.path.name,
                                         purpose="original dialogue audio")
    if generation != window.generation:
        raise service.AudioMismatch()
    if generation is None:
        hashes = {}
        digest = verified_source_hash(window.path, hashes).lower()
        check = pcm_window(window.path, digest, hashes, speech_samples={
            "sample_rate": window.sample_rate, "start_sample": window.start_sample,
            "end_sample": window.end_sample,
        })
        if check.key != window.key:
            raise service.AudioMismatch()


def _segments(hypothesis, duration):
    # The worker emits whole-cue text and optional word timing, never confidence.
    text = hypothesis.text.strip()
    if not text:
        return []
    words = []
    for word in hypothesis.words:
        start, end = word.start_seconds, word.end_seconds
        if not (math.isfinite(start) and math.isfinite(end)):
            raise ValueError("Non-finite Parakeet word timestamp")
        start, end = max(0.0, start), min(duration, end)
        if start < end and word.text.strip():
            words.append({"text": word.text.strip(), "start_seconds": start, "end_seconds": end})
    return [{"text": text, "start_seconds": min((w["start_seconds"] for w in words), default=0.0),
                 "end_seconds": max((w["end_seconds"] for w in words), default=duration), "words": words}]


class Parakeet:
    """The caller binds its per-call FFmpeg fingerprint and locale in the cache key."""

    def __init__(self, model: Path, *, threads=None):
        path = Path(model)
        if path.is_dir():
            path = path / CHECKPOINT
        if path.suffix.lower() != ".nemo":
            raise ValueError("Expected a local Parakeet v3 .nemo checkpoint")
        if threads is None:
            from ..runtime_tune.model_benchmark import active_threads
            threads = active_threads("parakeet", path) or 2
        from .asr_backend import BACKEND
        if BACKEND != "studio":
            from .nemo_asr import LocalEngine
            self.engine = LocalEngine(path, threads)
            self.identity = self.engine.identity
            return
        from game_dubbing_pipeline.adapters.asr.local_parakeet import LocalParakeet

        self.engine = LocalParakeet(python=PYTHON, model=path, threads=threads, batch_size=1, expected_model_sha256=PARAKEET_SHA)
        self.identity = hash_json(["said-parakeet-v3-sample-window-f32-v1", self.engine.engine_id,
                                   self.engine.strategy_id, self.engine.model_sha256, self.engine.context])

    def resident(self):
        """Use with adapter.resident() around a series of adapter.transcribe calls."""
        return self.engine.resident()

    def transcribe(self, window: Window, locale: str, ffmpeg: Path) -> list[dict]:
        with diagnostics.job("parakeet") as run:
            return self._transcribe(window, locale, ffmpeg, run)

    def _transcribe(self, window, locale, ffmpeg, run):
        from .nemo_asr import LANGUAGES as PARAKEET_V3_LANGUAGES, LocalEngine

        if canonical_locale(locale).split("-")[0] not in PARAKEET_V3_LANGUAGES:
            raise ValueError("Unsupported Parakeet v3 language")
        if window.sample_rate <= 0 or not 0 <= window.start_sample < window.end_sample:
            raise ValueError("Invalid Parakeet window")
        _check_source(window)
        if isinstance(self.engine, LocalEngine):
            import wave
            from .readers import _bounded_output
            if window.sample_rate == RATE and window.channels == 1 and window.sample_width == 2:
                with wave.open(str(window.path),"rb") as stream:
                    stream.setpos(window.start_sample)
                    pcm = stream.readframes(window.length)
                if len(pcm) != window.length*2:
                    raise service.AudioMismatch()
            else:
                pcm = _bounded_output([str(ffmpeg), "-nostdin", "-v", "error", "-i", str(window.path),
                    "-map", "0:a:0", "-af", f"atrim=start_sample={window.start_sample}:end_sample={window.end_sample}",
                    "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"], 300*32000, 120)
            run.step("infer")
            result = self.engine.decode(pcm)
            run.step("validate")
            _check_source(window)
            return _segments(result, window.length / window.sample_rate)
        from game_dubbing_pipeline.episode.common import decode_mono
        audio = decode_mono({"paths": {"ffmpeg": ffmpeg}}, window.path, RATE,
                            sample_window=(window.start_sample, window.end_sample))
        if not audio.size:
            raise ValueError("Empty decoded Parakeet window")
        root = service.default_cache_path().parent
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=root, prefix="parakeet-") as directory:
            clip = Path(directory) / "window.wav"
            clip.write_bytes(pcm_wav({"sample_rate": RATE, "channels": 1}, audio.astype("<f4", copy=False).tobytes()))
            run.step("infer")
            result = self.engine.transcribe([clip])[clip]
        run.step("validate")
        _check_source(window)
        return _segments(result, window.length / window.sample_rate)
