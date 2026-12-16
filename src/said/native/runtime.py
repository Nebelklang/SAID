"""Build the bundled speech engine on demand and render bounded, local voice previews."""
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import time
import wave

from ..core.jobs import project_lock, write_receipt
from ..core.model_readiness import Artifact, DRAMA_VARIANTS, _identity
from ..core.packs import store_path
from ..core.provenance import hash_file

from .sources import SOURCE, materialize

SPEC = SOURCE / "model_specs/fish_drama3.json"
_BINARY = "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"


def identify(model, *, _verified=None):
    """Match by content. A custom file name and an installed file name are equivalent."""
    before = _identity(model)
    size = before[2]
    def fingerprint():
        if _verified is not None and _verified[:2] == (model, before):
            return _verified[2]
        return hash_file(model)
    choices = [(key, item) for key, item in DRAMA_VARIANTS.items() if item.size == size]
    if not choices:
        from .gguf import layout
        engine = layout(model)
        digest = fingerprint()
        if _identity(model) != before:
            raise ValueError("drama_model_pin_mismatch")
        return "local-" + engine, Artifact(model.name, size, digest, "")
    digest = fingerprint()
    key, item = next(((k, v) for k, v in choices if v.sha256 == digest), (None, None))
    if item is None or _identity(model) != before:
        raise ValueError("drama_model_pin_mismatch")
    return key, item


def revision(backend):
    if backend not in ("cpu", "cuda", "metal", "vulkan", "hip"):
        raise ValueError("unsupported_backend")
    digest = hashlib.sha256(f"{platform.system()}:{platform.machine()}:{backend}:1".encode())
    for path in sorted(SOURCE.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(SOURCE).as_posix().encode() + b"\0")
            digest.update(bytes.fromhex(hash_file(path)))
    return digest.hexdigest()


def ensure_runtime(root, backend="cpu"):
    """Build only from the installed source. Never discover an executable on a model path."""
    stamp = revision(backend)
    build = root / stamp[:20]
    receipt = build / "runtime.json"
    executable = build / "bin" / _BINARY
    with project_lock(build, "native-build", write_status=False):
        if receipt.exists():
            row = json.loads(receipt.read_text(encoding="utf-8"))
            if (row.get("source") != stamp or executable.is_symlink()
                    or hash_file(executable) != row.get("executable")):
                raise RuntimeError("native_runtime_changed")
            return executable
        cmake = shutil.which("cmake")
        if not cmake:
            raise RuntimeError("cmake_required")
        source = build / "source"
        materialize(root, source)
        flags = [f"-DENGINE_ENABLE_{kind.upper()}={'ON' if backend == kind else 'OFF'}"
                 for kind in ("cuda", "hip", "metal", "vulkan")]
        with (build / "build.log").open("wb") as log:
            for cmd in ([cmake, "-S", str(source), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
                         "-DSPM_ENABLE_SHARED=OFF", "-DAUDIOCPP_DEPLOYMENT_BUILD=OFF", "-DENGINE_ENABLE_LLAMAFILE=OFF",
                         "-DCMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE=" + str(build / "bin"), *flags],
                        [cmake, "--build", str(build), "--target", "audiocpp_cli", "--config", "Release",
                         "--parallel", "4"]):
                if subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode:
                    raise RuntimeError("native_build_failed")
        if revision(backend) != stamp:
            raise RuntimeError("native_source_changed")
        write_receipt(receipt, {"source": stamp, "executable": hash_file(executable)})
    return executable


def compile_line(text, seconds, *, direction=""):
    """Keep direction separate. A frame budget is a ceiling, never a timing approval."""
    if (not isinstance(text, str) or not text.strip() or len(text) > 400
            or any(c in text for c in "\0<>[]") or text.lstrip().startswith("-")):
        raise ValueError("invalid_spoken_text")
    if type(seconds) not in (int, float) or not 0.05 <= seconds <= 30:
        raise ValueError("invalid_duration")
    return {"spoken": text.strip(), "direction": direction, "frames": int(seconds * 44100 / 2048)}


def _vulkan_device(exe):
    # Ask the very same binary, so indices respect the driver's visibility mask.
    result = subprocess.run([str(exe),"--list-devices"], cwd=SOURCE, capture_output=True, timeout=30)
    devices = re.findall(rb'^Vulkan:(\d+) ".*" \[(I?GPU)\]\r?$', result.stdout, re.M)
    if result.returncode or not devices:
        raise RuntimeError("vulkan_unavailable")
    return min(devices, key=lambda row: row[1]!=b"GPU")[0].decode("ascii")


def render_selected(setup, text, *, backend="cpu"):
    """Snapshot the explicit selection, never fall back to a previously configured variant."""
    verified = None
    with setup.lock:
        candidate = setup.benchmark_target()
        provider = setup.provider
        if candidate:
            model, digest, variant = candidate
            if variant == "local":
                job, stamps = setup.checked_files.get("drama3", (None, ()))
                if job is setup.drama_install and len(stamps) == 1 and stamps[0][0] == model:
                    verified = (model, stamps[0][1], digest)
            provider = None
        elif setup.drama_install["state"] == "idle":
            model = getattr(provider, "checked_model", lambda: None)()
            digest = provider.artifact.sha256 if model else None
        else:
            model = None
    if not model:
        raise ValueError("model_not_ready")
    return render(model, text, backend=backend, provider=provider, expected_sha256=digest, _verified=verified)


