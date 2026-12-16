"""LavaSR v2 CPU inference from a pinned, local pair of ONNX graphs."""
from functools import lru_cache
import hashlib
import os
from pathlib import Path

WEIGHTS = {
    "enhancer_backbone.onnx":"841e96d261dffdf1dc974f3d29e2cfcf1b16fd0b358749c1ace0bbfa1d4c8ddd",
    "enhancer_backbone.onnx.data":"a125a4ede7cfdd1073d906a3cadf2171a30be6a40f296ad28772e0ba258de8c5",
    "enhancer_spec_head.onnx":"f66fd164c55fd1b07e5cea5e687c71522b192f452691128fd7ae4e6b26dbc683",
    "enhancer_spec_head.onnx.data":"b855e309b027af9aa75285b97b345571b6bd695a30fde434d06c979d83885fd6",
}


def configured():
    from importlib.util import find_spec
    root = Path(os.environ.get("SAID_LAVASR_MODEL",""))
    return (root.is_absolute() and all((root/name).is_file() for name in WEIGHTS)
            and find_spec("onnxruntime") is not None)


@lru_cache(maxsize=1)
def _load(root, generation):
    import onnxruntime as rt
    for name,pin in WEIGHTS.items():
        with (root/name).open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=pin:
                raise ValueError("lava_model")
    opt=rt.SessionOptions()
    opt.intra_op_num_threads=min(4,os.cpu_count() or 1)
    opt.inter_op_num_threads=1
    return tuple(rt.InferenceSession(str(root/name),opt,providers=["CPUExecutionProvider"])
                 for name in WEIGHTS if name.endswith(".onnx"))


def _mel():
    import numpy as np
    # Slaney spacing and area normalization. The weights expect the training
    # grid at 44.1 kHz even though the decoded waveform is on a 48 kHz clock.
    edges=np.linspace(0,15+27*np.log(8)/np.log(6.4),82)
    hz=np.where(edges<=15,edges*(1000/15),1000*6.4**((edges-15)/27))
    f=np.fft.rfftfreq(2048,1/44100)
    slope=(f-hz[:-1,None])/np.diff(hz)[:,None]
    return (np.clip(np.minimum(slope[:-1],1-slope[1:]),0,1)*2/(hz[2:]-hz[:-2])[:,None]).astype("f")


def predict(x):
    import numpy as np
    from scipy import signal
    if not configured():
        raise ValueError("lava_model")
    root=Path(os.environ["SAID_LAVASR_MODEL"])
    try:
        version=tuple((s.st_ino,s.st_size,s.st_mtime_ns) for s in ((root/name).stat() for name in WEIGHTS))
        body,head=_load(root,version)
        low=signal.resample_poly(signal.resample_poly(x,1,3),3,1)[:len(x)]
        padded=np.pad(low,(768,768+(-len(x))%512),mode="reflect")
        window=signal.windows.hann(2048,sym=False).astype("f")
        frames=np.lib.stride_tricks.sliding_window_view(padded,2048)[::512]
        mag=np.abs(np.fft.rfft(frames*window)).astype("f")
        mel=np.log(np.maximum(_mel()@mag.T,1e-5))[None]
        features,=body.run(None,{"mel":mel})
        re,im=head.run(None,{"hidden":features})
        bins=re[0]+1j*im[0]
        frames=np.fft.irfft(bins.T)*window
        wave=np.zeros(len(padded))
        norm=np.zeros_like(wave)
        for i,chunk in enumerate(frames):
            segment=slice(i*512,i*512+2048)
            wave[segment]+=chunk
            norm[segment]+=window*window
        y=(wave[768:768+len(x)]/norm[768:768+len(x)]).astype("f")
        if len(y)!=len(x) or not np.isfinite(y).all() or not np.any(y):
            raise ValueError("lava_model")
        return y
    except Exception as exc:
        raise ValueError("lava_model") from exc
