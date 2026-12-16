"""Adapter for Drama 3 packages with speech.cpp's integrated Fish Audio codec."""
import hashlib
from pathlib import Path
import platform
import zipfile

from .sources import verified_archive

VERSION = "0.19.0"
BASE = f"https://github.com/nyosegawa/speech.cpp/releases/download/v{VERSION}/"
PINS = {
    "windows-x64-vulkan": "b9f5b6f25525c8cf1573e786a306d90568cae4e5e4518726a5474e55705f358b",
    "linux-x64-cpu": "192bd0e342ead8b83df713b30421ef0566b317293d0891fa73ebf007734fb7c2",
    "linux-x64-vulkan": "f5c0044cb6ecc8b6976a9df31d936461d5b11a35f2263c8f33073e924ad03dea",
    "macos-arm64-metal": "f5d769da192f0fdc99ae6e9d671ce235ba21348f9728238b32955aa16ccb9e20",
}


def runtime(root, backend, work):
    """Run from a fresh private directory and never reuse unchecked libraries."""
    system, machine = platform.system(), platform.machine().lower()
    target = None
    if machine in ("amd64", "x86_64") and backend in ("cpu", "vulkan"):
        if system == "Windows":
            target = "windows-x64-vulkan"
        elif system == "Linux":
            target = "linux-x64-" + backend
    if system == "Darwin" and machine == "arm64" and backend in ("cpu", "metal"):
        target = "macos-arm64-metal"
    if not target:
        raise ValueError("unsupported_speech_backend")
    name = f"speech-{VERSION}-{target}.zip"
    path = verified_archive(root, name, BASE+name, PINS[target], "SAID_DRAMA_SPEECH_ARCHIVE")
    executable = work / ("speech.exe" if system == "Windows" else "speech")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != PINS[target]:
            raise RuntimeError("speech_runtime_changed")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                filename = Path(info.filename).name
                if filename != info.filename or filename in (".", "..") or ":" in filename:
                    raise RuntimeError("invalid_speech_archive")
                with (work / filename).open("xb") as out:
                    out.write(archive.read(info))
    executable.chmod(0o700)
    return executable


def arguments(exe, model, line, backend, threads, output):
    return [str(exe), "tts", str(model), "--device", backend, "--voice", "none",
            "--seed", "123", "--threads", str(threads), "--max-seconds",
            str(line["frames"] * 2048 / 44100), "-o", str(output), line["spoken"]]
