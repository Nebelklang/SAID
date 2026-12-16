"""Checks for the CPU and Vulkan routes for pinned speech.cpp checkpoints."""
import json
import os
from pathlib import Path
import subprocess
import wave

import pytest

from said.native import runtime, speech_layout


def test_reject_incomplete_speech_metadata(tmp_path):
    model = tmp_path / "short.gguf"
    model.write_bytes(b"GGUF" + (3).to_bytes(4, "little") + (1531).to_bytes(8, "little"))
    with pytest.raises(ValueError, match="invalid_speech_header"):
        speech_layout.prepare(model, tmp_path, runtime.SPEC)


@pytest.mark.parametrize("key,backend", [("q4-speech", "metal"), ("q6", "cuda"), ("local-speech.cpp", "cpu"), ("local-speech.cpp", "vulkan")])
def test_other_layouts_keep_speech_engine(tmp_path, monkeypatch, key, backend):
    from said.native import speech_codec
    model = tmp_path / "sample.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(runtime, "identify", lambda _: (key, runtime.DRAMA_VARIANTS.get(key, runtime.DRAMA_VARIANTS["q4-speech"])))
    monkeypatch.setattr(runtime, "ensure_runtime", lambda *_: pytest.fail("wrong engine"))
    def selected(root, device, work):
        assert device == backend
        raise RuntimeError("speech.cpp selected")
    monkeypatch.setattr(speech_codec, "runtime", selected)
    with pytest.raises(RuntimeError, match="speech.cpp selected"):
        runtime.render(model, "Test", root=tmp_path, backend=backend)


def test_invalid_q4_speech_engine(tmp_path, monkeypatch):
    model = tmp_path / "sample.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setenv("SAID_DRAMA_Q4_SPEECH_ENGINE", "unknown")
    monkeypatch.setattr(runtime, "identify", lambda _: ("q4-speech", runtime.DRAMA_VARIANTS["q4-speech"]))
    with pytest.raises(ValueError, match="unsupported_speech_backend"):
        runtime.render(model, "Test", root=tmp_path)


@pytest.mark.parametrize("variant",["q4-speech","q5","q6","q8","f16"])
@pytest.mark.parametrize("backend",["cpu","vulkan"])
def test_native_speech_preview_uses_selected_path(tmp_path, monkeypatch, variant, backend):
    monkeypatch.delenv("SAID_DRAMA_SPEECH_ENGINE",raising=False)
    model = tmp_path / "sample.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.delenv("SAID_DRAMA_Q4_SPEECH_ENGINE", raising=False)
    monkeypatch.setattr(runtime, "identify", lambda _: (variant, runtime.DRAMA_VARIANTS[variant]))
    monkeypatch.setattr(runtime, "ensure_runtime", lambda *_: tmp_path / "native")

    def prepare(path, work, source):
        assert source == runtime.SPEC and path == model
        return work / "speech.json"

    def run(args, **kw):
        if args[-1]=="--list-devices":
            assert backend=="vulkan"
            return subprocess.CompletedProcess(args,0,b'Vulkan:0 "Shared" [IGPU]\r\nVulkan:1 "Dedicated" [GPU]\r\n')
        if backend=="vulkan":
            assert args[args.index("--device")+1]=="1"
        assert args[args.index("--backend")+1] == backend
        assert Path(args[0]) == tmp_path / "native"
        assert Path(args[args.index("--model") + 1]) == model
        spec = Path(args[args.index("--model-spec-override") + 1])
        assert spec.parent.parent == tmp_path and spec.name == "speech.json"
        with wave.open(args[args.index("--out") + 1], "wb") as w:
            w.setparams((1, 2, 44100, 0, "NONE", ""))
            w.writeframes(b"\0\1" * 2048)
        row = dict(schema="drama3_generation_v1", data=dict(frames=1, failed_chunks=0, reached_limit=False))
        return subprocess.CompletedProcess(args, 0, b"custom_schema_output=" + json.dumps(row).encode())

    monkeypatch.setattr(speech_layout, "prepare", prepare)
    monkeypatch.setattr(runtime.subprocess, "run", run)
    result = runtime.render(model, "Test", root=tmp_path,backend=backend)
    assert result["samples"] == 2048 and result["engine"] == "drama3-lowmem"
    assert not list(tmp_path.glob("voice-*"))


def test_real_speech_checkpoint(monkeypatch):
    filename = os.getenv("SAID_TEST_Q4_SPEECH")
    if not filename:
        pytest.skip("Set SAID_TEST_Q4_SPEECH to a local pinned model")
    monkeypatch.delenv("SAID_DRAMA_Q4_SPEECH_ENGINE", raising=False)
    monkeypatch.delenv("SAID_DRAMA_SPEECH_ENGINE",raising=False)
    backend = os.getenv("SAID_TEST_SPEECH_BACKEND","cpu")
    assert backend in ("cpu","vulkan")
    result = runtime.render(Path(filename), "Hallo Welt.", seconds=2, backend=backend)
    assert result["backend"] == backend
    assert result["variant"] == "q4-speech" and result["engine"] == "drama3-lowmem"
    assert result["model_sha256"] == runtime.DRAMA_VARIANTS["q4-speech"].sha256
    assert 0 < result["frames"] < result["frame_budget"]
    assert result["samples"] == result["frames"] * 2048
    assert not result["reached_limit"]