def render(model, text, *, seconds=8, backend="cpu", threads=4, root=None, provider=None, expected_sha256=None, _verified=None):
    line = compile_line(text, seconds)
    if type(threads) is not int or not 1 <= threads <= 128:
        raise ValueError("invalid_threads")
    root = root or store_path().parent / "drama-native"
    model = Path(model).absolute()
    with project_lock(root, "drama-preview", write_status=False):
        before = _identity(model)
        if provider and provider.checked_model() == model:
            item = provider.artifact
            key = next(k for k, v in DRAMA_VARIANTS.items() if v == item)
        else:
            key, item = identify(model) if _verified is None else identify(model, _verified=_verified)
        if expected_sha256 is not None and expected_sha256 != item.sha256:
            raise ValueError("drama_model_pin_mismatch")
        integrated = (key == "local-speech.cpp" if key.startswith("local-")
                      else item.filename.startswith("Drama-35B-A3B-v3-"))
        # Only the pinned checkpoint family shares this tensor map. A local
        # GGUF with similar metadata must never enter the fixed-shape loader.
        bridge = key in {"q4-speech","q5","q6","q8","f16"} and backend in {"cpu","vulkan"}
        if bridge:
            chosen = os.environ.get("SAID_DRAMA_SPEECH_ENGINE", "drama3-lowmem")
            if key == "q4-speech":
                chosen = os.environ.get("SAID_DRAMA_Q4_SPEECH_ENGINE", chosen)
            if chosen not in {"drama3-lowmem", "speech.cpp"}:
                raise ValueError("unsupported_speech_backend")
            bridge = chosen == "drama3-lowmem"
            integrated = not bridge
        if not integrated:
            exe = ensure_runtime(root, backend)
        if _identity(model) != before:
            raise RuntimeError("model_changed")
        with tempfile.TemporaryDirectory(dir=root, prefix="voice-") as work:
            output = Path(work) / "preview.wav"
            spec = SPEC
            if bridge:
                from .speech_layout import prepare
                spec = prepare(model, Path(work), SPEC)
            if integrated:
                from . import speech_codec
                exe = speech_codec.runtime(root, backend, Path(work))
                cmd = speech_codec.arguments(exe, model, line, backend, threads, output)
            else:
                cmd = [str(exe), "--task", "tts", "--family", "fish_drama3", "--backend", backend,
                   "--mode", "offline", "--model", str(model), "--text", line["spoken"],
                   "--max-tokens", str(line["frames"]), "--threads", str(threads), "--seed", "123",
                   "--model-spec-override", str(spec), "--out-format", "pcm16", "--out", str(output)]
                if backend == "vulkan":
                    cmd.extend(["--device", _vulkan_device(exe)])
            started = time.monotonic()
            try:
                result = subprocess.run(cmd, cwd=SOURCE, capture_output=True, timeout=1800)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("native_render_timeout") from exc
            elapsed = time.monotonic() - started
            if result.returncode not in ((0, 3) if integrated else (0,)) or not output.is_file():
                raise RuntimeError("native_model_or_codec_error")
            if integrated:
                reached_limit = result.returncode == 3
            else:
                summaries = [line.partition(b"=")[2] for line in result.stdout.splitlines()
                             if line.startswith(b"custom_schema_output=")]
                if len(summaries) != 1:
                    raise RuntimeError("missing_native_receipt")
                report = json.loads(summaries[0])
                if report.get("schema") != "drama3_generation_v1" or report["data"]["failed_chunks"] != 0:
                    raise RuntimeError("incomplete_preview")
                reached_limit = report["data"]["reached_limit"]
            if _identity(model) != before:
                raise RuntimeError("model_changed")
            with wave.open(str(output), "rb") as wav:
                samples, rate = wav.getnframes(), wav.getframerate()
                pcm = wav.readframes(samples)
                frames = (samples + 2047) // 2048 if integrated else report["data"]["frames"]
                if (rate != 44100 or wav.getnchannels() != 1 or wav.getsampwidth() != 2
                        or (not integrated and samples != frames * 2048) or samples > line["frames"] * 2048 or not any(pcm)
                        or len(pcm) != samples * wav.getnchannels() * wav.getsampwidth()):
                    raise RuntimeError("invalid_preview")
            return {"variant": key, "model_sha256": item.sha256, "backend": backend,
                    "frame_budget": line["frames"], "frames": frames, "samples": samples, "rate": rate,
                    "render_seconds": round(elapsed, 4), "review_required": True,
                    "reached_limit": reached_limit,
                    "engine": "speech.cpp" if integrated else "drama3-lowmem",
                    "audio": base64.b64encode(output.read_bytes()).decode("ascii")}
