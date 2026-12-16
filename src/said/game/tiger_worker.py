"""Isolated worker. Only fixed TIGER code and SafeTensors are accepted."""
import hashlib
import json
import os
import sys
from pathlib import Path

RUNTIME = "1ea80507a0bec726d7bc237ea0a6e110ac86ecfc1ebf7aa0e43dae469c0b1029"
PINS = {
    "tiger-speech": ("speech", "1643c4e30cb97bc67024965aae13d631d44efdd304d8379cfd92143791017946",
                     "7e5fac7a9083c94b3a00c524f323188d4dd19ef09a54c29d1fec12ac114922db"),
    "tiger-dnr": ("DnR", "ba9d2f833bf2f3a5855a35d0ccd11c786f6b92f1a482d84404bc4673edb29b54",
                  "dd1c696e72f6adea0085ef1af640882a8260519ad666422835e387a5b4abdd2a"),
}


def checked(path, expected):
    if path.stat().st_size > 18*1024**2:
        raise ValueError("unexpected file size")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("changed separation component")
    return raw


def inputs(root, model):
    folder, config, weights = PINS[model]
    runtime = root / "tiger-runtime.zip"
    checked(runtime, RUNTIME)
    params = json.loads(checked(root/folder/"config.json", config))
    tensors = checked(root/folder/"model.safetensors", weights)
    return runtime, params, tensors


def _full(net,stage,device,lfe):
    import numpy as np
    import torch
    import soundfile as sf
    import runpy
    stream=runpy.run_path(str(Path(__file__).with_name("mdx_worker.py")))
    path=stage/"0.wav"
    net.dialog.to(device)
    with sf.SoundFile(path) as source, sf.SoundFile(path) as reference:
        channels,rate,frames=source.channels,source.samplerate,len(source)
        if not (1<=channels<=8 and 8000<=rate<=96000 and 0<frames<=rate*86400
                and source.subtype=="FLOAT" and lfe in (-1,3) and lfe<channels):
            raise ValueError("Invalid source grid")
        header=stream["_header"](path,frames*channels*4)
        def infer(window):
            result=np.zeros_like(window)
            for i,a in enumerate(window.T):
                if i==lfe or not a.any():
                    continue
                x=torch.from_numpy(a.copy())[None,None,:].to(device)
                result[:,i]=net.dialog(x)[0,2].cpu().numpy()
            return result
        infer.grid=(12*44100,3)
        infer.rectangular=True
        with torch.inference_mode():
            resumed=stream["_write_full"](stage,source,reference,header,infer)
    report=dict(model="tiger-dnr",weights=PINS["tiger-dnr"][2],config=PINS["tiger-dnr"][1],
                runtime=RUNTIME,model_rate=44100,device=device,samples=frames,channels=channels,
                rate=rate,strategy="tiger-overlap",window=12*44100,hop=4*44100,overlap=3,
                lfe=lfe,header_bytes=len(header),resumed_frames=resumed)
    with (stage/"model.json").open("x") as f:
        json.dump(report,f,allow_nan=False)


def run(root, model, stage, scene="", lfe=None):
    if scene not in ("","scene-cpu","scene-cuda") or (scene and model!="tiger-dnr"):
        raise ValueError("invalid scene mode")
    if scene!="scene-cuda" and os.environ.get("CUDA_VISIBLE_DEVICES") != "-1":
        raise RuntimeError("CPU only")
    runtime, config, tensors = inputs(root, model)
    sys.path.insert(0, str(runtime))
    import numpy as np
    import soundfile as sf
    import torch
    from safetensors.torch import load
    from said_tiger.models.tiger import TIGER
    from said_tiger.models.tiger_dnr import TIGERDNR
    from scipy.signal import resample_poly

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    speech = model == "tiger-speech"
    net = (TIGER if speech else TIGERDNR)(**config)
    net.load_state_dict(load(tensors), strict=True)
    net.eval()
    rate = config["sample_rate"]
    if lfe is not None:
        if not scene or rate!=44100:
            raise ValueError("Invalid model")
        return _full(net,stage,"cuda" if scene=="scene-cuda" else "cpu",int(lfe))
    source, sr = sf.read(stage/"0.wav", dtype="float32", always_2d=True)
    if scene:
        if not (16000<=sr<=96000 and 0<len(source)<=60*sr and source.shape[1] in (1,2,6,8)
                and np.isfinite(source).all() and np.max(abs(source))<=4):
            raise ValueError("invalid scene")
        device="cuda" if scene=="scene-cuda" else "cpu"
        net.dialog.to(device)
        voices=np.zeros_like(source)
        with torch.inference_mode():
            for i,channel in enumerate(source.T):
                if i==3 or not channel.any():
                    continue
                audio=resample_poly(channel,rate,sr)
                x=torch.from_numpy(audio)[None,None,:].to(device)
                # Same window overlap and head as TIGERDNR.forward. No other stems needed.
                estimate=net.wav_chunk_inference(net.dialog,x)[2][0].cpu().numpy()
                voices[:,i]=resample_poly(estimate[:len(audio)],sr,rate)[:len(channel)]
        if not np.isfinite(voices).all():
            raise ValueError("invalid estimate")
        with (stage/"1.wav").open("xb") as f:
            sf.write(f,voices,sr,format="WAV",subtype="FLOAT")
        return
    if not (8000 <= sr <= 96000 and 0 < len(source) <= 30*sr and source.shape[1] in (1, 2)
            and np.isfinite(source).all()):
        raise ValueError("invalid input")
    # Speech separation is permutation invariant. Never run independent speaker guesses per channel.
    if speech:
        source = source.mean(axis=1, keepdims=True)
    tracks = []
    with torch.inference_mode():
        for channel in source.T:
            audio = resample_poly(channel, rate, sr)
            padded = np.pad(audio, (0, max(0, rate-len(audio)))) if speech else audio
            x = torch.from_numpy(padded)[None, None, :]
            if speech:
                separated = net(x)[0]
            else:
                # The trained overlap windows provide context even for short isolated utterances.
                separated = torch.stack([stream[0] for stream in net(x)])
            stems = resample_poly(separated.numpy()[:, :len(audio)], sr, rate, axis=1)
            tracks.append(stems[:, :len(source)])
    values = np.stack(tracks, axis=2)
    if not np.isfinite(values).all() or values.shape[1:] != source.shape or np.abs(values).max() > 8:
        raise ValueError("invalid estimates")
    residual = source.astype(float) - values.sum(axis=0, dtype=float)
    for i, track in enumerate([*values, residual], 1):
        with (stage/f"{i}.wav").open("xb") as f:
            sf.write(f, track, sr, format="WAV", subtype="FLOAT")
    report = {"model": model, "weights": PINS[model][2], "runtime": RUNTIME, "model_rate": rate,
              "strategy": "speech" if speech else "dnr-overlap",
              "samples": len(source), "rate": sr, "channels": source.shape[1],
              "residual_rms": float(np.sqrt(np.mean(residual**2)))}
    with (stage/"model.json").open("x") as f:
        json.dump(report, f, allow_nan=False)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), *sys.argv[4:])
