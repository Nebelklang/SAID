"""Source-guided rendering of isolated, aligned speech. No audio from the reference is mixed in."""
import base64
import hashlib

from .voice_finish import _check, _convert, _unpack
from .review.audio import _wave_parts, pcm_wav
from .core.wav_mark import mark_wav


def _read(encoded):
    import numpy as np
    _check(isinstance(encoded,str))
    raw=base64.b64decode(encoded,validate=True)
    tag,ch,hz,bits,mask,data=_wave_parts(memoryview(raw),strict=True)
    _check(16000<=hz<=96000 and ch in (1,2,6,8) and hz//5<=len(data)//(ch*(bits//8))<=hz*60)
    if ch<=2 and not mask:
        mask=4 if ch==1 else 3
    if mask not in {1:(4,),2:(3,),6:(63,1551),8:(1599,)}[ch]:
        raise ValueError("scene_layout")
    if tag==1 and bits==24:
        b=np.frombuffer(data,'u1').reshape(-1,3).astype('i4')
        x=((b[:,0]<<8)|(b[:,1]<<16)|(b[:,2]<<24)).astype('f')/2147483648.
    elif tag==1 and bits in (16,32):
        x=np.frombuffer(data,'<i'+str(bits//8)).astype('f')/float(1<<(bits-1))
    elif tag==3 and bits==32:
        x=np.frombuffer(data,'<f4')
    else:
        raise ValueError("scene_layout")
    _check(np.isfinite(x).all() and np.max(abs(x))<=4)
    return x.reshape(-1,ch),hz,mask,hashlib.sha256(raw).hexdigest()


def _pan(x,hz):
    """Measure a common waveform, rejecting uncorrelated channels and short outliers."""
    import numpy as np
    from scipy.ndimage import median_filter,uniform_filter1d
    n,ch=x.shape
    hop=round(.02*hz)
    blocks=x[:n//hop*hop].reshape(-1,hop,ch)
    power=np.mean(blocks**2,axis=1)
    if ch>2:
        power[:,3]=0
    total=power.sum(axis=1)
    live=total>max(1e-10,float(total.max())*.001)
    if live.sum()<6:
        raise ValueError("scene_unclear")
    strongest=blocks[np.arange(len(blocks)),:,power.argmax(axis=1)]
    cross=np.mean(blocks*strongest[:,:,None],axis=1)
    corr=cross/np.maximum(np.sqrt(power*power.max(axis=1,keepdims=True)),1e-15)
    coherent=((power*(corr>.93)).sum(axis=1)>.987*total)
    keep=live & coherent
    if keep.sum()<.84*live.sum():
        raise ValueError("scene_unclear")
    gains=np.sqrt(power/np.maximum(total[:,None],1e-16))
    gains[power<total[:,None]*.001]=0
    times=np.flatnonzero(keep)
    points=median_filter(gains[keep],size=(3,1),mode="nearest")
    # Ignore tiny fluctuations. Never extrapolate movement through a long pause.
    movement=float(np.ptp(points,axis=0).max())
    if movement<.055:
        points[:]=np.median(points,axis=0)
    curve=np.zeros((n,ch),dtype='f')
    grid=np.arange(n)
    centers=times*hop+hop//2
    for i in range(ch):
        lane=np.interp(grid,centers,points[:,i])
        for gap in np.flatnonzero(np.diff(times)>5):
            lane[centers[gap]:centers[gap+1]-hop]=points[gap,i]
        curve[:,i]=uniform_filter1d(lane,hop,mode='nearest')
    curve/=np.maximum(np.linalg.norm(curve,axis=1,keepdims=True),1e-7)
    return curve,dict(active=int(live.sum()),confirmed=int(keep.sum()),moving=movement>=.055,
                      step_ms=20,positions=points[::max(1,(len(points)+31)//32)].round(3).tolist(),
                      position_frames=centers[::max(1,(len(points)+31)//32)].tolist())


def _power(x):
    import numpy as np
    return float(np.mean(x.astype('d')**2))


def _delay_track(x,y,z,hz):
    """A moving reflection must also predict the unused half of each window."""
    import numpy as np
    from scipy.signal import correlate
    hop=round(.024*hz)
    limit=round(.038*hz)
    dx=np.diff(x,prepend=0)
    dy=np.diff(y,prepend=0)
    floor=_power(dx)*.05
    track=[]
    count=0
    for start in range(limit,len(x)-hop,hop):
        mid=start+hop//2
        stop=start+hop
        a=dx[start:mid]
        if _power(a)<max(floor,1e-12):
            continue
        count+=1
        b=dy[start:mid]
        gain=a@b/(a@a)
        if not .1<gain<5:
            continue
        residual=b/gain-a
        scores=correlate(dx[start-limit:mid],residual,'valid',method='fft')[::-1]
        lag=int(np.argmax(abs(scores[3:])))+3
        delayed=dx[start-lag:mid-lag]
        weight=scores[lag]/max(delayed@delayed,1e-12)
        if not .04<abs(weight)<.56:
            continue
        test=dy[mid:stop]/gain-dx[mid:stop]
        check=dx[mid-lag:stop-lag]*weight
        if _power(test)>1e-12 and _power(test-check)<.56*_power(test):
            track.append((mid,lag,weight))
    if len(track)<8 or len(track)<count*.65:
        return None
    t,d,w=np.array(track).T
    if np.ptp(d)<3 or np.max(np.abs(np.diff(d)/np.diff(t)))>.012 or np.min(w)*np.max(w)<=0:
        return None
    grid=np.arange(len(z))
    delay=np.interp(grid,t,d)
    return z+np.interp(grid,t,w)*np.interp(grid-delay,grid,z,left=0),dict(
        effect="moving_delay",min_ms=float(min(d)*1000/hz),max_ms=float(max(d)*1000/hz),checks=len(t))


def _drive(x,y,z):
    """Only copy a stable symmetric saturation when both halves beat a linear fit."""
    import numpy as np
    level=np.sqrt(_power(x))
    if level<1e-5:
        return None
    best=[]
    for a,b in zip(np.array_split(x,2),np.array_split(y,2)):
        if _power(a)<1e-8:
            return None
        baseline=_power(b-a*((a@b)/(a@a)))
        if baseline<.002*_power(b):
            return None
        trials=[]
        for drive in (.2,.35,.5,.75,1.,1.5,2.):
            pred=np.tanh(a*(drive/level))
            gain=(pred@b)/(pred@pred)
            trials.append((_power(b-gain*pred),drive,gain))
        error,shape,gain=min(trials)
        if error>.06*baseline or gain<=0:
            return None
        best.append((shape,gain))
    if best[0][0]!=best[1][0] or abs(best[0][1]/best[1][1]-1)>.05:
        return None
    factor=best[0][0]/np.sqrt(_power(z))
    return np.tanh(z*factor)/factor,dict(effect="saturation",drive=best[0][0],checks=2)


def _distance(x,y,z,hz):
    """Track slow relative level changes only with an aligned, dry recording."""
    import numpy as np
    hop=round(hz*.04)
    n=len(x)//hop*hop
    a=x[:n].reshape(-1,hop)
    b=y[:n].reshape(-1,hop)
    energy=np.sum(a*a,axis=1)
    live=energy>max(float(energy.max())*.002,1e-10)
    if live.sum()<12:
        return None
    gains=np.sum(a*b,axis=1)/np.maximum(energy,1e-15)
    residual=np.sum((b-gains[:,None]*a)**2,axis=1)
    ok=live & (residual<.002*np.sum(b*b,axis=1)) & (gains>0)
    if ok.sum()<.95*live.sum():
        return None
    t=np.flatnonzero(ok)
    db=20*np.log10(gains[ok])
    if not 2<np.ptp(db)<16 or np.max(abs(np.diff(db)/np.diff(t)))>1.1:
        return None
    contour=np.interp(np.arange(len(z)),t*hop+hop//2,db-np.median(db))
    return z*10**(contour/20),dict(effect="distance",range_db=round(float(np.ptp(db)),2),checks=len(t))


def _transfer(x,y,z,hz,allow_filter):
    """Learn a linear response twice. Require each estimate to predict the opposite half."""
    import numpy as np
    from scipy.signal import fftconvolve
    from scipy.fft import rfft,irfft,next_fast_len
    def skip(reason):
        return z,dict(effect="none",reason=reason)
    if len(x)<hz or _power(x)<1e-10:
        return skip("short")
    if allow_filter:
        model=_drive(x,y,z)
        if model:
            return model
    level=_distance(x,y,z,hz)
    if level:
        return level
    halves=np.array_split(np.column_stack((x,y)).astype('d'),2)
    responses=[]
    length=min(hz//3,len(halves[0])//3)
    pre=round(.003*hz)
    for pair in halves:
        a,b=pair.T
        if min(_power(a),_power(b))<1e-10:
            return skip("silent")
        n=next_fast_len(2*len(a))
        u,v=rfft(a,n),rfft(b,n)
        p=abs(u)**2
        # Regularize toward a direct path where speech has no excitation.
        direct=(a@b)/(a@a)
        if not .04<direct<12:
            return skip("alignment")
        if _power(b/direct-a)<1e-6*_power(a):
            return skip("dry")
        ridge=max(1e-14,p.mean()*.002)
        h=irfft((v*u.conj()+ridge*direct)/(p+ridge),n)
        h=np.r_[h[-pre:],h[:length]]
        h[-length//5:]*=np.linspace(1,0,len(h[-length//5:]))
        responses.append((h,direct))
    for (h,g),pair in zip(responses,halves[::-1]):
        a,b=pair.T
        pred=fftconvolve(a,h)[pre:pre+len(a)]
        sl=slice(length,-pre)
        if _power((pred-b)[sl])>.30*_power((g*a-b)[sl]):
            moving=_delay_track(x,y,z,hz)
            return moving or skip("unstable")
    h=(responses[0][0]/responses[0][1]+responses[1][0]/responses[1][1])*.5
    split=pre+round(.001*hz)
    tail=h[split:]
    early=h[:split].copy()
    early[pre]-=1
    filtered=float(early@early)>.008
    if filtered and not allow_filter:
        return skip("filter")
    if not filtered:
        h[:split]=0
        h[pre]=1
    energy=float(tail@tail)
    if energy>.6 or (not filtered and energy<.0005):
        return skip("strength")
    peak=int(np.argmax(abs(tail)))
    mode="filter" if filtered else ("echo" if tail[peak]**2>energy*.45 else "room")
    return fftconvolve(z,h)[pre:pre+len(z)],dict(effect=mode,reflection_ms=round((peak+split-pre)*1000/hz,2),
        tail_energy=round(energy,6),checks=2)


def _brightness(x,hz):
    import numpy as np
    from scipy.signal import welch
    f,p=welch(x,hz,nperseg=2048)
    return 10*np.log10((p[(f>=3500)&(f<=7500)].sum()+1e-18)/(p[(f>=300)&(f<=3000)].sum()+1e-18))


def action(data, *, separate=None):
    import numpy as np
    from scipy.signal import resample_poly
    mode=data.get("scene_mode","pair")
    _check(mode in ("pair","mix","stem") and (mode=="pair" or (data["dry"] is None and not data["filter"])))
    _check(set(data)-{"scene_mode"}=={"action","voice","source","dry","filter","finish"} and type(data["filter"]) is bool)
    target,rate=_unpack(data["voice"])
    _check(type(rate) is int and 16000<=rate<=96000 and rate//5<=len(target)<=60*rate
           and np.isfinite(target).all() and np.max(abs(target))<=4)
    if target.shape[1]==2 and _power(target[:,0]-target[:,1])>1e-5*_power(target):
        raise ValueError("scene_stereo")
    x,hz,mask,pin=_read(data["source"])
    if abs(len(x)*rate-len(target)*hz)>max(rate,hz):
        raise ValueError("scene_grid")
    if len(target)*x.shape[1]>12000000:
        raise ValueError("scene_size")
    evidence=None
    if mode=="mix":
        if separate is None:
            raise ValueError("scene_model")
        voice,evidence=separate(x,hz)
        if _power(voice)<max(_power(x)*.002,1e-10):
            raise ValueError("scene_unclear")
        x=voice
    curve,metrics=_pan(x,hz)
    z=target.mean(axis=1)
    _check(_power(z)>1e-10)
    effects={"effect":"none","reason":"no_pair"}
    dry_pin=None
    if data["dry"] is not None:
        dry,sr,_,dry_pin=_read(data["dry"])
        if sr!=hz or dry.shape!=(len(x),1):
            raise ValueError("scene_grid")
        wet=(curve*x).sum(axis=1)
        converted=_convert(z,rate,hz)[:len(x)]
        shaped,effects=_transfer(dry[:,0],wet,converted,hz,data["filter"])
        if effects["effect"]!="none":
            change=float(_brightness(shaped,hz)-_brightness(converted,hz))
            if not np.isfinite(change) or change>4 or change<(-16 if data["filter"] else -.75):
                effects={"effect":"none","reason":"tone"}
            else:
                effects["treble_change_db"]=round(change,3)
                # Keep the original target samples in the direct path.
                diff=_convert(shaped-converted,hz,rate)
                z=z.copy()
                count=min(len(diff),len(z))
                z[:count]+=diff[:count]
    elif mode in ("mix","stem"):
        from .voice_room import estimate
        z,effects=estimate((curve*x).sum(axis=1),hz,z,rate)
    if rate!=hz or len(x)!=len(z):
        pos=np.arange(len(z))*hz/rate
        curve=np.column_stack([np.interp(pos,np.arange(len(x)),g) for g in curve.T]).astype('f')
        curve/=np.maximum(np.linalg.norm(curve,axis=1,keepdims=True),1e-7)
    out=curve*z[:,None]
    peak=max(float(np.max(abs(resample_poly(c,4,1)))) for c in out.T)
    scale=min(.98/max(peak,1e-10),np.sqrt(_power(target)/max(_power(z),1e-16)))
    out=(out*scale).astype('<f4')
    _check(np.isfinite(out).all())
    pcm=out.tobytes()
    identity=dict(sample_rate=rate,channels=len(out.T),frames=len(out),channel_mask=mask)
    settings=dict(**identity,workflow="scene",workflow_version=1,models=[],source_sha256=pin,
        dry_sha256=dry_pin,voice_sha256=hashlib.sha256(target.tobytes()).hexdigest(),
        pan=metrics,effects=effects,filter_allowed=data["filter"],gain=float(scale))
    if evidence:
        settings["separation"]=evidence
        settings["models"].append(evidence["engine"])
    if data["finish"] is not None:
        _check(isinstance(data["finish"],dict))
        settings["voice_finish"]=data["finish"]
    wav=mark_wav(pcm_wav(identity,pcm),settings)
    return dict(wav=base64.b64encode(wav).decode("ascii"),report=settings)
