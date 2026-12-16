"""Independent checks for voice timing, reference matching and export receipts."""
import base64
import hashlib

import pytest

from said import voice_finish as voice


def test_final_stage_only(np,monkeypatch):
    import io
    sf=pytest.importorskip("soundfile")
    from said.core.wav_mark import mark_wav,read_wav
    monkeypatch.delenv("SAID_LAVASR_MODEL",raising=False)
    buf=io.BytesIO()
    sf.write(buf,.2*np.sin(np.arange(24000)*.06),24000,format="WAV")
    raw=buf.getvalue()
    assert voice.finish_project_take(raw)[0]==raw
    for extra in ({"pending_conversion":True},{"stage":"intermediate"},{"workflow":"original"},{"workflow":"mix"}):
        data=mark_wav(raw,{"workflow":"voice-final","models":["tts","rvc"],**extra})
        assert voice.finish_project_take(data,declared_ai=True)[0]==data
    final=mark_wav(raw,{"workflow":"voice-final","models":["tts","rvc"]})
    out,status=voice.finish_project_take(final)
    assert status["state"]=="processed"
    assert read_wav(out)["settings"]["voice_finish"]["input_file_sha256"]==hashlib.sha256(final).hexdigest()
    assert voice.finish_project_take(out,declared_ai=True)==(out,{"state":"finished"})


def test_status_is_optional():
    assert set(voice.action({"action":"voice_status"})) == {"audio","moss","lava"}
    with pytest.raises(ValueError):
        voice.action({"action":"voice_finish","path":"invalid"})


@pytest.fixture
def np():
    pytest.importorskip("scipy")
    return pytest.importorskip("numpy")


@pytest.mark.parametrize("rate", [8000,16000,22050,24000,44100,48000,96000])
def test_native_timing(np,rate):
    from scipy.signal import correlate
    x = np.random.default_rng(rate).normal(0,.1,(rate//2+17,1)).astype("f")
    source = x.copy()
    kwargs = dict(adaptive=True,texture=True)
    y,r = voice.render(x,rate,**kwargs)
    assert np.array_equal(x,source) and y.shape==x.shape
    assert np.array_equal(y,voice.render(x,rate,**kwargs)[0])
    assert np.max(abs(y))<.981 and r["output_sha256"]==hashlib.sha256(y.tobytes()).hexdigest()
    assert np.argmax(correlate(y[:,0],x[:,0])) == len(x)-1
    assert abs(np.linalg.norm(x)/np.linalg.norm(y)-1)<1e-4


def test_role_match_moves_towards_reference(np):
    from scipy.signal import butter,sosfilt
    x=np.random.default_rng(42).normal(0,.06,(48000,1))
    ref=sosfilt(butter(1,3700,fs=48000,output="sos"),x[:,0])[:,None]
    y,r=voice.render(x,48000,reference=ref,reference_rate=48000,room=False)
    def energy(a):
        spectrum=np.abs(np.fft.rfft(a[:,0]))**2
        return spectrum[6000:10000].sum()/spectrum[500:2000].sum()
    assert energy(ref)<energy(y)<energy(x)
    def fraction(a):
        return np.mean(np.abs(np.fft.rfft(a[:,0]))[6000:10000]**2)/np.mean(a*a)
    assert abs(fraction(y)-fraction(ref))<abs(fraction(x)-fraction(ref))
    assert r["reference_eq"]==.65 and max(map(abs,r["eq_db"]))<=2.926
    with pytest.raises(ValueError,match="voice_reference"):
        voice.render(x,48000,reference=ref,reference_rate=16000)


def test_sides_and_full_scale(np):
    x=np.random.default_rng(7).normal(0,.45,(16001,2)).astype("f")
    y,r=voice.render(x,48000)
    assert .979<r["true_peak_4x"]<.981 and r["peak"]<=.981
    assert np.isfinite(y).all()
    z,r=voice.render(x,48000,room=False)
    assert np.allclose(z[:,0]-z[:,1],r["gain"]*(x[:,0]-x[:,1]),atol=2e-6)


def test_reject_invalid_signal(np):
    z=np.ones((4800,1))
    for bad in (z*0,z*np.nan,z*np.inf,z*10,z[:45],np.hstack([z,-z]),np.tile(z,(1,3))):
        with pytest.raises(ValueError):
            voice.render(bad,48000)


def test_transport(np,monkeypatch):
    x=np.random.default_rng(8).normal(0,.01,(48000,1)).astype("<f4")
    payload={"action":"voice_finish","voice":{"channels":1,"rate":48000,
             "audio":base64.b64encode(x.tobytes()).decode()},"reference":None,
             "options":dict(room=False,moss=False,texture=False,adaptive=False)}
    report=voice.action(payload)
    assert hashlib.sha256(base64.b64decode(report["audio"])).hexdigest()==report["report"]["output_sha256"]
    assert report["report"]["reference_eq"]==0 and "weights" not in report["report"]
    monkeypatch.delenv("SAID_MOSS_MODEL",raising=False)
    payload["options"]["moss"]=True
    # Full-band input must bypass unavailable restoration engines.
    assert voice.action(payload)["report"]["restoration"]=="full_band"
    from scipy.signal import resample_poly
    payload["voice"]["audio"]=base64.b64encode(resample_poly(x[:,0],2,1).astype("<f4").tobytes()).decode()
    with pytest.raises(ValueError,match="moss_missing"):
        voice.action(payload)
    payload["options"]["moss"]="false"
    with pytest.raises(ValueError):
        voice.action(payload)


def test_neural_energy_guard(np,monkeypatch):
    x=np.random.default_rng(9).normal(0,.0001,(48000,1)).astype('f')
    x[8000:24000]=0
    monkeypatch.setattr(voice.voice_moss,"restore",lambda v:np.random.default_rng(3).normal(0,20,len(v)))
    from scipy.signal import resample_poly
    x=resample_poly(x,2,1,axis=0)
    y,r=voice.render(x,48000,moss=True,room=False)
    assert r["limited_frames"]>0
    assert np.max(abs(y[20000:44000]))<1e-9
    assert np.corrcoef(x[:,0],y[:,0])[0,1]>.95


def test_known_upsampling_and_skip(np,monkeypatch):
    x=np.random.default_rng(42).normal(0,.1,(48000,1)).astype('f')
    calls=[]
    def predict(samples):
        calls.append(len(samples))
        return samples.copy()
    monkeypatch.setattr(voice.voice_lava,"predict",predict)
    _,r=voice.render(x,48000,lava=True)
    assert not calls and r["restoration"]=="full_band" and r["sibilant_frames"]==0
    _,r=voice.render(x,48000,lava=True,input_rate=24000)
    assert calls==[48000] and 10000<r["crossover_hz"]<12000
    assert r["restoration"]=="LavaSR-v2"
    assert r["weights"]==voice.voice_lava.WEIGHTS
    with pytest.raises(ValueError):
        voice.render(x,48000,lava=True,moss=True)


def test_lava_rejects_wrong_weights(tmp_path,monkeypatch):
    pytest.importorskip("onnxruntime")
    monkeypatch.setenv("SAID_LAVASR_MODEL",str(tmp_path))
    for name in voice.voice_lava.WEIGHTS:
        (tmp_path/name).write_bytes(b"wrong")
    with pytest.raises(ValueError,match="lava_model"):
        voice.voice_lava.predict(None)
