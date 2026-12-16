"""Blind room estimates from isolated speech, with independent decay checks."""


def dereverb(x,rate):
    """Single-channel weighted prediction error. Keep early speech out of the predictors."""
    import numpy as np
    from scipy import signal
    size=round(.032*rate/4)*4
    hop=size//4
    _,_,spectra=signal.stft(x,rate,nperseg=size,noverlap=size-hop)
    dry=spectra.copy()
    # Limit the size of the delayed observation matrix even for long takes.
    taps=8
    for start in range(0,len(spectra),32):
        y=spectra[start:start+32].astype('complex128')
        hist=np.lib.stride_tricks.sliding_window_view(
            np.pad(y,((0,0),(taps+2,0))),taps,axis=1)[:,:y.shape[1]]
        estimate=y
        floor=np.mean(abs(y)**2,axis=1,keepdims=True)*.001+1e-14
        for _ in range(3):
            weight=1/np.maximum(abs(estimate)**2,floor)
            adj=(hist.conj()*weight[:,:,None]).transpose(0,2,1)
            gram=adj@hist
            reg=np.trace(gram,axis1=-2,axis2=-1).real*.0001+1e-7
            coeff=np.linalg.solve(gram+reg[:,None,None]*np.eye(taps),adj@y[:,:,None])
            estimate=y-(hist@coeff)[:,:,0]
        dry[start:start+32]=estimate
    return signal.istft(dry,rate,nperseg=size,noverlap=size-hop)[1][:len(x)]


