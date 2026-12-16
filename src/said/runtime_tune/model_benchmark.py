"""Private, per-host policies. No benchmark or download during model loading."""
import hashlib
import json
import math
import os
import platform
from importlib.metadata import version
from pathlib import Path

from ..core.jobs import write_receipt
from ..core.packs import store_path
from . import runtime_tune as tune

DEFAULT = {"drama3": 4, "asr": 4, "parakeet": 2, "pp-ocrv6": 2}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def identity(model, root, hw):
    """Match installed artifacts, CPU topology, OS and execution engine."""
    versions = []
    if model == "drama3":
        paths = list(map(Path, root))
        if len(paths) != 3 or not hw.gpu_name or hw.gpu_mib <= 0:
            raise ValueError("unavailable")
    elif model == "parakeet":
        from game_dubbing_pipeline.adapters.asr import local_parakeet
        from ..dialogue.parakeet import PYTHON
        from shutil import which
        paths = [Path(root), PYTHON, Path(local_parakeet.__file__).with_name("parakeet_worker.py"),
                 Path(which("ffmpeg") or "")]
        packages = PYTHON.parent.parent / "Lib" / "site-packages"
        for name in ("nemo_toolkit", "torch", "soundfile", "scipy", "numpy"):
            pins = list(packages.glob(name + "-*.dist-info/METADATA"))
            if len(pins) != 1:
                raise ValueError("unverified local NeMo installation")
            paths.extend(pins)
    elif model == "asr":
        paths = [Path(root) / name for name in ("model.bin", "config.json", "tokenizer.json")]
        paths.extend(sorted(Path(root).glob("vocabulary.*")))
        extra = Path(root) / "preprocessor_config.json"
        if extra.exists():
            paths.append(extra)
        versions = [version("faster-whisper"), version("ctranslate2")]
    elif model == "pp-ocrv6":
        from ..game.texture_ocr import WEIGHTS
        paths = [Path(root) / name for name in sorted(WEIGHTS)]
        versions = [version("onnxruntime")]
    else:
        raise ValueError("unsupported")
    stamps = []
    for path in paths:
        st = path.stat()
        if not path.is_file() or st.st_size <= 0:
            raise ValueError("missing")
        stamps.append([os.path.normcase(str(path.resolve())), st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino])
    return digest(["said.local.threads.v1", model, hw.fingerprint(), hw.ram_mib, hw.commit_mib,
                   hw.gpu_mib, platform.processor(), platform.release(), versions, stamps])


def candidates(model, hw):
    baseline = DEFAULT[model]
    if hw.physical_cores < baseline or hw.ram_mib <= 0:
        return []
    choices = tune.sweep_candidates(hw)
    above = sorted(x for x in choices if baseline < x <= min(16, hw.physical_cores))
    other = above[0] if above else max(1, baseline // 2)
    return [baseline, other]


def select(key, options, records):
    """A B B A. Require two complete comparable passes and a consistent winner."""
    if len(options) != 2 or len(set(options)) != 2 or len(records) != 4:
        raise ValueError("incomplete")
    times = []
    first = records[0]
    for row, threads in zip(records, options + options[::-1]):
        t = row["seconds"]
        count = row["count"]
        if (row["key"] != key or type(row["threads"]) is not int or row["threads"] != threads
                or type(count) is not int or count < 1 or count != first["count"]
                or type(t) not in (int, float) or not math.isfinite(t) or t <= 0
                or row["quality"] is not True or row["no_spill"] is not True):
            raise ValueError("unsafe_measurement")
        for field in ("inputs", "outputs"):
            h = row[field]
            if not isinstance(h, str) or len(h) != 64 or any(c not in "0123456789abcdef" for c in h) or h != first[field]:
                raise ValueError("work_changed")
        times.append(t / count)
    a, b, c, d = times
    placement = {}
    if any("model_sha256" in row for row in records):
        pin = first.get("model_sha256")
        if (not isinstance(pin, str) or len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin)
                or any(row.get("model_sha256") != pin for row in records)):
            raise ValueError("model changed")
        placement["model_sha256"] = pin
    if any("cpu_layers" in row or "requested_layers" in row for row in records):
        actual = [r["cpu_layers"] for r in records]
        requested = [r["requested_layers"] for r in records]
        if (any(type(x) is not int or not 0 <= x <= 128 for x in actual)
                or actual != [actual[0], actual[0]+1, actual[0]+1, actual[0]]
                or requested != [None, actual[1], actual[1], None]
                or any(x is not None and type(x) is not int for x in requested)):
            raise ValueError("unconfirmed placement")
        placement.update(baseline_cpu_layers=actual[0], tested_cpu_layers=actual[1])
    # Keep baseline in ties and when the order reverses the result.
    win = b * (1 + tune.SAME_SPEED) < a and c * (1 + tune.SAME_SPEED) < d
    if "tested_cpu_layers" in placement:
        placement["cpu_layers"] = actual[int(win)]
    return {**placement, "threads": options[int(win)], "seconds_per_take": (b+c)/2 if win else (a+d)/2,
            "baseline_seconds_per_take": (a+d)/2, "improved": win}


def policy_file(model, key):
    return store_path().parent / "runtime-profiles" / model / (key + ".json")


def load(model, key, options):
    try:
        path = policy_file(model, key)
        if path.stat().st_size > 32768:
            return None
        doc = json.loads(path.read_bytes())
        if (doc["model"] != model or doc["options"] != options or doc["key"] != key
                or type(doc["enabled"]) is not bool or digest(doc["records"]) != doc["checksum"]):
            return None
        return doc, select(key, options, doc["records"])
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None


def save(model, key, options, records, enabled):
    select(key, options, records)
    path = policy_file(model, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_receipt(path, {"model": model, "key": key, "options": options, "records": records,
                         "checksum": digest(records), "enabled": enabled})


def active_profile(model, root, hw=None):
    try:
        if not (store_path().parent / "runtime-profiles" / model).is_dir():
            return None
        hw = hw or tune.detect(require_single_gpu=True)
        key = identity(model, root, hw)
        policy = load(model, key, candidates(model, hw))
        if policy and policy[0]["enabled"] and policy[1]["improved"]:
            return policy[1]
    except (OSError, ImportError, RuntimeError, TypeError, ValueError):
        pass
    return None


def active_threads(model, root, hw=None):
    profile = active_profile(model, root, hw)
    return profile["threads"] if profile else None
