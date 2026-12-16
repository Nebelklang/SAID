"""Pick speech-runtime options from the hardware this machine actually has.

The renderer never hard-codes thread counts or cache switches. `detect()` reads
CPU cores, memory commit (RAM + page file) and GPU memory; `choose()` turns that
into runtime options. If a measured sweep for this hardware fingerprint exists,
the measurement wins over the rule of thumb.

Measured on one laptop (24 cores / 32 threads, 16 GiB GPU, Drama 3 Q4 MoE,
12 lines): threads 4 -> 50.1 s, 8 -> 40.1 s, 16 -> 41.6 s, 22 -> 40.2 s,
output bit-identical; the GPU step time (~28 ms) is the floor beyond 8 threads.
Codec on CPU was slower (50.0 s) and freed no room for more GPU experts.
Pre-encoded reference codes: 12.7 s -> 4.0 s per line, bit-identical.

Standard library only. Nothing here starts GPU work.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

#: share of physical cores the renderer may take; the rest stays free for ASR,
#: agents and the desktop. Measured gains flatten at about a third of 24 cores.
CPU_SHARE = 2 / 3
MIN_THREADS = 4
MAX_THREADS_GPU = 16
#: a measured setting within this fraction of the best is "as fast"; the
#: smaller thread count then wins because it leaves the machine responsive.
SAME_SPEED = 0.05


@dataclass(frozen=True)
class Hardware:
    logical_cores: int
    physical_cores: int
    ram_mib: int
    commit_mib: int
    gpu_name: str
    gpu_mib: int
    system: str

    def fingerprint(self) -> str:
        key = f"{self.system}|{self.physical_cores}|{self.logical_cores}|{self.gpu_name}|{self.gpu_mib // 1024}|{self.ram_mib // 4096}"
        return hashlib.sha256(key.encode()).hexdigest()[:16]


# Cache only the slow CPU topology query, keyed by the current logical count.
@lru_cache(maxsize=8)
def _physical_cores(logical: int) -> int:
    if sys.platform == "win32":
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum"],
                                 capture_output=True, text=True, timeout=20).stdout.strip()
            if out.isdigit() and int(out) > 0:
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass
    elif Path("/proc/cpuinfo").exists():
        pairs = set()
        phys = core = None
        for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
            if line.startswith("physical id"):
                phys = line.split(":")[1].strip()
            elif line.startswith("core id"):
                core = line.split(":")[1].strip()
                pairs.add((phys, core))
        if pairs:
            return len(pairs)
    return max(1, logical // 2)


def _memory_mib() -> tuple[int, int]:
    """(physical RAM, commit limit = RAM + page file), both MiB."""
    if sys.platform == "win32":
        class MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        status = MemStatus()
        status.dwLength = ctypes.sizeof(MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.ullTotalPhys >> 20, status.ullTotalPageFile >> 20
    info = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            name, value = line.split(":", 1)
            info[name] = int(value.split()[0]) // 1024
    except (OSError, ValueError):
        return 0, 0
    ram = info.get("MemTotal", 0)
    return ram, ram + info.get("SwapTotal", 0)


def _gpu(device: str | None = None, *, require_single_gpu: bool = False) -> tuple[str, int]:
    if require_single_gpu and device not in (None, "0"):
        return "", 0
    exe = shutil.which("nvidia-smi")
    if not exe:
        return "", 0
    try:
        command = [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]
        if device is not None and not require_single_gpu:
            command.append(f"--id={device}")
        out = subprocess.run(command, capture_output=True, text=True, timeout=20, check=True).stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError):
        return "", 0
    if not out or (require_single_gpu and len(out) != 1):
        return "", 0
    try:
        name, mib = out[0].rsplit(",", 1)
        return name.strip(), int(float(mib))
    except (ValueError, OverflowError):
        return "", 0


def detect(device: str | None = None, *, require_single_gpu: bool = False) -> Hardware:
    logical = os.cpu_count() or 1
    ram, commit = _memory_mib()
    gpu_name, gpu_mib = _gpu(device, require_single_gpu=require_single_gpu)
    return Hardware(logical, _physical_cores(logical), ram, commit, gpu_name, gpu_mib, platform.system())


def rule_threads(hw: Hardware) -> int:
    if not hw.gpu_mib:  # whole model on the CPU: every physical core helps
        return max(1, hw.physical_cores)
    return min(max(1, hw.physical_cores), max(MIN_THREADS, min(MAX_THREADS_GPU, int(hw.physical_cores * CPU_SHARE))))


def measured_threads(sweep: dict[str, float]) -> int | None:
    """Smallest thread count within SAME_SPEED of the fastest measured run."""
    runs = {int(k): float(v) for k, v in sweep.items() if float(v) > 0}
    if not runs:
        return None
    best = min(runs.values())
    return min(t for t, s in runs.items() if s <= best * (1 + SAME_SPEED))


def needs_sweep(hw: Hardware, measurements: dict[str, Any] | None) -> bool:
    """True until this hardware fingerprint has a measured thread sweep."""
    return not (measurements or {}).get(hw.fingerprint(), {}).get("threads_sweep_s")


def sweep_candidates(hw: Hardware) -> list[int]:
    """A few thread counts around the rule of thumb, cheap enough to try once per machine."""
    rule = rule_threads(hw)
    picks = {MIN_THREADS, max(MIN_THREADS, rule // 2), rule, min(hw.physical_cores, rule * 3 // 2)}
    return sorted(t for t in picks if 1 <= t <= max(1, hw.physical_cores)) or [max(1, hw.physical_cores)]


def load_measurements(path: str | Path | None) -> dict[str, Any]:
    if not path or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def record_sweep(path: str | Path, hw: Hardware, sweep: dict[int, float], note: str = "") -> None:
    data = load_measurements(path)
    entry = data.setdefault(hw.fingerprint(), {"hardware": asdict(hw)})
    entry["threads_sweep_s"] = {str(k): v for k, v in sweep.items()}
    if note:
        entry["note"] = note
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def choose(hw: Hardware, measurements: dict[str, Any] | None = None) -> dict[str, Any]:
    """Runtime options plus the reason for each choice."""
    entry = (measurements or {}).get(hw.fingerprint(), {})
    measured = measured_threads(entry.get("threads_sweep_s", {}))
    threads = measured or rule_threads(hw)
    why = {"threads": "measured sweep on this hardware" if measured else "rule: 2/3 of physical cores, 4..16 with GPU"}
    if measured is None and 0 < hw.gpu_mib < 8192:
        threads = max(threads, min(max(1, hw.physical_cores), MAX_THREADS_GPU))
        why["threads"] = "rule: under 8 GiB GPU memory, up to 16 physical cores for CPU experts"
    options: dict[str, Any] = {
        "threads": threads,
        # Keep the existing renderer suggestions; certified profiles are resolved separately.
        "reference_codes": True,
        "prefix_cache": "8",
        "prompt_state_cache": "true",
        # the runtime fits expert layers to the free GPU memory itself
        "cpu_expert_layers": "auto",
        "backend": "cuda" if hw.gpu_mib else "cpu",
        "codec_backend": "same",
    }
    why["codec_backend"] = "codec on CPU measured slower and freed no GPU expert layers"
    if 0 < hw.gpu_mib < 8192:
        why["gpu"] = "under 8 GiB GPU memory: most experts stay on the CPU, threads matter more"
    options["_why"] = why
    options["_hardware"] = asdict(hw) | {"fingerprint": hw.fingerprint()}
    return options


Q4_LOCAL_MODE = "said-q4-local-auto"
Q4_MODEL_SHA256 = "4ffc1028e0133497a551c5661a6b709639c4ac0da38b8d421ee51f52ab4b0574"
Q4_CODEC_RUNTIME_SHA256 = "573c1bf6459e41e0aea3cd40fc4f09cf35e77347729c8c5b73e13d88e7768cf2"
Q4_CODEC_SPEC_SHA256 = "fc11fc93d5ae8a3725b9bbf2fe2fdda5abd3c997471c3151519be1bd3c619443"


def validated_q4_profile(hw, runtime_sha256, spec_sha256, model_sha256, *, short_context=False):
    """Match the pinned Q4_K_S codec A/B to the measured host and workload path."""
    if (hw.fingerprint() != "12bbd99f26447836" or runtime_sha256 != Q4_CODEC_RUNTIME_SHA256
            or spec_sha256 != Q4_CODEC_SPEC_SHA256 or model_sha256 != Q4_MODEL_SHA256):
        return None
    options = ["fish_drama3.split_codec_weights=true"]
    if short_context:
        options.extend((
            "fish_drama3.cpu_expert_layers=18",
            "fish_drama3.context_length=1024",
            "fish_drama3.backbone_prefill_cache_mb=64",
            "fish_drama3.tower_prefill_cache_mb=64",
            "fish_drama3.prefix_cache=8",
            "fish_drama3.prompt_state_cache=true",
        ))
    return {"name": "q4-4090-laptop-16gb", "threads": 8, "session_options": options,
            "short_context": short_context}


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="Show the speech-runtime options SAID picks for this machine.")
    p.add_argument("--measurements", help="JSON file with measured sweeps per hardware fingerprint")
    args = p.parse_args(argv)
    print(json.dumps(choose(detect(), load_measurements(args.measurements)), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