def _decays(x,rate):
    # Independent broadband decay and two separated speech bands. A pause alone
    # or a single prolonged vowel is not evidence for a room.
    import numpy as np
    from scipy import signal
    hop=round(rate*.01)
    def energy(a):
        return 10*np.log10(1e-15+np.mean(a[:len(a)//hop*hop].reshape(-1,hop)**2,axis=1))
    levels=np.stack([energy(x)]+[energy(signal.sosfilt(signal.butter(
        3,band,fs=rate,btype="bandpass",output="sos"),x)) for band in ((350,1400),(1900,5200))])
    grid=np.arange(14)-6.5
    i=0
    accepted=[]
    while i+14<=levels.shape[1]:
        span=levels[:,i:i+14]
        slopes=span@grid/(grid@grid)
        corr=slopes*np.std(grid)/np.maximum(span.std(axis=1),1e-8)
        if (span[0,0]>levels[0].max()-29 and np.all(corr<[-.91,-.80,-.80])
            and np.all(slopes<-.72) and np.all(slopes>-4) and np.ptp(slopes)<1.25
            and span[0,-1]>-90 and np.min(np.diff(span[0]))>-12):
            accepted.append((i,float(-.6/slopes[0])))
            i+=18
        else:
            i+=1
    return accepted


def _echo(y,z,rate):
    """Confirm a single broadband delay in three disjoint sections, away from pitch lags."""
    import numpy as np
    from .voice_scene import _brightness
    if len(y)<3*16000:
        return None
    peaks=[]
    for part in np.array_split(y,3):
        if np.mean(part**2)<1e-6:
            return None
        # Flatten the excitation spectrum in coarse bands, retaining narrow echo combs.
        from scipy.ndimage import uniform_filter1d
        n=2*len(part)
        power=abs(np.fft.rfft(part*np.hanning(len(part)),n))**2
        smooth=uniform_filter1d(power,max(11,round(100*n/16000)))
        white=power/np.maximum(smooth,1e-4*power.max())
        ac=np.fft.irfft(white,n)
        ac/=max(ac[0],1e-12)
        lag=640+np.argmax(abs(ac[640:3841]))
        peak=ac[lag]
        if not .11<abs(peak)<.43:
            return None
        others=abs(ac[640:3841]).copy()
        others[max(0,lag-643):lag-636]=0
        if abs(peak)<2.5*others.max():
            return None
        peaks.append((int(lag),float(peak)))
    delays,gains=zip(*peaks)
    if max(delays)-min(delays)>1 or np.ptp(gains)>.08:
        return None
    pos=round(float(np.median(delays))*rate/16000)
    out=z.copy()
    out[pos:]+=min(.14,max(-.14,float(np.median(gains))))*z[:-pos]
    delta=float(_brightness(out,rate)-_brightness(z,rate))
    if abs(delta)>.45 or not np.isfinite(delta):
        return None
    return out,dict(effect="echo",estimated=True,reflection_ms=round(1000*pos/rate,2),
                    checks=3,wpe=True,treble_change_db=round(delta,3))


def estimate(x,hz,z,rate):
    """Estimate a diffuse tail only. Never copy a filter or a reference sample."""
    import numpy as np
    from scipy import signal
    from .voice_scene import _brightness,_power
    from .voice_finish import _convert
    def skip(reason,**stats):
        return z,dict(effect="none",reason=reason,estimated=True,**stats)
    if len(x)<hz*1.5 or _power(x)<1e-10:
        return skip("short")
    y=_convert(x,hz,16000).astype("d")
    y/=max(abs(y).max(),1e-9)
    dry=dereverb(y,16000)
    if not np.isfinite(dry).all():
        return skip("unstable")
    echo=_echo(y,z,rate)
    if echo:
        return echo
    decay=_decays(y,16000)
    predicted=_power(dry-y)/_power(y)
    stats=dict(wpe=True,candidates=len(decay),predicted_energy=round(predicted,5))
    if predicted<.008 or predicted>.45:
        return skip("weak",**stats)
    confirmed=[]
    for frame,rt in decay:
        s=frame*160
        a=s+640
        b=s+2240
        # The late tail must be less predictable after dereverberation.
        before=_power(y[a:b])/_power(y[s:a])
        after=_power(dry[a:b])/max(_power(dry[s:a]),1e-14)
        if not (.16<rt<.84 and after<before*(.90 if predicted>.02 else .80)):
            continue
        # A syllable ending can look like exponential decay for 140 ms.
        # Check a longer interval including the following tail, with a robust
        # energy floor and no intervening attack. Do not double count it.
        if len(y)-s<4160 or (confirmed and s<confirmed[-1][0]+4160):
            continue
        levels=10*np.log10(1e-14+np.mean(y[s:s+4160].reshape(26,160)**2,axis=1))
        if np.min(levels)<-88 or np.max(np.diff(levels))>8:
            continue
        t=np.arange(26)
        slope=np.polyfit(t,levels,1)[0]
        if slope>=0 or np.corrcoef(t,levels)[0,1]>-.94:
            continue
        longer=-.6/slope
        if abs(longer-rt)>=.22*rt or len(y)-s<6400:
            continue
        # Integrate the late energy backwards, excluding the initial 40 ms.
        # Require a usable 20 dB slope before the observation ends.
        energy=np.cumsum(y[s+640:s+6400][::-1]**2)[::-1]
        db=10*np.log10(energy/energy[0]+1e-14)
        ids=np.flatnonzero((db<-5)&(db>-25))
        if len(ids)<1000 or ids[-1]>.95*len(db) or np.corrcoef(ids,db[ids])[0,1]>-.96:
            continue
        t20=-60/np.polyfit(ids/16000,db[ids],1)[0]
        if .6*longer<t20<1.65*longer:
            confirmed.append((s,t20))
    stats["checks"]=len(confirmed)
    if len(confirmed)<2:
        return skip("insufficient",**stats)
    times=np.asarray(confirmed)[:,1]
    rt=float(np.median(times))
    if np.max(abs(times-rt))>rt*.3:
        return skip("unstable",**stats)
    rng=np.random.default_rng(20261216)
    t=np.arange(round(rate*rt))/rate
    impulse=rng.standard_normal(len(t))*np.exp(-6.908*t/rt)
    impulse[t<.022]=0
    wet=signal.fftconvolve(z,impulse)[:len(z)]
    wet*=min(.115,np.sqrt(_power(dry-y)/_power(y))*.35)*np.sqrt(_power(z)/max(_power(wet),1e-16))
    result=z+wet
    change=float(_brightness(result,rate)-_brightness(z,rate))
    if (not np.isfinite(change) or abs(change)>.45 or
        np.max(abs(result))>np.max(abs(z))*1.2):
        return skip("tone",**stats)
    return result,dict(effect="room",estimated=True,rt60_ms=round(rt*1000),
                       treble_change_db=round(change,3),**stats)
