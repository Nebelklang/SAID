"""Isolated optional CPU speech restoration. No discovery, network or audio files."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

WEIGHTS = {
    "m": "6cbadb2b6b839e444bb65223c69eea162c8ad08f36e9d0a64144672c4095ab36",
    "g": "0bdd13c21466f5963d9d1f86a9d84fc6196868318fe22c6b0a750f041805adda",
}


def configured():
    interpreter = os.getenv("SAID_MOSS_PYTHON")
    model = os.getenv("SAID_MOSS_MODEL")
    return bool(interpreter and model and Path(interpreter).is_absolute() and Path(interpreter).is_file()
                and Path(model).is_absolute() and all((Path(model) / f"last_best_checkpoint_{k}.pt").is_file()
                                                      for k in WEIGHTS))


def restore(samples):
    import numpy as np
    if not configured():
        raise ValueError("moss_missing")
    try:
        job = subprocess.run([os.environ["SAID_MOSS_PYTHON"], "-I", "-B", str(Path(__file__).resolve())],
                             input=samples.astype("<f4").tobytes(), stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=300, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("moss_failed") from exc
    if len(job.stdout) != len(samples)*4:
        raise ValueError("moss_failed")
    restored = np.frombuffer(job.stdout, dtype="<f4")
    if not np.all(np.isfinite(restored)) or not np.any(restored):
        raise ValueError("moss_failed")
    return restored


def worker():
    from types import SimpleNamespace
    import numpy as np
    import torch
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    import clearvoice
    from clearvoice.models.mossformer2_sr.mossformer2_sr_wrapper import MossFormer2_SR_48K
    from clearvoice.utils.decode import decode_one_audio_mossformer2_sr_48k

    raw = sys.stdin.buffer.read(60 * 48000 * 4 + 1)
    if not 4800 * 4 <= len(raw) <= 60 * 48000 * 4:
        raise ValueError("Invalid signal")
    samples = np.frombuffer(raw, dtype="<f4").copy()
    config = Path(clearvoice.__file__).parent / "config/inference/MossFormer2_SR_48K.json"
    args = SimpleNamespace(**json.loads(config.read_bytes()))
    args.one_time_decode_length, args.decode_window = 20, 4
    torch.manual_seed(20261125)
    net = MossFormer2_SR_48K(args)
    pair = [net.model_m, net.model_g]
    for layer, key, kind in zip(pair, WEIGHTS, ("mossformer", "generator")):
        path = Path(os.environ["SAID_MOSS_MODEL"]) / f"last_best_checkpoint_{key}.pt"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != WEIGHTS[key]:
            raise ValueError("Wrong model revision")
        weights = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)
        layer.load_state_dict({k.removeprefix("module."): v for k, v in weights.get(kind, weights).items()})
        layer.eval()
        del data, weights
    pair[1].remove_weight_norm()
    # Guard the synthesis window against boundary padding and hop-size rounding.
    padded = np.pad(samples, (2048, 2048 + (-len(samples)) % 256))
    with torch.inference_mode():
        audio = decode_one_audio_mossformer2_sr_48k(pair, torch.device("cpu"), padded[None], args)
    return np.asarray(audio[2048:2048+len(samples)], dtype="<f4").tobytes()


if __name__ == "__main__":
    os.environ.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", OMP_NUM_THREADS="4")
    sys.stdout = sys.stderr
    sys.__stdout__.buffer.write(worker())
