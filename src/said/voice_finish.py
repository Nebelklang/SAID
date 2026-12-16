"""SAID voice finishing for isolated dialogue. All transforms retain the input timeline."""
import base64
import hashlib
import math
from . import voice_lava, voice_moss

RATE = 48000
BANDS = (80, 250, 500, 1000, 2000, 4000, 6000, 9000, 12000, 16000)
SEED = 20261125


def _check(ok):
    if not ok:
        raise ValueError("voice_input")


def _convert(x, rate, target):
    from scipy.signal import resample_poly
    d = math.gcd(rate, target)
    return resample_poly(x, target // d, rate // d, axis=0) if rate != target else x


def _analysis(x, size=1024):
    from scipy.signal import stft
    hz, _, bins = stft(x, RATE, nperseg=size, noverlap=3*size//4)
    return hz, bins


def _invert(bins, n, size=1024):
    from scipy.signal import istft
    return istft(bins, RATE, nperseg=size, noverlap=3*size//4)[1][:n]


def _profile(hz, bins):
    import numpy as np
    power = np.square(np.abs(bins))
    bands = np.stack([power[(hz >= a) & (hz < b)].sum(axis=0) for a,b in zip(BANDS,BANDS[1:])])
    active = bands[:7].sum(axis=0)
    mask = active > max(1e-12, float(active.max())*.001)
    _check(mask.sum() >= 4)
    mean = bands[:,mask].mean(axis=1)
    return 10*np.log10(np.maximum(mean, 1e-15)/max(float(mean[2]+mean[3]),1e-15))


def _contour(hz, bins, shape):
    import numpy as np
    centres = np.sqrt(np.array(BANDS[:-1])*BANDS[1:])
    curve = np.interp(np.log2(np.maximum(1,hz)), np.log2(centres), shape)
    bins *= np.power(10., curve[:,None]/20)


def _condition(x, target, settings, report):
    """Treat high-band frication separately from voiced speech and quiet air."""
    import numpy as np
    from scipy.ndimage import gaussian_filter1d
    hz,z = _analysis(x)
    body = np.abs(z[(hz>=100)&(hz<3200)])**2
    energy = body.sum(axis=0)
    high = (hz>=4200)&(hz<14000)
    band = z[high]
    power = np.abs(band)**2
    air = power.sum(axis=0)
    total = energy + air
    relative = total / max(float(total.max()),1e-12)
    ratio = air/(total+1e-14)
    # Reject pitched/tonal high-frequency frames. Blend decorrelated noise with
    # the measured local envelope, never with an independent breath recording.
    flat = np.exp(np.mean(np.log(power+1e-15),axis=0))/(power.mean(axis=0)+1e-15)
    noise = np.clip((flat-.025)*8,0,1)
    # A continuously bright background is not a sequence of consonants.
    # Require excess high-band energy relative to this speaker's baseline.
    active=ratio[relative>.001]
    baseline=max(.26,float(np.percentile(active,30))+.10) if len(active) else .26
    sib = noise*np.clip((ratio-baseline)*2,0,1)*(relative>.001)
    breath = noise*(relative>.00003)*(relative<.003)*(ratio>.08)*(ratio<.65)
    amount = gaussian_filter1d(.20*sib+.10*breath,1.1) * (relative>.00003)
    report.update(sibilant_frames=int((sib>.1).sum()), breath_frames=int((breath>.1).sum()))
    rng = np.random.default_rng(SEED)
    phase = rng.uniform(-np.pi,np.pi,power.shape).astype('f')
    diffuse = np.sqrt(gaussian_filter1d(power,2,axis=0))*np.exp(1j*phase)
    band = ((1-amount)*band + amount*diffuse)/np.hypot(1-amount,amount)
    release = np.exp(-256/(RATE*.032))
    from scipy.signal import lfilter
    envelope = np.maximum(sib,lfilter([1-release],[1,-release],sib))
    z[high] = band * 10**(-3*np.clip(envelope,0,1)/20)
    if target is not None:
        delta = np.clip(target-_profile(hz,z),-3,3)*.20
        _contour(hz,z,delta)
        report["pre_match_db"] = delta.astype(float).round(4).tolist()
    if settings["adaptive"]:
        # Track the harmonic spacing of voiced frames. Reduce narrow peaks
        # only above the fundamental, without moving their frequencies.
        pitch_hz = (hz>=90)&(hz<=380)
        f0 = hz[pitch_hz][np.abs(z[pitch_hz]).argmax(axis=0)]
        voiced = (relative>.003)&(ratio<.1)&(body.max(axis=0)>.12*energy)
        env = gaussian_filter1d(np.abs(z),3,axis=0)
        peaks = np.clip(np.abs(z)/(env+1e-8)-1.5,0,1)
        z *= 1-.08*peaks*voiced*(hz[:,None]>2*f0)*(hz[:,None]<5000)
        report["adaptive_frames"] = int(voiced.sum())
    y = _invert(z,len(x))
    if settings["texture"]:
        # Oversampled soft saturation on the speech body only.
        from scipy.signal import butter,sosfiltfilt
        core = sosfiltfilt(butter(2,[120,3600],fs=RATE,btype='bandpass',output='sos'),y)
        up = _convert(core,RATE,2*RATE)
        scale = max(float(np.max(np.abs(up))),1e-6)
        y += .06*(_convert(scale*np.tanh(1.6*up/scale)/1.6,2*RATE,RATE)-core)
    return y.astype('f')


def _edge(x):
    """Only restore a steep, persistent cutoff. No trigger on normal roll-off."""
    import numpy as np
    from scipy.ndimage import median_filter
    hz,z = _analysis(x,4096)
    db = median_filter(10*np.log10(np.mean(abs(z)**2,axis=1)+1e-22),5)
    sums=np.r_[0,np.cumsum(db.astype(float))]
    candidates=hz[(hz>=6400)&(hz<=18000)]
    def mean(a,b):
        i,j=(np.searchsorted(hz,candidates+offset) for offset in (a,b))
        return (sums[j]-sums[i])/(j-i)
    lower=mean(-600,-100)
    drop=lower-mean(100,600)
    ok=(drop>=20)&(lower-mean(100,4000)>=25)&(lower>db.max()-76)
    if not ok.any():
        return None
    edge = candidates[np.argmax(np.where(ok,drop,-np.inf))]
    # A resampler can spread the transition over more than a kHz.
    # Start near the shoulder, not at the last deep stop-band notch.
    shoulder = np.median(db[(hz>=edge-2100)&(hz<edge-1500)])
    kept = hz[(hz>edge-1750)&(hz<=edge)&(db>=shoulder-4)]
    return max(6200,round(float(kept[-1]) if len(kept) else float(edge-400)))


def _restore_highs(y, edge, model, report):
    import numpy as np
    from scipy.ndimage import uniform_filter,uniform_filter1d
    from scipy.signal import fftconvolve,firwin
    report["restoration"]="full_band"
    if edge is None:
        return y
    scale=.5/max(1e-7,float(np.max(abs(y))))
    if model=="lava":
        generated=voice_lava.predict(y*scale)/scale
        report.update(weights=voice_lava.WEIGHTS,restoration="LavaSR-v2")
    else:
        generated=voice_moss.restore(y*scale)/scale
        report.update(weights=voice_moss.WEIGHTS,restoration="MossFormer2_SR_48K")
    hz,z=_analysis(y,2048)
    _,new=_analysis(generated,2048)
    power=abs(z)**2
    energy=power.sum(axis=0)
    gate=np.clip((10*np.log10((energy+1e-20)/(np.percentile(energy,95)+1e-20))+50)/10,0,1)
    if model=="lava":
        # Calibrate the three voicing classes separately. Never replace
        # low-frequency phase with the phase predicted by a vocoder.
        low=power[(hz>=80)&(hz<1000)].sum(axis=0)
        high=power[(hz>=4000)&(hz<edge)].sum(axis=0)
        classes=np.where(low>=10*high,0,np.where(low<=high,2,1))
        curves=np.stack([np.interp(hz,[8000,12500,16000,20000],[0,*g])
                         for g in ((11.3,8.5,6.8),(8.5,6.4,4.8),(9,6.5,4.8))])
        new*=10**(uniform_filter1d(curves[classes].T,5,axis=1)/20)
    # Estimate only the missing power. Bound injected energy per time bin.
    predicted=abs(new)**2
    ratio=np.sqrt(np.clip(1-power/(predicted+1e-20),0,1))
    add=new*uniform_filter(ratio,size=(5,3))*gate
    add[(hz<edge-500)|(hz>=20000)]=0
    limit=.16*np.sqrt(energy)
    safe=np.minimum(1,limit/np.maximum(np.linalg.norm(add,axis=0),1e-12))
    extra=_invert(add*safe,len(y),2048)
    taps=firwin(1023,[edge,19800],fs=RATE,pass_zero=False,window=("kaiser",10))
    extra=fftconvolve(extra,taps,mode="same")
    fade=np.linspace(0,1,480)
    extra[:480]*=fade
    extra[-480:]*=fade[::-1]
    report.update(crossover_hz=edge,limited_frames=int((safe<1).sum()))
    return (y+extra).astype("f")


def _cleanup(x,report):
    """Remove rumble and attenuate sustained spectral spikes conservatively."""
    from scipy.signal import butter,sosfiltfilt
    from scipy.ndimage import gaussian_filter1d
    import numpy as np
    x=sosfiltfilt(butter(2,55,fs=RATE,btype="highpass",output="sos"),x).astype("f")
    hz,z=_analysis(x)
    body=abs(z)**2
    bass=body[hz<150].sum(axis=0)
    voice=body[(hz>=150)&(hz<1800)].sum(axis=0)
    plosives=np.clip((bass/(voice+1e-12)-1)/3,0,1)
    z[hz<150]*=1-.1*plosives
    profile=np.sqrt(body.mean(axis=1))
    mud=profile[(hz>=200)&(hz<400)].mean()/max(profile[(hz>=400)&(hz<800)].mean(),1e-8)
    z*=1-.1*np.clip((mud-2)/4,0,1)*np.exp(-.5*((hz-310)/110)**2)[:,None]
    peaks=profile/(gaussian_filter1d(profile,3)+1e-12)
    strength=np.clip((peaks-2)/2,0,1)*(hz>=3800)
    z*=1-.10*strength[:,None]
    report.update(highpass_hz=55,plosive_frames=int((plosives>.1).sum()),resonance_bins=int((strength>0).sum()))
    return _invert(z,len(x))


def _space(x, channels):
    import numpy as np
    from scipy.signal import butter, sosfilt, fftconvolve, lfilter
    from scipy.ndimage import uniform_filter1d, maximum_filter1d
    rng = np.random.default_rng(SEED)
    t = np.arange(2400)
    shape = np.exp(-7*t/2400)*np.clip((2399-t)/480,0,1)*(t>=96)
    filt = butter(2,[250,7000],fs=RATE,btype='bandpass',output='sos')
    reflected = []
    for _ in range(channels):
        ir = sosfilt(filt,rng.standard_normal(len(t))*shape)
        ir /= max(np.max(np.abs(np.fft.rfft(ir,65536))),1e-12)
        reflected.append(fftconvolve(x,ir)[:len(x)])
    wet = np.stack(reflected,axis=1)
    wet *= min(8.,np.sqrt(np.mean(x*x)/max(np.mean(wet*wet),1e-15))*10**(-18/20))
    level = 10*np.log10(np.maximum(1e-15,uniform_filter1d(x.astype('d')**2,384,origin=191,mode='constant')))
    weight = np.clip((level-max(-65,np.percentile(level,95)-30))/9,0,1)
    held = maximum_filter1d(weight,576,origin=287,mode='constant')
    a = math.exp(-1/384)
    return wet*lfilter([1-a],[1,-a],held)[:,None]


def _signal(samples, rate):
    import numpy as np
    x = np.asarray(samples,dtype='f')
    _check(type(rate) is int and 8000 <= rate <= 192000 and x.ndim==2 and x.shape[1] in (1,2)
           and rate/10 <= len(x) <= rate*60 and np.isfinite(x).all() and np.max(np.abs(x))<=8)
    mid = x.mean(axis=1)
    _check(np.max(abs(mid))>1e-5 and np.mean(mid**2)>.05*np.mean(x*x))
    return x, _convert(mid,rate,RATE)


def render(samples, rate, *, reference=None, reference_rate=None, room=True, moss=False,
           adaptive=False, texture=False, lava=False, input_rate=None):
    """Float arrays are frames by channels. A reference supplies statistics only."""
    import numpy as np
    settings = dict(room=room,moss=moss,lava=lava,adaptive=adaptive,texture=texture)
    _check(not (moss and lava))
    _check(all(type(v) is bool for v in settings.values()))
    x,mid = _signal(samples,rate)
    report = dict(profile="said-voice-v1",settings=settings,seed=SEED,processing_hz=RATE,
                  reference_eq=.65 if reference is not None else 0.,sss=.20,
                  source_sha256=hashlib.sha256(x.astype('<f4').tobytes()).hexdigest())
    target = None
    if reference is not None:
        ref, ref_mid = _signal(reference,reference_rate)
        if reference_rate<24000:
            raise ValueError("voice_reference")
        target = _profile(*_analysis(ref_mid))
        report.update(reference_sha256=hashlib.sha256(ref.astype('<f4').tobytes()).hexdigest(),
                      reference_hz=reference_rate)
    # A browser may have already upsampled the WAV using a linear
    # interpolator. Its mirrored band is not original high-frequency speech.
    input_rate = rate if input_rate is None else input_rate
    _check(type(input_rate) is int and 8000 <= input_rate <= 192000)
    report["input_rate"]=input_rate
    ceiling = min(rate,input_rate)
    if ceiling < 40000:
        from scipy.signal import firwin,fftconvolve
        taps=firwin(511,ceiling*.49,fs=RATE,window=("kaiser",9))
        mid=fftconvolve(mid,taps.astype('f'),mode="same")
    edge = None
    if (moss or lava) and rate>16000:
        edge=_edge(mid)
        if ceiling<rate and ceiling<40000:
            edge=min(edge or 20000, max(6200,round(ceiling*.49)))
    if edge is not None and edge+600>=rate/2:
        edge=None
    y = _condition(_cleanup(mid,report),target,settings,report)
    if moss or lava:
        y = _restore_highs(y,edge,"lava" if lava else "moss",report)
    if target is not None:
        hz,z = _analysis(y)
        correction = np.clip(.75*(target-_profile(hz,z)),-4.5,3)*.65
        _contour(hz,z,correction)
        report["eq_db"] = correction.astype(float).round(4).tolist()
        y = _invert(z,len(mid))
    y = y.astype('d')
    y *= np.sqrt(np.mean(mid.astype('d')**2)/max(np.mean(y*y),1e-15))
    # Preserve the input side signal and native export grid.
    output = np.repeat(y[:,None],x.shape[1],axis=1)
    if room:
        output += _space(y,x.shape[1])
        report.update(room_ms=50,predelay_ms=2,release_ms=8,wet_db=-18)
    output = _convert(output,RATE,rate)[:len(x)] + (x-x.mean(axis=1,keepdims=True))
    _check(output.shape==x.shape and np.isfinite(output).all() and np.max(abs(output))>1e-7)
    # Linked gain. Never use a louder preview to imply an improvement.
    from scipy.signal import resample_poly
    peak=max(float(np.max(abs(resample_poly(c,4,1)))) for c in output.T)
    gain = min(.98/max(peak,np.max(abs(output))),np.sqrt(np.mean(x.astype('d')**2)/np.mean(output**2)))
    report["true_peak_4x"]=float(peak*gain)
    output = (output*gain).astype('<f4')
    report.update(gain=float(gain),peak=float(np.max(abs(output))),frames=len(x),rate=rate,
                  channels=x.shape[1],output_sha256=hashlib.sha256(output.tobytes()).hexdigest())
    return output,report


def _unpack(data):
    import numpy as np
    _check(isinstance(data,dict) and set(data)=={"audio","channels","rate"}
           and type(data["channels"]) is int and data["channels"] in (1,2)
           and isinstance(data["audio"],str))
    raw = base64.b64decode(data["audio"],validate=True)
    return np.frombuffer(raw,'<f4').reshape(-1,data["channels"]),data["rate"]


# A model in a plan is not evidence that a particular WAV was synthesized.
FINAL_ENGINES = frozenset(("tts","drama3","fish-drama3-native","reverb-tts","omnivoice",
                           "voxcpm","dots","rvc","seedvc","seed-vc","voice-conversion"))


def origin(raw):
    """Classify a completed single-voice render, ignoring names and preferences."""
    from .core.wav_mark import read_wav
    _check(isinstance(raw,bytes) and raw[:4]==b"RIFF" and raw[8:12]==b"WAVE")
    offset=12
    while offset+8<=len(raw):
        size=int.from_bytes(raw[offset+4:offset+8],"little")
        if raw[offset:offset+4]==b"sAID":
            settings=read_wav(raw)["settings"]
            if "voice_finish" in settings or settings.get("studio"):
                return "finished",[]
            flow=settings["workflow"]
            if flow in ("episode","episode-preview","episode-dialogue","mix","scene","original","source","recording") or settings.get("effects"):
                return "protected",[]
            if settings.get("stage") in ("intermediate","pending") or settings.get("pending_conversion"):
                return "pending",[]
            models=[m for m in settings["models"] if m in FINAL_ENGINES]
            if flow in FINAL_ENGINES and flow not in models:
                models.append(flow)
            if models and (flow in FINAL_ENGINES or flow in ("voice-final","take","ai-voice")):
                return "ai",models
            return "unknown",[]
        offset+=8+size+(size&1)
    return "unknown",[]


def finish_project_take(raw, *, declared_ai=False, reference=None, room=True, output_rate=None):
    """Final isolated TTS/VC boundary. Return a new marked WAV, or the unchanged input."""
    import io
    from .core.wav_mark import mark_wav
    _check(type(declared_ai) is bool and type(room) is bool)
    kind,models=origin(raw)
    if kind!="ai" and not (kind=="unknown" and declared_ai):
        return raw,{"state":kind}
    import soundfile as sf
    def read(data):
        with sf.SoundFile(io.BytesIO(data)) as f:
            _check(f.format in ("WAV","WAVEX") and f.channels in (1,2) and 8000<=f.samplerate<=192000
                   and f.samplerate/10<=f.frames<=60*f.samplerate)
            return f.read(dtype="float32",always_2d=True),f.samplerate
    samples,rate=read(raw)
    ref,hz=read(reference) if reference is not None else (None,None)
    target=rate if output_rate is None else output_rate
    _check(target in (rate,48000))
    if target!=rate:
        samples=_convert(samples,rate,target)[:round(len(samples)*target/rate)]
    result,report=render(samples,target,reference=ref,reference_rate=hz,room=room,
                         input_rate=rate,lava=voice_lava.configured())
    report.update(automatic=True,input_file_sha256=hashlib.sha256(raw).hexdigest(),
                  origin="declared" if kind=="unknown" else "receipt")
    # Same deterministic float layout as the take editor, with no timestamp.
    import struct
    pcm=result.tobytes()
    channels=result.shape[1]
    header=struct.pack("<4sI4s4sIHHIIHHH4sII4sI",b"RIFF",50+len(pcm),b"WAVE",b"fmt ",18,
                       3,channels,target,target*channels*4,channels*4,32,0,b"fact",4,len(result),b"data",len(pcm))
    marked=mark_wav(header+pcm,{"workflow":"take","workflow_version":1,
        "sample_rate":target,"channels":result.shape[1],"voice_finish":report,
        "models":models+(["LavaSR-v2"] if "weights" in report else [])})
    return marked,{"state":"processed","report":report}


def file_action(data):
    _check(set(data)=={"action","wav","declared_ai"} and isinstance(data["wav"],str)
           and type(data["declared_ai"]) is bool)
    raw=base64.b64decode(data["wav"],validate=True)
    _check(len(raw)<=24*1024**2)
    if data["action"]=="voice_origin":
        state,models=origin(raw)
        return {"state":state,"models":models}
    audio,result=finish_project_take(raw,declared_ai=data["declared_ai"])
    if audio is not raw:
        result["wav"]=base64.b64encode(audio).decode("ascii")
    return result


def action(data):
    if data.get("action") in ("voice_origin","voice_take"):
        return file_action(data)
    if data=={"action":"voice_status"}:
        from importlib.util import find_spec
        return dict(moss=voice_moss.configured(),lava=voice_lava.configured(),audio=all(find_spec(i) for i in ("numpy","scipy")))
    _check(set(data)=={"action","voice","reference","options"} and data["action"]=="voice_finish"
           and isinstance(data["options"],dict) and set(data["options"])-{"lava","input_rate"}=={"room","adaptive","texture","moss"})
    voice,rate = _unpack(data["voice"])
    ref,hz = (None,None) if data["reference"] is None else _unpack(data["reference"])
    result,report = render(voice,rate,reference=ref,reference_rate=hz,**data["options"])
    return dict(audio=base64.b64encode(result.tobytes()).decode("ascii"),report=report)
