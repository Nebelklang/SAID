"""Private stdin/stdout bridge for the optional local NeMo interpreter."""
import base64
import contextlib
import hashlib
import json
import os
import sys


def main():
    source, expected, threads = sys.argv[1:]
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="-1",
                      NEMO_TELEMETRY_ENABLED="0", WANDB_MODE="disabled")
    with open(source,"rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest() != expected:
            raise ValueError("Unexpected checkpoint")
    import numpy as np
    import torch
    from nemo.collections.asr.models import ASRModel

    torch.set_num_threads(int(threads))
    torch.set_num_interop_threads(1)
    model = ASRModel.restore_from(source, map_location="cpu").eval()
    for line in sys.stdin.buffer:
        audio = np.frombuffer(base64.b64decode(line.strip(), validate=True), dtype="<i2")
        if not 0 < audio.size <= 300*16000:
            raise ValueError("Invalid speech window")
        with torch.inference_mode():
            result = model.transcribe([audio.astype("float32") / 32768], batch_size=1,
                                      timestamps=True, verbose=False)
        hypothesis = (result[0] if isinstance(result, tuple) else result)[0]
        words = [{"text":w["word"], "start_seconds":float(w["start"]), "end_seconds":float(w["end"])}
                 for w in (getattr(hypothesis,"timestamp",None) or {}).get("word",())]
        print(json.dumps({"text":hypothesis.text,"words":words}, allow_nan=False),
              file=sys.__stdout__, flush=True)


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        main()
