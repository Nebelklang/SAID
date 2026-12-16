"""Isolated Windows CPU worker for single fixed Foley cues, never arbitrary prompts.

Host supplies a trusted local virtual environment and a fresh private staging
directory. SHA-256 pins identify this installation, not a publisher signature.
Use Python -I -B and accept results only on successful process exit.
"""

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import math
import os
import re
import stat
import sys
import wave
from pathlib import Path

_REVISION = "08b17423649b5714b22eab20f96bf00751f2358a"
_PIPELINE = "models/defs/tflite_pipeline.py"
_DIT = "scripts/rung_dit.py"
_DECODER = "scripts/rung_decoder.py"
_TOKENIZER = "models/tokenizer.model"
_PYTHON = ".venv/Scripts/python.exe"
_SITE = ".venv/Lib/site-packages/"
_RUNTIME = {
    _PIPELINE: "4bcfdbb67bcef5926a67d3df7ac17275353fd12271434aa52350421e013e1a29",
    _DIT: "3fed0dd3fe5aa76cd2141896a81fbb524de17e34334bddf642dd8e68ece1befe",
    _DECODER: "8586fcc92a9d377f05c0e8e25609c91eed6ab8cbe284f525eeb5d682c22ba6fe",
    _TOKENIZER: "61a7b147390c64585d6c3543dd6fc636906c9af3865a5548f27f31aee1d4c8e2",
    _PYTHON: "909bee13773beb499d629c759d164c09747a785d7b7b6104783b444bd074862d",
    _SITE
    + "ai_edge_litert/libLiteRt.dll": "445f51fed26967fc1112e0de9ddfef7d8497b24322bbfe18b556426a60000891",
    _SITE
    + "ai_edge_litert/__init__.py": "a7d8467c67389986cdfdecd4f0e6d31f4fd0f6e735b241701dbfcdd48c472b45",
    _SITE
    + "ai_edge_litert/compiled_model.py": "e8565260daee913a36d63e8fa14474ebe966113a27d8bf05d3829f728220bcf4",
    _SITE
    + "ai_edge_litert/interpreter.py": "e52a1fbfaa10a8fd66192f05f5a764b5585de14f7e8d0790fbb61c94a4cac05a",
    _SITE
    + "ai_edge_litert/cpu_options.py": "b9b6dc2b538e1faeb2757ee6310a0a19cb1b8fb31fe9e43fab5a029038fe3dc7",
    _SITE
    + "ai_edge_litert/options.py": "efe1421f936aee869b51ca2cd0c4b1bc9efb018dcb34b0a8fe5ea7c43a693e57",
    _SITE
    + "ai_edge_litert/_pywrap_litert_compiled_model_wrapper.pyd": "f5740eb7ce0fe1f725c03245553e89b3e8436c27d7fa2e55d6c53057927e06f6",
    _SITE
    + "ai_edge_litert/_pywrap_litert_interpreter_wrapper.pyd": "26560611b5cf52c5c1c07d8343b2c663b4b745b44849ada19b93579b2db15f61",
    _SITE
    + "sentencepiece/_sentencepiece.cp311-win_amd64.pyd": "d673aa1e9f875c5eea37fb9045cb6d0420c0cfa2b7dd824c033d41e50747f8e8",
    _SITE
    + "sentencepiece/__init__.py": "68362fd56619900c20b0ea0816dc825bc48a309451f168d6752c6f2d0d419658",
    _SITE
    + "numpy/__init__.py": "65d5e777b6d662ba19cb80800bef3eb999eda7aee51eea62c308feabf679dba4",
    _SITE
    + "numpy/_core/_multiarray_umath.cp311-win_amd64.pyd": "4fb4c5d62a6bd766eea716350eaf5396580e33cf7dc159e305488d1b7d72dad2",
}
_TEXT = "t5gemma/encoder_fp16.tflite"
_SOUND = "sa3-sm-sfx/dit_fp32.tflite"
_CODEC = "same-s/dec_fp32.tflite"
_WEIGHTS = {
    _TEXT: (
        563818608,
        "8530d0b3e6b9b9dcf1239145c2a853fb749708eaddbb472ff8f0802b50059372",
    ),
    _SOUND: (
        1845785264,
        "06ea22d57bd94318ea4e11d5d4c104f2bb17eca0540623db048bdef33aba5753",
    ),
    _CODEC: (
        246097396,
        "b8b6730b542f334d79e9d9c2aa6ffe46b119c78cf4f9100d532bd77abf8a9861",
    ),
}

