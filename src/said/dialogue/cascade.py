"""Use local Parakeet first and keep both hypotheses when a cue needs review."""
import itertools
from pathlib import Path
from shutil import which

from ..core.provenance import hash_json
from . import spoken_reference
from .catalogue import fingerprint, require


def _normalized(text):
    return "".join(c for c in text.casefold() if c.isalnum())


def reason(result, expected):
    text = _normalized(result["text"])
    if not text:
        return "empty"
    if expected and fingerprint(result["text"])["sha256"] != expected:
        return "reference_mismatch"
    words = result["words"]
    if not words or _normalized(" ".join(w["text"] for w in words)) != text:
        return "missing_word_times"
    if any(a["end_sample"] > b["start_sample"] for a, b in itertools.pairwise(words)):
        return "overlap"
    tokens = [_normalized(w["text"]) for w in words]
    if any(a and a == b == c == d for a, b, c, d in zip(tokens, tokens[1:], tokens[2:], tokens[3:])):
        return "repetition"
    return None


def silent_word(window, words):
    """Treat a complete word in digital silence as uncertain. Never trim pauses."""
    import wave

    from .asr_backend import regular_file_generation

    from .service import AudioMismatch

    def check():
        if regular_file_generation(window.path, reference=window.path.name,
                                   purpose="original dialogue audio") != window.generation:
            raise AudioMismatch()

    check()
    silent = False
    with wave.open(str(window.path), "rb") as reader:
        width = reader.getsampwidth()
        step = width * reader.getnchannels()
        zero = 128 if width == 1 else 0
        for word in words:
            if not _normalized(word["text"]):
                continue
            reader.setpos(window.start_sample + word["start_sample"])
            remaining = word["end_sample"] - word["start_sample"]
            while remaining:
                size = min(remaining, 8192)
                block = reader.readframes(size)
                if len(block) != size * step:
                    raise AudioMismatch()
                if block.count(zero) != len(block):
                    break
                remaining -= size
            else:
                silent = True
                break
    check()
    return silent


def samples(rows, window):
    output = []
    for row in rows:
        a = max(0, round(row["start_seconds"] * window.sample_rate))
        b = min(window.length, round(row["end_seconds"] * window.sample_rate))
        if a < b and row["text"].strip():
            output.append({"start_sample": a, "end_sample": b, "text": row["text"].strip()})
    return output


class Cascade:
    def __init__(self, path, whisper, segments):
        from .asr_backend import verified_source_hash

        from .nemo_asr import LANGUAGES as PARAKEET_V3_LANGUAGES

        from .parakeet import Parakeet
        self.languages = PARAKEET_V3_LANGUAGES
        self.primary = Parakeet(path)
        self.secondary = whisper
        self.segments = segments
        self.hashes = {}
        decoder = which("ffmpeg")
        require(decoder is not None, "A local FFmpeg installation is required")
        self.ffmpeg = Path(decoder).resolve(strict=True)
        self.decoder_hash = verified_source_hash(self.ffmpeg, self.hashes)
        self.identity = hash_json(["parakeet-first-v2", self.primary.identity, self.decoder_hash,
                                   whisper.identity if whisper else None, segments])

    def resident(self, *, keep_warm=False):
        from .nemo_asr import LocalEngine
        if isinstance(self.primary.engine, LocalEngine):
            return self.primary.engine.resident(keep_warm=keep_warm)
        return self.primary.resident()

    def binding(self, job):
        return hash_json([self.identity, job.expected_text_sha256])

    def __call__(self, job, window):
        from .asr_backend import verified_source_hash
        expected = job.expected_text_sha256
        if job.locale.split("-")[0].lower() not in self.languages:
            require(self.secondary is not None, "Faster Whisper is required for this language")
            return {**self.secondary(job, window), "engine": "faster-whisper", "reason": "language"}
        from .nemo_asr import WorkerUnavailable
        try:
            rows = self.primary.transcribe(window, job.locale, self.ffmpeg)
        except WorkerUnavailable:
            if not self.secondary:
                raise
            return {**self.secondary(job, window), "engine":"faster-whisper",
                    "reason":"primary_unavailable", "review_required":True}
        require(verified_source_hash(self.ffmpeg, self.hashes) == self.decoder_hash,
                "The audio decoder changed during transcription")
        first = {"text": " ".join(row["text"] for row in rows).strip(),
                 "words": samples((w for row in rows for w in row["words"]), window)}
        if self.segments:
            first["segments"] = samples(rows, window)
        issue = reason(first, expected)
        if not issue and silent_word(window, first["words"]):
            issue = "silent_word"
        if not issue:
            return {**first, "engine": "parakeet-v3"}
        if not self.secondary:
            return {**first, "engine": "parakeet-v3", "reason": issue, "review_required": True}
        second = self.secondary(job, window)
        match = bool(expected and fingerprint(second["text"])["sha256"] == expected)
        agrees = _normalized(first["text"]) == _normalized(second["text"])
        second_issue = reason(second, expected)
        if not second_issue and silent_word(window, second["words"]):
            second_issue = "silent_word"
        use_second = bool(second["text"].strip() and
                          (issue == "empty" or (not second_issue and (match or agrees))))
        return {**(second if use_second else first),
                "engine": "faster-whisper" if use_second else "parakeet-v3",
                "reason": issue, "review_required": not agrees or bool(second_issue) or issue == "silent_word",
                "alternatives": {"parakeet-v3": first, "faster-whisper": second}}


