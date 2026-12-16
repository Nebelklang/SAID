"""Keep the optional studio integration separate from offline transcription."""
from importlib.util import find_spec

if find_spec("game_dubbing_pipeline") is None:
    from .local_asr import (
        LocalFasterWhisper, faster_whisper_artifact_hashes, resolve_faster_whisper_model,
        regular_file_generation, verified_source_hash,
    )
    BACKEND = "standalone-1"
else:
    BACKEND = "studio"

    def __getattr__(name):
        # Inspecting the SDK or reading a cache must not load optional audio engines.
        if name in ("regular_file_generation", "verified_source_hash"):
            from game_dubbing_pipeline.core import file_integrity
            return getattr(file_integrity, name)
        if name in ("LocalFasterWhisper", "faster_whisper_artifact_hashes", "resolve_faster_whisper_model"):
            from game_dubbing_pipeline.adapters.asr import local_faster_whisper
            return getattr(local_faster_whisper, name)
        raise AttributeError(name)
