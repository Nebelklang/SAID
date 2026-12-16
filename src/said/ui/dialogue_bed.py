"""Preserve original PCM outside detected dialogue. Render a separate working bed."""
import hashlib
import json
import math
import os
import shutil
import uuid
from pathlib import Path

from ..core.jobs import rename_exclusive
from ..core.pack_catalog import plain_path
from ..core.provenance import hash_file
from ..game.mdx_worker import _header

VERSION=1


def available():
    from importlib.util import find_spec
    return all(find_spec(k) for k in ("numpy","scipy","soundfile","faster_whisper","onnxruntime"))


def regions(audio,rate):
    """Speech decisions have no outside padding. Fades are inside their bounds."""
    import numpy as np
    from faster_whisper.vad import get_speech_timestamps,VadOptions
    from scipy.signal import resample_poly
    factor=math.gcd(16000,rate)
    x=resample_poly(audio,16000//factor,rate//factor)
    rules=VadOptions(threshold=.65,min_speech_duration_ms=140,min_silence_duration_ms=96,
                     speech_pad_ms=0)
    return [(round(t["start"]*rate/16000),min(len(audio),round(t["end"]*rate/16000)))
            for t in get_speech_timestamps(np.ascontiguousarray(x,dtype="float32"),rules)]


def protect(original,voice,ranges,rate,lfe=-1):
    """Do not normalize or re-encode samples outside the speech mask."""
    import numpy as np
    if original.shape!=voice.shape or not np.isfinite(voice).all():
        raise ValueError("Invalid stem")
    out=original.copy()
    last=0
    for start,end in ranges:
        if not last<=start<end<=len(original):
            raise ValueError("Unordered speech ranges")
        last=end
        size=end-start
        fade=min(round(rate*.012),size//2)
        if fade<3:
            continue
        gain=np.ones(size,dtype="float32")
        gain[:fade]=.5-.5*np.cos(np.linspace(0,np.pi,fade))
        gain[-fade:]=gain[:fade][::-1]
        # Never subtract a hallucinated voice across a quiet break inside a VAD span.
        from scipy.ndimage import maximum_filter1d
        energy=np.max(abs(voice[start:end]),axis=1)
        level=maximum_filter1d(energy,max(1,round(rate*.006)))
        audible=level>max(.0001,float(energy.max())*.002)
        if not audible.all():
            from scipy.ndimage import distance_transform_edt
            gain*=np.sin(np.minimum(1,distance_transform_edt(audible)/fade)*np.pi/2)**2
        live=gain>0
        out[start:end][live]-=voice[start:end][live]*gain[live,None]
    if lfe>=0:
        out[:,lfe]=original[:,lfe]
    return out


def _spans(source,frames,rate,channels,lfe,progress):
    import numpy as np
    import soundfile as sf
    block=30*rate
    spans=[]
    with sf.SoundFile(source) as stream:
        if (len(stream),stream.samplerate,stream.channels)!=(frames,rate,channels):
            raise ValueError("Wrong length")
        for first in range(0,frames,block):
            last=min(frames,first+block)
            offset=max(0,first-rate)
            stream.seek(offset)
            y=stream.read(min(frames,last+rate)-offset,dtype="float32",always_2d=True)
            if lfe>=0:
                y[:,lfe]=0
            signal=y.mean(axis=1)
            if np.mean(signal**2)<.05*np.mean(y**2):
                signal=y[:,np.argmax(np.mean(y**2,axis=0))]
            if len(signal)>=rate//5 and np.max(abs(signal))>1.e-4:
                for a,b in regions(signal,rate):
                    a,b=max(a+offset,first),min(b+offset,last)
                    if b<=a:
                        continue
                    if spans and a==spans[-1][1]:
                        spans[-1][1]=b
                    else:
                        spans.append([a,b])
            progress((last,frames*2))
    return spans


def render(folder,frames,rate,channels,lfe,progress):
    import numpy as np
    from importlib.metadata import version
    from ..review.files import read_stable_bytes
    identity=dict(version=VERSION,worker=hash_file(__file__),detector=version("faster-whisper"),
                  receipt=hash_file(folder/"receipt.json"),rate=rate,channels=channels,frames=frames)
    tag=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    final=folder.parent/("speech-"+tag)
    def summary(info):
        return dict(bed_folder=str(final),speech_count=len(info["spans"]),
                    speech_frames=sum(b-a for a,b in info["spans"]))
    if os.path.lexists(final):
        plain_path(final,directory=True)
        record=read_stable_bytes(final/"speech.json",limit=32*1024**2)
        info=json.loads(record)
        plain_path(final/"3.wav")
        if (read_stable_bytes(final/"speech.sha256",limit=64)!=hashlib.sha256(record).hexdigest().encode()
                or info["identity"]!=identity or hash_file(final/"3.wav")!=info["sha256"]):
            raise ValueError("Speech bed changed")
        return summary(info)
    stride=channels*4
    if shutil.disk_usage(folder).free<frames*stride+64*1024**2:
        raise OSError(28,"Not enough space for speech bed")
    stage=folder.parent/("speech-"+uuid.uuid4().hex+".pending")
    original,voice=folder/"0.wav",folder/"1.wav"
    for path in (original,voice):
        plain_path(path)
    header=_header(original,frames*stride)
    spans=_spans(voice,frames,rate,channels,lfe,progress)
    stage.mkdir(mode=0o700)
    try:
        # Extend each read over fades. The central samples are written exactly once.
        pad=rate//20
        step=rate*10
        idx=0
        with original.open("rb") as a,voice.open("rb") as b,(stage/"3.wav").open("xb") as out:
            out.write(header)
            for start in range(0,frames,step):
                stop=min(frames,start+step)
                offset=max(0,start-pad)
                end=min(frames,stop+pad)
                while idx<len(spans) and spans[idx][1]<=offset:
                    idx+=1
                local=[]
                for k in range(idx,len(spans)):
                    lo,hi=spans[k]
                    if lo>=end:
                        break
                    local.append((max(lo-offset,0),min(hi,end)-offset))
                def read(f):
                    f.seek(len(header)+offset*stride)
                    return np.frombuffer(f.read((end-offset)*stride),"<f4").reshape(end-offset,channels)
                y=protect(read(a),read(b),local,rate,lfe)
                out.write(y[start-offset:stop-offset].tobytes())
                progress((frames+stop,2*frames))
            out.flush()
            os.fsync(out.fileno())
        source=json.loads((folder/"receipt.json").read_bytes())["tracks"]
        if any(hash_file(path)!=source[path.name]["file_sha256"] for path in (original,voice)):
            raise ValueError("Input changed")
        info=dict(identity=identity,spans=spans,fade_ms=12,review_required=True,sha256=hash_file(stage/"3.wav"))
        record=json.dumps(info,allow_nan=False).encode()
        (stage/"speech.json").write_bytes(record)
        (stage/"speech.sha256").write_text(hashlib.sha256(record).hexdigest(),encoding="ascii")
        rename_exclusive(stage,final)
        return summary(info)
    finally:
        if stage.exists():
            for name in ("3.wav","speech.json","speech.sha256"):
                (stage/name).unlink(missing_ok=True)
            stage.rmdir()
