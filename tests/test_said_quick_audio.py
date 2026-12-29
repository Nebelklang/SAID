import base64
import io
from pathlib import Path
import threading
from types import SimpleNamespace
import wave

import pytest

from said.ui import quick_audio as quick
from said.ui.disc_session import DiscSession


def clip():
    buf = io.BytesIO()
    with wave.open(buf,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(b"\x01\x10"*16000)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.parametrize("name",["../x.wav","/x.wav","C:/x.wav","a//b.wav","a\\b.wav",
                                  "a/./b.wav","NUL.wav","x.mp4","x.wav:stream","a./x.wav"])
def test_paths(name):
    with pytest.raises(ValueError):
        quick.clip_path(name)



@pytest.mark.parametrize("effect", ["none", "phone", "radio"])
def test_effect_stays_out_of_native_reference(tmp_path, monkeypatch, effect):
    from said.native import runtime
    ref = dict(scene=True, words="Hello", target_locale="de", direction="joy", effect=effect,
               pcm=base64.b64encode(bytes([1, 16])*16000).decode())
    checked = []
    def native(setup, text, *, backend, reference, **options):
        assert "effect" not in reference and reference["direction"] == "joy"
        checked.append(runtime.reference_args(reference, tmp_path))
        raise ValueError("model_not_ready")
    monkeypatch.setattr(runtime, "render_selected", native)
    result, status = quick.render_preview(None, None, "Hallo", "cpu", lambda: True, ref)
    assert status == 409 and result["error"] == "model_not_ready"
    assert len(checked) == 1 and ref["effect"] == effect


def test_batch(tmp_path,monkeypatch):
    server = SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    job = call("create",count=2)
    key = job["id"]
    audio = clip()
    call("add",id=key,revision=0,path="one/a.wav",audio=audio)
    with pytest.raises(ValueError,match="stale"):
        call("add",id=key,revision=0,path="two/a.wav",audio=audio)
    with pytest.raises(ValueError,match="duplicate"):
        call("add",id=key,revision=1,path="ONE/a.wav",audio=audio)
    call("add",id=key,revision=1,path="two/a.wav",audio=audio)
    seen = []
    def render(server,setup,text,backend,current,ref):
        seen.append((text,backend,ref["direction"]))
        assert current()
        return dict(audio=audio,reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda d,a,l: ("Hallo","de") if l=="auto" else "Hallo")
    for i in range(2):
        job = call("process",index=i,id=key,revision=i+2,locale="auto",backend="vulkan")
        assert job["rows"][i]["issue"] == ""
    assert call("list")["ids"] == [key]
    assert call("open",id=key)["rows"] == job["rows"]
    new = call("process",id=key,index=1,revision=4,backend="cpu",locale="auto",
               target="Guten Morgen",voice=0,direction="whisper")
    assert new["rows"][0] == job["rows"][0]
    assert seen == [("Hallo","vulkan","auto")]*2 + [("Guten Morgen","cpu","whisper")]
    assert new["rows"][1]["issue"] == "pronunciation_review"
    assert call("listen",id=key,index=1,revision=5,kind="take")["audio"] == audio
    assert len(list(Path(job["output"]).rglob("a.wav"))) == 3
    assert call("listen",id=key,index=1,revision=5,kind="previous")["audio"] == audio
    monkeypatch.setattr(quick,"render_preview",lambda *args: (dict(error="model_not_ready"),409))
    failed = call("process",id=key,index=1,revision=5,backend="cpu",locale="en",target="Entwurf")
    assert not failed["rows"][1]["take"]
    assert failed["rows"][1]["issue"] == "model_not_ready"
    assert failed["rows"][1]["previous_file"] == new["rows"][1]["take_file"]
    assert call("listen",id=key,index=1,revision=6,kind="previous")["audio"] == audio
    reopened = call("open",id=key)
    assert (reopened["locale"],reopened["backend"]) == ("en","cpu")
    assert reopened["rows"][1]["target"] == "Entwurf"
    assert reopened["rows"][0] == job["rows"][0]
    folder = Path(job["output"]).parent
    original = folder/job["rows"][0]["source_file"]
    assert original.read_bytes() == base64.b64decode(audio)
    original.write_bytes(b"changed")
    with pytest.raises(ValueError,match="stale"):
        call("listen",id=key,index=0,revision=5,kind="source")


def test_language_confidence(monkeypatch):
    from said.dialogue import local_asr
    fake = SimpleNamespace(language="fr",language_probability=.91)
    span = SimpleNamespace(text="Bonjour",start=0,end=1,words=[],no_speech_prob=0,avg_logprob=0)
    engine = object.__new__(local_asr.LocalFasterWhisper)
    engine.model = SimpleNamespace(transcribe=lambda *a,**kw: ([span],fake))
    monkeypatch.setattr("subprocess.run",lambda *a,**kw: SimpleNamespace(stdout=bytes(32000),returncode=0))
    def run(locale):
        return engine.transcribe_window(Path("sample.wav"),locale,start=0,end=1,
                                        ffmpeg_bin="ffmpeg",detect_language=True)
    assert run("auto")[0].detected_language == "fr"
    with pytest.raises(ValueError,match="voice_language"):
        run("en")
    fake.language_probability = .2
    with pytest.raises(ValueError,match="voice_language"):
        run("auto")


def test_direction_is_scoped():
    from said.native.runtime import scene_direction
    ref = dict(scene=True,pcm=base64.b64encode(bytes(32000)).decode())
    assert scene_direction(dict(ref,direction="whisper"),"Hallo")[0] == "<whisper>Hallo</whisper>"
    assert scene_direction(dict(ref,direction="emphasis"),"Hallo")[0] == "<emphasis>Hallo</emphasis>"
    assert scene_direction(dict(ref,direction="joy"),"Hallo")[1]["delivery"] == "joy"
    assert scene_direction(dict(ref,direction="neutral"),"Hallo")[0] == "Hallo"

def test_translation_consent_preserves_transcript(tmp_path,monkeypatch):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    key = quick.action(server,dict(action="create",count=1))["id"]
    quick.action(server,dict(action="add",id=key,revision=0,path="one.wav",audio=clip()))
    calls = []
    def recognize(*args):
        calls.append("asr")
        return "Hello","en"
    def translate(*args):
        calls.append("mt")
        return "Hello","Hallo"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(disc,"_prepare_line",translate)
    monkeypatch.setattr(quick,"render_preview",lambda *args: (dict(error="model_not_ready"),409))
    data = dict(action="process",id=key,revision=1,index=0,locale="auto",backend="cpu")
    for value in (False,"true"):
        row = quick.action(server,dict(data,noncommercial=value))["rows"][0]
        data["revision"] += 1
        assert (row["issue"],row["source"],row["language"]) == ("translation_consent","Hello","en")
    assert calls == ["asr"]
    row = quick.action(server,dict(data,noncommercial=True))["rows"][0]
    assert calls == ["asr","mt"]
    assert row["target"] == "Hallo"
    assert row["issue"] == "model_not_ready"

@pytest.mark.parametrize("pair,back,expected",[
    ("Am Fluss. ||| Das Ufer.", "The bank.", "Das Ufer."),
    ("Am Fluss. Das Ufer.", "The bank.", "Die Bank."),
    ("Am Fluss. ||| Das Ufer.", "The shore.", "Die Bank."),
    ("Am Fluss. ||| Am Fluss. Das Ufer.", "The bank.", "Die Bank."),
    ("Am Fluss. ||| Das Ufer. ||| Nein.", "The bank.", "Die Bank."),
])
def test_adjacent_translation(pair,back,expected):
    from said.text.print_translation import translate_dialogue
    def translate(texts,*,source_language,target_language="deu_Latn",**kwargs):
        src, = texts
        if source_language == "deu_Latn":
            assert target_language == "eng_Latn"
            return {src:back}
        return {src:pair if "|||" in src else "Die Bank."}
    model = SimpleNamespace(translate=translate)
    assert translate_dialogue(model,"The bank.","eng_Latn",("At the river.","Am Fluss.")) == expected


def test_context_stays_within_folder_and_language():
    first = dict(path="a/1.wav",language="en",source="At the river.",target="Am Fluss.",take=True)
    rows = [first,dict(path="a/2.wav")]
    assert quick.previous_cue(rows,0,"en") is None
    assert quick.previous_cue(rows,1,"en") == ("At the river.","Am Fluss.")
    assert quick.previous_cue(rows,1,"fr") is None
    rows[1]["path"]="b/2.wav"
    assert quick.previous_cue(rows,1,"en") is None

@pytest.mark.parametrize("effect",["phone","radio"])
def test_filter_keeps_samples_and_mark(effect):
    import math
    import shutil
    import struct
    from said.core.wav_mark import mark_wav,restore_wav
    if not shutil.which("ffmpeg"):
        pytest.skip("requires ffmpeg")
    signal = struct.pack("<44100h",*(int(7000*math.sin(2*math.pi*830*i/44100)) for i in range(44100)))
    buf = io.BytesIO()
    with wave.open(buf,"wb") as stream:
        stream.setparams((1,2,44100,0,"NONE","NONE"))
        stream.writeframes(signal)
    wav = quick.filter_take(buf.getvalue(),effect)
    with wave.open(io.BytesIO(wav)) as stream:
        assert stream.getparams()[:4] == (1,2,44100,44100)
        assert stream.readframes(44100) != signal
    assert restore_wav(mark_wav(wav,dict(workflow="take"))) == wav
    with pytest.raises(ValueError,match="invalid_selection"):
        quick.filter_take(wav,"volume=0")


def test_folder_roles_and_reopen_labels(tmp_path):
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    for enabled in (False,True):
        job = quick.action(server,dict(action="create",count=2,folder_roles=enabled))
        for index,name in enumerate(("Scene/Guard/01.wav","02.wav")):
            job = quick.action(server,dict(action="add",id=job["id"],revision=index,path=name,audio=clip()))
        assert [row["role"] for row in job["rows"]] == ["Guard" if enabled else "",""]
        projects = quick.action(server,dict(action="list"))
        assert projects["labels"][job["id"]].startswith("Scene/Guard/01.wav · 0/2")