def recognize_recording(session, raw, locale):
    """Use the shared recognizer for a bounded, already decoded game recording."""
    import hashlib
    import tempfile
    import wave
    from types import SimpleNamespace
    from ..core.model_setup import configured_parakeet, configured_faster_whisper_directory
    from ..game.disc import stamp
    primary, fallback = configured_parakeet(), configured_faster_whisper_directory()
    if locale == "auto":
        primary = None
    if not primary and not fallback:
        raise ValueError("speech_setup")
    try:
        paths = []
        if primary:
            from .parakeet import CHECKPOINT
            model = Path(primary)
            paths.append(model / CHECKPOINT if model.is_dir() else model)
        if fallback:
            paths.append(Path(fallback)/"model.bin")
        # When both modes use Whisper alone, a pronunciation check must
        # not evict the same model loaded for automatic source detection.
        identity = (bool(primary), tuple((path, stamp(path.stat())) for path in paths))
        with tempfile.TemporaryDirectory(prefix="said-asr-") as folder:
            path = Path(folder)/"cue.wav"
            path.write_bytes(raw)
            window = spoken_reference.pcm_window(path, hashlib.sha256(raw).hexdigest(), {})
            if not .08 <= window.length/window.sample_rate <= 120:
                raise ValueError("voice_length")
            if locale == "auto":
                from .asr_backend import BACKEND
                from .speech_windows import RATE, islands
                # Match the standalone recognizer's VAD before loading its large
                # model. Other formats still need the recognizer's resampling.
                if BACKEND == "standalone-1":
                    with wave.open(str(path),"rb") as stream:
                        if stream.getparams()[:3] == (1,2,RATE):
                            pcm = stream.readframes(stream.getnframes())
                            if not islands(pcm,recognizer_defaults=True):
                                raise ValueError("no_activity")
            if getattr(session, "_asr_path", None) != identity:
                session._asr = recognizer() if primary else recognizer(fallback)
                session._asr_path = identity
            job = SimpleNamespace(locale=locale, expected_text_sha256=None, detect_language=True)
            result = session._asr(job, window)
            if not result["text"].strip():
                raise ValueError("no_speech")
            if result.get("review_required") or reason(result, None) or silent_word(window, result["words"]):
                raise ValueError("voice_review")
            if locale == "auto":
                if not result.get("language"):
                    raise ValueError("voice_language")
                return result["text"].strip(), result["language"]
            return result["text"].strip()
    except (wave.Error, EOFError, ImportError, OSError, RuntimeError) as error:
        raise ValueError("speech_setup") from error


def recognizer(model=None, *, segments=False):
    from ..core.model_setup import (
        configured_faster_whisper_directory,
        configured_parakeet,
    )
    if model is not None:
        return spoken_reference.Recognizer(model, segments=segments)
    primary = configured_parakeet()
    fallback = configured_faster_whisper_directory()
    whisper = spoken_reference.Recognizer(fallback, segments=segments) if fallback else None
    if primary:
        return Cascade(primary, whisper, segments)
    return whisper or (spoken_reference.Recognizer(None, segments=True) if segments else spoken_reference.Recognizer(None))