MODEL_FP = hashlib.sha256(
    json.dumps(
        [_REVISION, _RUNTIME, _WEIGHTS], sort_keys=True, separators=(",", ":")
    ).encode()
).hexdigest()
_EFFECTS = {
    "table-hit": (
        "A single firm palm slap on a solid wooden tabletop, a sharp dry impact with a short wood resonance.",
        1.5,
    ),
    "door-close": (
        "A single wooden interior door closing with a short mechanical latch click.",
        2.0,
    ),
    "footstep": (
        "One isolated shoe footstep on a wooden floor with a brief soft scuff.",
        1.25,
    ),
}
EFFECT_IDS = tuple(_EFFECTS)
_RATE = 44100
_THREADS = 4
_STEPS = 8
_HIT_CONTEXT = 4.0


def _plain(path, *, directory=False):
    if (
        not path.is_absolute()
        or path.drive.startswith("\\\\")
        or ".." in path.parts
        or any(":" in p or p.endswith((" ", ".")) for p in path.parts[1:])
    ):
        raise ValueError("Expected an absolute local path")
    if os.name == "nt":
        import ctypes

        # A mapped network share also has a drive letter. Check before any file I/O.
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise ValueError("Expected a local drive")
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        check = stat.S_ISDIR if directory or item != path else stat.S_ISREG
        if not check(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Unexpected file type or link")
    return info


def _matches(path, digest, size=None):
    before = _plain(path)
    if size is not None and before.st_size != size:
        return False
    if size is None and not 0 < before.st_size <= 128 * 1024 * 1024:
        return False
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    after = _plain(path)
    return (
        actual == digest
        and os.path.samestat(before, after)
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
    )


def installed(runtime: Path, models: Path) -> bool:
    """Cheap inventory only. Recheck every digest before running inference."""
    try:
        return all(_plain(runtime / part) for part in _RUNTIME) and all(
            _plain(models / part).st_size == size for part, (size, _) in _WEIGHTS.items()
        )
    except (OSError, ValueError):
        return False


def supported(runtime: Path, models: Path) -> bool:
    """Static, stdlib-only content verification. Does not import LiteRT or start inference."""
    try:
        runtime, models = Path(runtime), Path(models)
        return all(
            _matches(runtime / part, digest) for part, digest in _RUNTIME.items()
        ) and all(
            _matches(models / part, digest, size)
            for part, (size, digest) in _WEIGHTS.items()
        )
    except (OSError, ValueError, TypeError):
        return False


class _PinnedSource(importlib.machinery.SourceFileLoader):
    """No bytecode fallback, search path changes or interactive CLI imports."""

    def get_code(self, fullname):
        path = Path(self.path)
        _plain(path)
        with path.open("rb") as stream:
            source = stream.read(65536)
        if hashlib.sha256(source).hexdigest() != _RUNTIME[fullname]:
            raise ValueError("Runtime source mismatch")
        return self.source_to_code(source, self.path)


def _module(runtime, part):
    loader = _PinnedSource(part, str(runtime / part))
    spec = importlib.util.spec_from_loader(part, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _single_hit(audio, frames):
    """Keep the strongest isolated impact with a quiet lead-in and natural decay."""
    import numpy as np

    hop = _RATE // 100
    if audio.shape != (2, round(_HIT_CONTEXT * _RATE)) or not np.isfinite(audio).all():
        raise ValueError("Invalid impact render")
    envelope = np.sqrt(np.mean(audio.reshape(2, -1, hop) ** 2, axis=(0, 2)))
    peak = int(envelope.argmax())
    level = envelope[peak]
    if level <= max(1e-5, 10 * np.median(envelope)):
        raise ValueError("No distinct table impact")
    active = np.flatnonzero(envelope > level * 0.025)
    groups = np.split(active, np.flatnonzero(np.diff(active) > 7) + 1)
    index = next(i for i, group in enumerate(groups) if group[0] <= peak <= group[-1])
    hit = groups[index]
    if hit[-1] - hit[0] > 65 or hit[-1] >= len(envelope) - 3:
        raise ValueError("Unresolved impact or incomplete decay")
    start = max(0, int(hit[0]) - 8)
    if index:
        start = max(start, int(groups[index - 1][-1]) + 3)
    stop = len(envelope)
    if index + 1 < len(groups):
        stop = int(groups[index + 1][0]) - 3
    clip = audio[:, start * hop : min(stop * hop, start * hop + frames)].copy()
    if start:
        clip[:, :hop] *= np.linspace(0, 1, hop)
    clip[:, -hop:] *= np.linspace(1, 0, hop)
    return np.pad(clip, ((0, 0), (0, frames - clip.shape[1])))


def _render(runtime, models, effect, seed):
    import numpy as np

    pipeline = _module(runtime, _PIPELINE)
    dit = _module(runtime, _DIT)
    decoder = _module(runtime, _DECODER)
    description, duration = _EFFECTS[effect]
    # Short conditioning produced continuous artifacts across six table-hit seeds.
    seconds = _HIT_CONTEXT if effect == "table-hit" else duration
    prompt = (
        "TrackType: SFX, "
        + description
        + " Close microphone, quiet surroundings, silence afterwards."
    )
    frames = round(seconds * _RATE)
    length = math.ceil(frames / pipeline.SAMPLES_PER_LATENT)
    ids, mask = pipeline.Tokenizer(runtime / _TOKENIZER)(prompt)
    text = pipeline.T5GemmaTFLite(models / _TEXT, _THREADS)
    hidden = text(ids, mask)
    del text
    network = dit.RungDiT(
        models / _SOUND,
        length,
        hidden,
        mask.astype(np.float32),
        seconds,
        threads=_THREADS,
        weight_cache_path=None,
        cfg=1.0,
    )
    noise, steps = pipeline.make_noise(length, _STEPS, seed)
    schedule = pipeline.build_pingpong_schedule(_STEPS)
    latents = pipeline.sample(network, noise, steps, schedule, None, None)
    del network
    # SAME-S consumes an even latent count. Never extend the delivered clip.
    if length % 2:
        latents = np.concatenate([latents, latents[:, :, -1:]], axis=2)
    codec = decoder.RungDecoder(
        models / _CODEC, threads=_THREADS, weight_cache_path=None, trim=16
    )
    audio = codec.decode(latents)[0, :, :frames]
    if effect == "table-hit":
        return _single_hit(audio, round(duration * _RATE))
    return audio


def _wav(audio, frames):
    import numpy as np

    if (
        not 0 < frames <= 10 * _RATE
        or audio.shape != (2, frames)
        or not np.isfinite(audio).all()
    ):
        raise ValueError("Invalid Foley signal")
    pcm = np.rint(np.clip(audio, -1, 1) * 32767).astype("<i2").T
    if not pcm.any():
        raise ValueError("Empty Foley signal")
    data = io.BytesIO()
    with wave.open(data, "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(_RATE)
        file.writeframes(pcm.tobytes())
    return data.getvalue()


def _stage(stage, runtime, models):
    info = _plain(stage, directory=True)
    if (
        stage.is_relative_to(runtime)
        or stage.is_relative_to(models)
        or any(stage.iterdir())
    ):
        raise ValueError("Expected a separate empty staging directory")
    return info


def main(args):
    if len(args) != 5:
        raise ValueError("Expected runtime, models, effect, seed and stage")
    rt, root, effect, number, destination = args
    if (
        effect not in EFFECT_IDS
        or not re.fullmatch(r"[0-9]{1,10}", number)
        or int(number) > 0xFFFFFFFF
    ):
        raise ValueError("Invalid effect or seed")
    seed = int(number)
    runtime, models, stage = Path(rt), Path(root), Path(destination)
    initial = _stage(stage, runtime, models)
    if not supported(runtime, models):
        raise ValueError("Unsupported local Foley installation")
    if Path(sys.executable) != runtime / _PYTHON:
        raise ValueError("Wrong Foley interpreter")
    frames = round(_EFFECTS[effect][1] * _RATE)
    wav = _wav(_render(runtime, models, effect, seed), frames)
    metadata = {
        "fp": MODEL_FP,
        "seed": seed,
        "effect_id": effect,
        "model": "stable-audio-3-sm-sfx",
        "revision": _REVISION,
        "backend": "litert-cpu",
        "threads": _THREADS,
        "steps": _STEPS,
        "frames": frames,
        "channels": 2,
        "sample_rate": _RATE,
        "seconds": frames / _RATE,
        "sha256": hashlib.sha256(wav).hexdigest(),
        "review_required": True,
    }
    if not os.path.samestat(initial, _stage(stage, runtime, models)):
        raise ValueError("Staging directory changed")
    with (stage / "0.wav").open("xb") as file:
        file.write(wav)
    with (stage / "model.json").open("x", encoding="utf-8") as file:
        json.dump(metadata, file, sort_keys=True)
    return 0


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Use isolated Python -I -B")
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        CUDA_VISIBLE_DEVICES="-1",
        OPENBLAS_NUM_THREADS="1",
    )
    raise SystemExit(main(sys.argv[1:]))
