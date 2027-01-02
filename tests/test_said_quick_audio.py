import base64
import io
from pathlib import Path
import threading
from types import SimpleNamespace
import wave

import pytest

from said.ui import quick_audio as quick
from said.ui.disc_session import DiscSession


@pytest.mark.parametrize("locale", ["zh-Hant","zh_Hans","cmn","yue","ja-JP","th","vi","sv-SE"])
def test_lexical_pitch(locale):
    from said.ui.dialogue_batch import reference
    from said.native.runtime import _reference_pcm, guide_delivery
    ref = reference(base64.b64decode(clip()), "sample", locale)
    plan = dict(delivery="whisper", window_ms=1000, delivery_distance=1)
    guide_delivery(ref, _reference_pcm(ref), 16000, None, plan)
    assert plan == dict(delivery="whisper", window_ms=1000, contour="lexical_pitch")


@pytest.mark.parametrize("target,heard,flag",[
    ("Nicht öffnen!", "Öffnen!", True),
    ("Noch 1,5 Sekunden.", "Noch 15 Sekunden.", True),
    ("Temperatur −3 Grad", "Temperatur 3 Grad", True),
    ("Ladung 50 %", "Ladung 50", True),
    ("Code 1 23", "Code 123", True),
    ("Um 12:30 Uhr", "Um 1230 Uhr", True),
    ("Die Maße stimmen.", "Die Masse stimmen.", True),
    ("Wir fahren um.", "Wir fahrenum.", True),
    ("Geh weg!", "geh, weg.", False),
    ("Temperatur −3 Grad", "Temperatur -3 Grad.", False),
    ("Ladung 50 %", "ladung 50%.", False),
    ("Öffne die Tür!", "O\u0308ffne die Tür.", False),
])
def test_pronunciation_preserves_meaning(monkeypatch,target,heard,flag):
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:heard)
    row=dict(target=target)
    quick.check_pronunciation(None,row,base64.b64decode(clip()))
    assert row["heard"]==heard
    assert row["issue"]==("pronunciation_review" if flag else "")


def test_pronunciation_ranges_keep_original_offsets():
    target="\U00010400 O\u0308ffne nicht Tor 1,5 jetzt!"
    heard="\U00010400 Öffne Tor 15 jetzt."
    expected,actual=quick.pronunciation_ranges(target,heard)
    assert [target[a:b] for a,b in expected]==["nicht","1,5"]
    assert [heard[a:b] for a,b in actual]==["15"]
    assert quick.pronunciation_ranges("Tür auf","Tür sofort auf")==[[],[[4,10,4]]]
    assert quick.pronunciation_ranges("Los!","Jetzt los!")==[[],[[0,5,0]]]
    assert quick.pronunciation_ranges("Los!","Los jetzt!")==[[],[[4,9,3]]]


def test_mismatch_seek_requires_exact_word_evidence():
    heard="Noch 15 Sekunden."
    starts=[("Noch",30),("15",650),("Sekunden.",900)]
    anchors=[]
    quick.pronunciation_ranges("Noch 1,5 Sekunden.",heard,anchors)
    assert quick.mismatch_starts(heard,anchors,starts,1300)==[[650,5,7]]
    assert not quick.mismatch_starts(heard,anchors,starts[:-1],1300)
    assert not quick.mismatch_starts(heard,[],starts,1300)
    assert not quick.mismatch_starts(heard,anchors,starts,650)


def test_missing_words_anchor_to_neighbours():
    heard="Geh durch die Tür"
    starts=[("Geh",50),("durch",540),("die",800),("Tür",1050)]
    anchors=[]
    quick.pronunciation_ranges("Bitte Geh nicht durch die Tür jetzt",heard,anchors)
    assert quick.mismatch_starts(heard,anchors,starts,1500)==[[50,0,3],[540,4,9],[1050,14,17]]


def test_fragmented_pronunciation_in_full_project():
    import json
    target,heard="A b "*100,"A c "*100
    ranges=quick.pronunciation_ranges(target,heard)
    for spans in ranges:
        assert len(spans)<=12
        assert all(any(a<=i<b for a,b in spans) for i in range(2,400,4))
    assert len(json.dumps(ranges))*2*quick.MAX_CLIPS < quick.MAX_LIST_RECEIPT_BYTES//10


def test_lexical_pitch_control():
    from said.ui.dialogue_batch import reference
    from said.native.runtime import _reference_pcm, guide_delivery
    ref = reference(base64.b64decode(clip()), "sample", "fr-FR")
    plan = dict(delivery="normal")
    guide_delivery(ref, _reference_pcm(ref)[:8000], 16000, None, plan)
    assert plan["contour"] == "timing"
    for invalid in ("ja!", [], 1):
        with pytest.raises(ValueError, match="invalid_reference"):
            _reference_pcm(dict(ref, source_locale=invalid))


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


@pytest.mark.parametrize("direction,tag", [
    ("whisper","<whisper>Hallo</whisper>"),
    ("emphasis","<emphasis>Hallo</emphasis>"),
    ("joy","[with bright eager excitement] Hallo"),
])
def test_role_to_native_command_and_marked_effect(tmp_path,monkeypatch,direction,tag):
    import json
    import math
    import struct
    import subprocess
    import sys
    from said.native import runtime
    from said.core.wav_mark import restore_wav
    model=tmp_path/"fixture.gguf"
    model.write_bytes(b"fixture")
    exe=tmp_path/"test-engine"
    item=runtime.DRAMA_VARIANTS["q3"]
    setup=SimpleNamespace(lock=threading.Lock(),provider=None,benchmark_target=lambda:(model,item.sha256,"q3"))
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=setup,retiring=threading.Event())
    monkeypatch.setattr(runtime,"store_path",lambda:tmp_path/"store")
    monkeypatch.setattr(runtime,"identify",lambda f: ("q3",item))
    monkeypatch.setattr(runtime,"ensure_runtime",lambda root,backend:exe)
    monkeypatch.setitem(sys.modules,"parselmouth",None)
    monkeypatch.setitem(sys.modules,"numpy",None)
    monkeypatch.setattr(quick,"guided_reference",lambda *a:pytest.fail("unexpected translation"))
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
    original_run=subprocess.run
    native=[]
    signal=b"".join(struct.pack("<h",round(8000*math.sin(2*math.pi*220*i/44100))) for i in range(22*2048))
    def run(cmd,**kwargs):
        if cmd[0]=="ffmpeg":
            return original_run(cmd,**kwargs)
        assert cmd[0]==str(exe)
        native.append(cmd)
        assert cmd[cmd.index("--model")+1]==str(model)
        assert cmd[cmd.index("--backend")+1]=="cpu"
        assert cmd[cmd.index("--reference-text")+1]=="Role sample"
        with wave.open(cmd[cmd.index("--voice-ref")+1],"rb") as prompt:
            assert prompt.readframes(32000)==b"\x02\x10"*32000
        assert cmd[cmd.index("--text")+1]==tag+" [language: de] [audio tokens: 26]"
        with wave.open(cmd[cmd.index("--out")+1],"wb") as stream:
            stream.setparams((1,2,44100,0,"NONE","NONE"))
            stream.writeframes(signal)
        receipt={"schema":"drama3_generation_v1","data":{"frames":22,"failed_chunks":0,"reached_limit":False}}
        return subprocess.CompletedProcess(cmd,0,b"custom_schema_output="+json.dumps(receipt).encode())
    monkeypatch.setattr(runtime.subprocess,"run",run)
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=2)["id"]
    buf=io.BytesIO()
    with wave.open(buf,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(b"\x02\x10"*32000)
    call("add",id=key,revision=0,path="role.wav",audio=base64.b64encode(buf.getvalue()).decode())
    call("add",id=key,revision=1,path="scene.wav",audio=clip())
    # Preparing the sample can pause at translation consent, retaining the source.
    call("process",id=key,revision=2,index=0,source="Role sample",backend="cpu",locale="en")
    doc=call("process",id=key,revision=3,index=1,locale="en",backend="cpu",source="Scene",
             target="Hallo",direction=direction,effect="phone",voice=0)
    row=doc["rows"][1]
    assert len(native)==1 and row["take"] and row["heard"]=="Hallo"
    assert row["contour"]=="unavailable" and row["delivery"]==direction
    assert row["window_ms"]==row["slot_ms"]==1000 and row["duration_ms"]==1022
    raw=base64.b64decode(call("listen",id=key,revision=4,index=1,kind="take")["audio"])
    with wave.open(io.BytesIO(restore_wav(raw))) as result:
        assert result.getnframes()==22*2048 and result.readframes(22*2048)!=signal
    from said.core.wav_mark import read_wav
    folder=tmp_path/"QuickAudio"/key
    clean=quick.read(folder,row,"clean")
    assert restore_wav(raw)==quick.filter_take(restore_wav(clean),"phone")
    def apply(effect):
        saved=call("open",id=key)
        current=saved["rows"][1]
        return call("change_effect",id=key,index=1,revision=saved["revision"],
                    take_hash=current["take_hash"],effect=effect,compact=True)["row"]
    with pytest.raises(ValueError,match="invalid_selection"):
        apply("volume=1")
    with pytest.raises(ValueError,match="stale"):
        call("change_effect",id=key,index=1,revision=4,take_hash="old",effect="radio")
    radio=apply("radio")
    filtered=quick.read(folder,radio,"take")
    assert read_wav(filtered)["settings"]["channel_effect"]=="radio"
    assert restore_wav(filtered)==quick.filter_take(restore_wav(clean),"radio")
    assert radio["heard"]=="Hallo" and radio["direction"]==direction
    assert quick.read(folder,row,"take")==raw
    dry=apply("none")
    assert quick.read(folder,dry,"take")==clean
    assert call("export_partial",id=key,revision=6,count=1)
    again=apply("phone")
    assert quick.read(folder,again,"take")==raw and len(native)==1
    saved=call("open",id=key)
    (folder/again["clean_file"]).write_bytes(b"modified")
    with pytest.raises(ValueError,match="stale"):
        apply("radio")
    assert call("open",id=key)==saved and quick.read(folder,again,"take")==raw


@pytest.mark.parametrize("op",["alternate_take","retry_pronunciation"])
def test_alternative_keeps_rendered_language_after_batch_change(tmp_path,monkeypatch,op):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(action,**kw):
        return quick.action(server,dict(action=action,**kw))
    key=call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    refs=[]
    def render(*args):
        ref=args[-1]
        refs.append((ref.get("source_locale"),ref.get("direction")))
        raw=base64.b64decode(clip())
        if ref.get("take_variant"):
            raw=raw[:-2]+b"xx"
        return dict(audio=base64.b64encode(raw).decode(),reached_limit=False,
                    window_ms=1000,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    heard=iter(["Anders","Hallo","Hallo"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(heard))
    first=call("process",index=0,id=key,revision=2,locale="ja",backend="cpu",
               source="こんにちは",target="Hallo",direction="whisper")["rows"][0]
    doc=call("process",index=1,id=key,revision=3,locale="en",backend="cpu",
             source="Hello",target="Hallo")
    if op=="alternate_take":
        result=call(op,id=key,revision=4,index=0,take_hash=first["take_hash"])
    else:
        server.quick_batch=quick.QuickBatch()
        call("run_batch",id=key,revision=4,locale="en",backend="cpu",retry_pronunciation=True)
        server.quick_batch.worker.join(10)
        result=call("open",id=key)
        assert result["rows"][0]["retry_outcome"]=="selected"
    assert refs==[("ja","whisper"),("en","auto"),("ja","whisper")]
    assert result["locale"]=="en" and result["rows"][1]==doc["rows"][1]
    other=result["rows"][0]
    assert other["language"]=="ja" and "source_locale" not in other
    swapped=call("swap_take",id=key,revision=result["revision"],index=0,take_hash=other["take_hash"])
    assert swapped["rows"][0]["language"]=="ja"
    assert swapped["rows"][0]["take_hash"]==first["take_hash"]
    for reason,expected in [("speech_setup","speech_setup"),("voice_review","transcript_review")]:
        def fail(*args):
            raise ValueError(reason)
        monkeypatch.setattr(quick,"recognize_recording",fail)
        for selective in (True,False):
            with pytest.raises(ValueError) as error:
                call("process",id=key,index=0,revision=swapped["revision"],locale="en",
                     backend="cpu",source_locale="auto",edited_only=selective,single_line=True)
            assert quick.error_code(error.value)==expected
            assert call("open",id=key)==swapped
    for selective in (True,False):
        for target,reason in [("","translation_consent"),("Neu","model_not_ready")]:
            with monkeypatch.context() as missing:
                missing.setattr(quick,"render_preview",lambda *a:({"error":"model_not_ready"},409))
                with pytest.raises(ValueError) as error:
                    call("process",id=key,index=0,revision=swapped["revision"],locale="ja",
                         backend="cpu",target=target,edited_only=selective,single_line=True)
                assert quick.error_code(error.value)==reason
                assert call("open",id=key)==swapped
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:("raw","ja"))
    confirmed=call("process",id=key,index=0,revision=swapped["revision"],locale="en",
                   backend="cpu",source_locale="auto",edited_only=True,single_line=True)
    assert len(refs)==3
    assert confirmed["rows"][0]["previous_take"]==swapped["rows"][0]["previous_take"]
    restored=call("swap_take",id=key,index=0,revision=confirmed["revision"],take_hash=first["take_hash"])
    assert restored["rows"][0]["take_hash"]==other["take_hash"]
    assert restored["rows"][0]["detected_language"]=="ja"


def test_alternate_take_preserves_review_and_voice_on_swap(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    variants=[]
    def render(*args):
        if args[3]=="vulkan":
            return {"error":"vulkan_unavailable"},409
        variants.append(args[-1].get("take_variant"))
        audio=base64.b64decode(clip())
        if variants[-1]:
            audio=audio[:-2]+b"xx"
        return dict(audio=base64.b64encode(audio).decode(),reached_limit=False,
                    window_ms=1000,samples=16000,rate=16000,
                    **({} if variants[-1] else dict(tempo=1.09,attempts=2))),200
    monkeypatch.setattr(quick,"render_preview",render)
    heard=iter(["Anders","Hallo","Hallo"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(heard))
    server.last_speech_backend="vulkan"
    doc=call("process",id=key,revision=2,index=0,locale="en",backend="auto",source="Hello",target="Hallo")
    first=doc["rows"][0]
    doc=call("set_review",id=key,revision=3,index=0,reviewed=True,take_hash=first["take_hash"])
    first=doc["rows"][0]
    alt=call("alternate_take",id=key,revision=4,index=0,take_hash=first["take_hash"],target="Ignored",voice=1)
    other=alt["rows"][0]
    assert variants==[None,4] and other["take_hash"]!=first["take_hash"]
    assert other["target"]=="Hallo" and other["voice"]==0 and alt["rows"][1]==doc["rows"][1]
    assert not other["issue"] and "reviewed_hash" not in other
    assert first["cpu_fallback"] and "cpu_fallback" not in other
    assert first["tempo"]==1.09 and first["attempts"]==2
    assert "tempo" not in other and "attempts" not in other
    assert other["previous_take"]==quick.take_state(first)
    with pytest.raises(ValueError,match="stale"):
        call("swap_take",id=key,revision=5,index=0,take_hash=first["take_hash"])
    for rev,expected in [(5,first),(6,other)]:
        change=call("swap_take",id=key,revision=rev,index=0,take_hash=other["take_hash"],compact=True)
        other=change["row"]
        assert quick.take_state(other)==quick.take_state(expected)
        assert "previous_take" not in other["previous_take"]
    current=call("open",id=key)
    with monkeypatch.context() as failed:
        failed.setattr(quick,"render_preview",lambda *a:({"error":"model_not_ready"},409))
        with pytest.raises(ValueError,match="alternative_failed"):
            call("alternate_take",id=key,revision=7,index=0,take_hash=other["take_hash"])
    assert call("open",id=key)==current
    (tmp_path/"QuickAudio"/key/other["previous_file"]).write_bytes(b"modified")
    with pytest.raises(ValueError,match="stale"):
        call("swap_take",id=key,revision=7,index=0,take_hash=other["take_hash"])
    edited=call("process",id=key,revision=7,index=0,locale="en",backend="cpu",target="Hallo")
    assert "previous_take" not in edited["rows"][0]


def test_native_variants_use_new_seed_for_both_attempts(monkeypatch):
    from said.native import runtime
    setup=SimpleNamespace(lock=threading.Lock(),provider=None,benchmark_target=lambda:("model","digest","q4"))
    seeds=[]
    def render(*args,**kw):
        seeds.append(kw["seed"])
        assert "take_variant" not in kw["reference"]
        return dict(samples=8000,rate=16000,window_ms=1000,reached_limit=False)
    monkeypatch.setattr(runtime,"render",render)
    monkeypatch.setattr(runtime,"select_scene",lambda pool,ref:pool[0])
    for ref in ({"scene":True},{"scene":True,"take_variant":2}):
        runtime.render_selected(setup,"Hallo",reference=ref)
    assert seeds==[123,347,2171,2395]
    with pytest.raises(ValueError,match="invalid_reference"):
        runtime.render_selected(setup,"Hallo",reference={"take_variant":True})


@pytest.mark.parametrize("candidate,outcome",[
    ("clean","selected"),("mismatch","retained"),("decimal","retained"),("timing","retained"),
    ("contour","retained"),("ending","retained"),("failed","failed")])
def test_one_batch_retry_and_no_repeat(tmp_path,monkeypatch,candidate,outcome):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=2)["id"]
    for i in range(2):
        doc=call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    folder=tmp_path/"QuickAudio"/key
    for row in doc["rows"]:
        row.update(source="Hallo",target="Hallo",language="de")
    if candidate=="decimal":
        doc["rows"][0]["target"]="Noch 1,5 Sekunden."
    quick.write_receipt(folder/"project.json",doc)
    variants=[]
    def render(*args):
        variant=args[-1].get("take_variant")
        variants.append(variant)
        raw=base64.b64decode(clip())
        if variant:
            if candidate=="failed":
                return dict(error="model_not_ready"),409
            raw=raw[:-2]+b"xx"
        return dict(audio=base64.b64encode(raw).decode(),samples=16000,rate=16000,
                    reached_limit=bool(variant and candidate=="ending"),
                    contour="unavailable" if variant and candidate=="contour" else "line",
                    window_ms=800 if variant and candidate=="timing" else 1000),200
    monkeypatch.setattr(quick,"render_preview",render)
    def heard(*args):
        if variants[-1] and candidate=="decimal":
            return "Noch 15 Sekunden."
        if len(variants)==1 or (variants[-1] and candidate=="mismatch"):
            return "Anders"
        return "Hallo"
    monkeypatch.setattr(quick,"recognize_recording",heard)
    def batch(revision,option):
        call("run_batch",id=key,revision=revision,retry_pronunciation=option)
        server.quick_batch.worker.join(10)
        state=server.quick_batch.snapshot()
        assert state["state"]=="finished"
        return call("open",id=key),Path(state["export"]["folder"])
    first,output=batch(2,True)
    result=first["rows"][0]
    assert variants==[None,3,None] and result["retry_outcome"]==outcome
    if candidate=="decimal":
        assert result["previous_take"]["heard"]=="Noch 15 Sekunden."
        assert result["previous_take"]["pronunciation_ranges"]==[[[5,8]],[[5,7]]]
        assert result["previous_take"]["issue"]=="pronunciation_review"
    assert (output/"0.wav").read_bytes()==quick.read(folder,result,"take")
    assert result["issue"]==("" if outcome=="selected" else "pronunciation_review")
    assert (quick.read(folder,result,"take")==base64.b64decode(clip()))==(outcome!="selected")
    if outcome!="failed":
        assert quick.read(folder,result,"previous")!=quick.read(folder,result,"take")
    assert batch(first["revision"],True)[0]==first
    assert variants==[None,3,None]


def test_batch_preferences_are_local_and_never_grant_consent(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    prefs=dict(retry_pronunciation=True,retry_limit=5,fullscreen_pause=True,reuse_exact=True)
    created=call("create",count=1,remember_options=True,noncommercial=True,**prefs)
    key=created["id"]
    assert call("open",id=key)["batch_preferences"]==prefs
    assert "noncommercial" not in created
    assert "batch_preferences" not in call("create",count=1)
    doc=call("add",id=key,revision=0,path="one.wav",audio=clip())
    with pytest.raises(ValueError,match="stale"):
        quick.remember_batch(server,key,0,{})
    assert call("open",id=key)==doc
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:("Hallo","de"))
    changed=dict(retry_pronunciation=True,retry_limit=1)
    job=call("transcribe_batch",id=key,revision=1,remember_options=True,noncommercial=True,**changed)
    server.quick_batch.worker.join(10)
    assert job["batch_preferences"]==changed and not job["retry_pronunciation"]
    assert server.quick_batch.snapshot()["state"]=="transcribed"
    server.quick_batch=quick.QuickBatch()
    saved=call("open",id=key)
    assert saved["batch_preferences"]==changed and not saved["rows"][0].get("take")
    call("transcribe_batch",id=key,revision=saved["revision"],remember_options=True)
    server.quick_batch.worker.join(10)
    assert call("open",id=key)=={k:v for k,v in saved.items() if k!="batch_preferences"}


def test_budgeted_pronunciation_retry(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    lines=["Guten Morgen", "Noch 1,5 Sekunden", "Geh nicht weiter", "Nicht 10 Meter"]
    heard=["Guten Abend", "Noch 15 Sekunden", "Geh weiter", "20 Meter"]
    key=call("create",count=len(lines))["id"]
    for i,text in enumerate(lines):
        doc=call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    folder=tmp_path/"QuickAudio"/key
    for row,text in zip(doc["rows"],lines):
        row.update(source=text,target=text,language="de")
    quick.write_receipt(folder/"project.json",doc)
    attempts=[]
    def render(server,setup,text,backend,current,ref):
        i=lines.index(text)
        alt=bool(ref.get("take_variant"))
        attempts.append((i,alt))
        if alt and i==1:
            return dict(error="model_not_ready"),409
        raw=base64.b64decode(clip())
        if alt:
            raw=raw[:-2]+b"xx"
        return dict(audio=base64.b64encode(raw).decode(),samples=16000,rate=16000,
                    reached_limit=False,window_ms=1000),200
    def recognize(*args):
        i,alt=attempts[-1]
        return lines[i] if alt else heard[i]
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    for bad in (0,-1,True,"1",1.5,quick.MAX_CLIPS+1):
        with pytest.raises(ValueError,match="invalid_selection"):
            call("run_batch",id=key,revision=doc["revision"],retry_pronunciation=True,retry_limit=bad)
    assert not attempts
    def run(limit):
        saved=call("open",id=key)
        call("run_batch",id=key,revision=saved["revision"],retry_pronunciation=True,retry_limit=limit)
        server.quick_batch.worker.join(10)
        state=server.quick_batch.snapshot()
        assert state["state"]=="finished"
        assert state["retry_limit"]==limit
        return state["retries_used"],state["retry_candidates"]
    assert run(2)==(2,4)
    assert attempts==[(0,False),(1,False),(2,False),(3,False),(3,True),(1,True)]
    rows=call("open",id=key)["rows"]
    assert [row.get("retry_outcome") for row in rows]==[None,"failed",None,"selected"]
    assert all(quick.read(folder,row,"take")==base64.b64decode(clip()) for row in rows[:3])
    assert run(1)==(1,2) and attempts[-1]==(2,True)
    assert run(5)==(1,1) and attempts[-1]==(0,True)
    assert run(1)==(0,0) and len(attempts)==8


def test_retry_excludes_reviewed_and_existing_pairs():
    original=dict(take=True,take_hash="f"*64,issue="pronunciation_review")
    assert quick.retryable(original)
    for skip in (dict(held=True),dict(reviewed_hash=original["take_hash"]),
                 dict(previous_file="old.wav"),dict(check_pending=True),
                 dict(issue="timing"),dict(issue="ending"),dict(retry_outcome="failed")):
        assert not quick.retryable(original|skip)


def pause_audio(intervals, rate=16000, level=4096):
    buf=io.BytesIO()
    frames=bytearray(level.to_bytes(2,"little",signed=True)*(rate*3))
    for start,end in intervals:
        frames[start*rate//500:end*rate//500]=bytes((end-start)*rate//500)
    with wave.open(buf,"wb") as stream:
        stream.setparams((1,2,rate,0,"NONE","NONE"))
        stream.writeframes(frames)
    return buf.getvalue()


def test_pause_review_matches_only_clear_internal_gaps():
    pytest.importorskip("numpy")
    from said.native.runtime import pause_shift
    source=pause_audio([(0,300),(900,1500),(2300,3000)])
    for intervals in ([],[(0,800)],[(900,1500)],[(1050,1650)],[(800,1090)],
                      [(100,600)],[(1300,1800),(2000,2400)]):
        assert pause_shift(source,pause_audio(intervals,44100)) is None
    assert pause_shift(source,pause_audio([(1300,1800)],level=300)) is None
    assert pause_shift(source,pause_audio([(900,1340)],44100))=={
        "original":[900,1500],"take":[900,1340]}
    assert pause_shift(pause_audio([(400,800),(1300,1800)]),
                       pause_audio([(560,960),(1600,2100)]))=={
        "original":[1300,1800],"take":[1600,2100]}
    assert pause_shift(source,b"broken") is None


def test_single_pause_fit_protects_edges_and_ambiguous_takes():
    np=pytest.importorskip("numpy")
    pytest.importorskip("parselmouth")
    from said.native.runtime import fit_dialogue_pause, pause_shift
    def tone(rate,gaps):
        x=(8000*np.sin(np.arange(rate*4)*2*np.pi*180/rate)).astype("<i2")
        for a,b in gaps:
            x[a*(rate//100):b*(rate//100)]=0
        out=io.BytesIO()
        with wave.open(out,"wb") as w:
            w.setparams((1,2,rate,0,"NONE","NONE"))
            w.writeframes(x.tobytes())
        return out.getvalue(),x.tobytes()
    original,pcm=tone(16000,[(122,206)])
    ref=dict(pcm=base64.b64encode(pcm))
    raw,before=tone(44100,[(134,183)])
    assert pause_shift(original,raw)
    assert fit_dialogue_pause(raw,ref,1.12)==raw
    fitted=fit_dialogue_pause(raw,ref,1.006)
    assert fitted!=raw and pause_shift(original,fitted) is None
    with wave.open(io.BytesIO(fitted)) as w:
        after=w.readframes(w.getnframes())
    assert len(after)==len(before)
    assert after[:8820]==before[:8820] and after[-8820:]==before[-8820:]
    for gaps in ([],[(122,206)],[(110,170)],[(124,198)],[(130,170),(240,280)]):
        take,_=tone(44100,gaps)
        assert fit_dialogue_pause(take,ref)==take
    assert fit_dialogue_pause(b"broken",ref)==b"broken"


def test_pause_shift_follows_take_even_when_total_matches(tmp_path,monkeypatch):
    pytest.importorskip("numpy")
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=1)["id"]
    source=pause_audio([(700,1200)])
    call("add",id=key,revision=0,path="a.wav",audio=base64.b64encode(source).decode())
    clips=iter([pause_audio([(700,1450)]),source])
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(audio=base64.b64encode(next(clips)).decode(),
        reached_limit=False,window_ms=3000,samples=48000,rate=16000),200))
    answers=iter(["Anders","Hallo"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(answers))
    first=call("process",id=key,revision=1,index=0,locale="en",backend="cpu",
               source="Hello",target="Hallo")["rows"][0]
    assert first["timing_review"] and first["issue"]=="pronunciation_review"
    assert first["pause_shift_ms"]=={"original":[700,1200],"take":[700,1450]}
    second=call("alternate_take",id=key,revision=2,index=0,take_hash=first["take_hash"])["rows"][0]
    assert "pause_shift_ms" not in second and not second["timing_review"]
    restored=call("swap_take",id=key,revision=3,index=0,take_hash=second["take_hash"])["rows"][0]
    assert quick.take_state(restored)==quick.take_state(first)


def test_window_and_pronunciation_are_independent(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=1)["id"]
    call("add",id=key,revision=0,path="a.wav",audio=clip())
    monkeypatch.setattr(quick,"guided_reference",lambda *a:pytest.fail("missing consent"))
    windows=iter([920,919,919])
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(audio=clip(),reached_limit=False,
        window_ms=next(windows),samples=16000,rate=16000),200))
    answers=iter(["Hallo","Falsch","Hallo"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(answers))
    for rev,issue in enumerate(["","pronunciation_review","timing"],1):
        row=call("process",id=key,revision=rev,index=0,locale="en",backend="cpu",
                 source="Hello",target="Hallo",noncommercial="true")["rows"][0]
        assert row["issue"]==issue and row["timing_review"]==(rev>1)
        assert row["heard"]==("Falsch" if rev==2 else "Hallo")
        assert ("pronunciation_ranges" in row)==(rev==2)


@pytest.mark.parametrize("reason,issue",[("no_speech","no_speech"),("voice_review","transcript_review"),
                                          ("no_activity","no_activity"),
                                          ("voice_language","voice_language")])
def test_unresolved_speech_remains_editable(tmp_path,monkeypatch,reason,issue):
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    def reject(*args):
        raise ValueError(reason)
    monkeypatch.setattr(quick,"recognize_recording",reject)
    key = quick.action(server,dict(action="create",count=1))["id"]
    quick.action(server,dict(action="add",id=key,revision=0,path="radio.wav",audio=clip()))
    quick.action(server,dict(action="process",id=key,revision=1,index=0,locale="auto",backend="cpu"))
    row = quick.action(server,dict(action="open",id=key))["rows"][0]
    assert row["issue"]==issue and not row["take"] and not row.get("source_error")
    assert quick.read(tmp_path/"QuickAudio"/key,row,"source")==base64.b64decode(clip())


def test_silent_source_is_recoverable_without_asr(tmp_path,monkeypatch):
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    def unexpected(*args):
        pytest.fail("Silent input reached recognition")
    monkeypatch.setattr(quick,"recognize_recording",unexpected)
    key = call("create",count=1)["id"]
    silent = base64.b64decode(clip())[:44]+bytes(32000)
    encoded = base64.b64encode(silent).decode()
    call("add",id=key,revision=0,path="scene/a.wav",audio=encoded)
    saved = call("process",index=0,id=key,revision=1,locale="auto",backend="cpu")
    row = saved["rows"][0]
    assert row["source_error"] and row["issue"]=="digital_silence" and not row["take"]
    assert call("open",id=key)==saved
    with pytest.raises(ValueError,match="digital_silence"):
        call("repair",id=key,index=0,revision=2,audio=encoded)
    quiet = silent[:-2]+b"\x01\x00"
    fixed = call("repair",id=key,index=0,revision=2,audio=base64.b64encode(quiet).decode())
    root = tmp_path/"QuickAudio"/key
    assert quick.read(root,fixed["rows"][0],"original")==silent
    assert quick.read(root,fixed["rows"][0],"source")==quiet


def test_repair_only_unreadable_original(tmp_path):
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key = call("create",count=1)["id"]
    short = io.BytesIO()
    with wave.open(short,"wb") as out:
        out.setparams((1,2,16000,0,"NONE","NONE"))
        out.writeframes(b"x"*3200)
    broken = base64.b64encode(short.getvalue()).decode()
    call("add",id=key,revision=0,path="scene/a.wav",audio=broken)
    def repair(revision,audio):
        return call("repair",id=key,index=0,revision=revision,audio=audio,compact=True)
    with pytest.raises(ValueError,match="invalid_selection"):
        repair(1,clip())
    job = call("process",index=0,id=key,revision=1,locale="auto",backend="cpu",
               role="Guard",direction="whisper",target="Hallo")
    row = job["rows"][0]
    assert row["source_error"] and row["issue"]=="voice_length"
    with pytest.raises(ValueError,match="voice_length"):
        repair(2,broken)
    with pytest.raises(ValueError,match="stale"):
        repair(1,clip())
    assert call("open",id=key)==job
    repaired = repair(2,clip())
    assert repaired["revision"]==3 and repaired["index"]==0
    current = repaired["row"]
    assert current==call("open",id=key)["rows"][0]
    assert all(current[k]==row[k] for k in ("path","role","direction","target"))
    assert not current.get("source_error") and not current["take"]
    folder = tmp_path/"QuickAudio"/key
    assert quick.read(folder,current,"original")==short.getvalue()
    assert quick.read(folder,current,"source")==base64.b64decode(clip())
    with pytest.raises(ValueError,match="invalid_selection"):
        repair(3,clip())


@pytest.mark.parametrize("enabled",[False,True])
def test_exact_reuse_is_local_and_preserves_every_output(tmp_path,monkeypatch,enabled):
    model=SimpleNamespace(lock=threading.Lock(),benchmark_target=lambda:("fixture","a"*64,"q3"))
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=model,
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    calls=[]
    def render(*args):
        calls.append(args[2])
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,model_sha256="a"*64),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
    key=call("create",count=9,locale="en")["id"]
    edits=[]
    for i in range(9):
        name=f"room/{i}.wav" if i<8 else "elsewhere/8.wav"
        call("add",id=key,revision=i,path=name,audio=clip())
        edits.append(dict(index=i,source="Hello",target="Hallo",role="Guide" if i==4 else "Guard",
                          voice=i,direction="whisper" if i==3 else "auto",
                          effect="phone" if i==6 else "none",source_locale="batch"))
    saved=call("save_edits",id=key,revision=9,locale="en",backend="cpu",edits=edits)
    call("run_batch",id=key,revision=saved["revision"],locale="en",backend="cpu",reuse_exact=enabled)
    server.quick_batch.worker.join(10)
    assert server.quick_batch.snapshot()["state"]=="finished"
    rows=call("open",id=key)["rows"]
    assert len({r["take_file"] for r in rows})==9
    reused={i:r["reused_from"] for i,r in enumerate(rows) if "reused_from" in r}
    assert reused==({2:1,7:1} if enabled else {})
    assert len(calls)==9-len(reused)
    for row in rows:
        assert quick.read(tmp_path/"QuickAudio"/key,row,"take")==base64.b64decode(clip())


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


def test_quick_source_catalog(tmp_path):
    from said.text.print_translation import SOURCES,source_key
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    result=quick.action(server,dict(action="list"))
    languages=result["source_languages"]
    assert len(languages)==len(set(languages))==98
    for code in languages:
        assert quick.batch_options(dict(locale=code))== (code,"cpu")
        assert code=="de" or source_key(code) in SOURCES
    assert set(result["parakeet_languages"])<=set(languages)
    assert "ru" in result["parakeet_languages"] and "ja" not in result["parakeet_languages"]
    assert SOURCES[source_key("zh-Hant")]=="zho_Hant" and SOURCES[source_key("zh")]=="zho_Hans"
    with pytest.raises(ValueError,match="invalid_selection"):
        quick.batch_options(dict(locale="la"))


@pytest.mark.parametrize("tag,expected,model",[
    ("cmn","zh","zho_Hans"), ("cmn_TW","zh-Hant","zho_Hant"),
    ("zh-cmn-Hans-HK","zh","zho_Hans"), ("ZH-Hant-CN","zh-Hant","zho_Hant"),
    ("zh-yue-HK","yue","yue_Hant"), ("yue_Hant","yue","yue_Hant")])
def test_mandarin_cantonese_source_tags(tag,expected,model):
    from said.text.print_translation import SOURCES,source_key
    locale,_=quick.batch_options(dict(locale=tag))
    assert locale==expected and locale in quick.SOURCE_LANGUAGES
    assert SOURCES[source_key(tag)]==SOURCES[source_key(locale)]==model
    test_lexical_pitch(locale)
    with pytest.raises(ValueError,match="invalid_selection"):
        quick.batch_options(dict(locale=tag+"-invalid"))


def test_translation_tokens_in_both_directions():
    from said.text.print_translation import CpuTranslator,SOURCES
    model=CpuTranslator.__new__(CpuTranslator)
    model.tokenizer=SimpleNamespace(
        encode=lambda text,**kw: SimpleNamespace(tokens=[text]),
        token_to_id=lambda token: 1, decode=lambda ids,**kw:"translated")
    def translate_batch(encoded,*,target_prefix,**kw):
        assert encoded==[[source,"sample","</s>"]]
        assert target_prefix==[[target]]
        return [SimpleNamespace(hypotheses=[[target,"word"]])]
    model.model=SimpleNamespace(translate_batch=translate_batch)
    for code in SOURCES.values():
        for source,target in ((code,"deu_Latn"),("deu_Latn",code)):
            assert model.translate(["sample"],source_language=source,
                                   target_language=target)=={"sample":"translated"}
        with pytest.raises(ValueError,match="Invalid source tokens"):
            model.translate([code])
    with pytest.raises(ValueError,match="Unsupported translation direction"):
        model.translate(["sample"],source_language="rus_Cyrl",target_language="ukr_Cyrl")


def test_mixed_translation_languages(tmp_path,monkeypatch):
    from said.ui import print_workspace
    disc=DiscSession(None,tmp_path)
    server=SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    inputs=[("Merhaba","tr"),("Привіт","uk"),("こんにちは","ja"),("Salve","la")]
    spoken=iter(inputs)
    seen=[]
    def translate(lines,*,source_language):
        seen.append((lines[0],source_language))
        return {lines[0]:"Hallo"}
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(spoken))
    monkeypatch.setattr(print_workspace,"_local_translation",lambda disc,opts,fn:fn(SimpleNamespace(translate=translate)))
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(error="model_not_ready"),409))
    key=call("create",count=4,locale="en")["id"]
    for i in range(4):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    for i,(text,code) in enumerate(inputs):
        row=call("process",index=i,id=key,revision=i+4,locale="en",source_locale="auto",
                 backend="cpu",noncommercial=i<3,direction="neutral")["rows"][i]
        assert row["source"]==text and row["language"]==code
        assert row["issue"]==("model_not_ready" if i<3 else "unsupported_source")
    assert seen==[("Merhaba","tur_Latn"),("Привіт","ukr_Cyrl"),("こんにちは","jpn_Jpan")]
    saved=call("process",index=3,id=key,revision=8,locale="en",backend="cpu",target="Sei gegrüßt")
    assert saved["rows"][3]["issue"]=="model_not_ready" and saved["rows"][3]["source"]=="Salve"


def test_batch_worker_lease_expires_on_switch_and_exception():
    from said.dialogue import cascade,nemo_asr
    def worker():
        engine=object.__new__(nemo_asr.LocalEngine)
        engine.lock=threading.RLock()
        engine.process=engine.idle=None
        engine.depth=0
        engine.close=lambda:setattr(engine,"process",None)
        combined=object.__new__(cascade.Cascade)
        combined.primary=SimpleNamespace(engine=engine)
        return combined,engine
    first,a=worker()
    second,b=worker()
    with pytest.raises(RuntimeError,match="stop"):
        with cascade.recording_batch():
            with cascade._recording_scope(first):
                with a.resident():
                    a.process=object()
            assert a.process is not None and a.idle is not None and a.depth==0
            with cascade._recording_scope(object()):
                assert a.process is not None
            with cascade._recording_scope(second):
                assert a.process is None and a.idle is None
                b.process=object()
            assert b.process is not None
            raise RuntimeError("stop")
    assert b.process is None and b.idle is None and b.depth==0
    with cascade._recording_scope(first):
        assert a.depth==0


def test_mixed_recordings_share_whisper_until_model_changes(tmp_path,monkeypatch):
    from said.core import model_setup
    from said.dialogue import asr_backend, cascade, speech_windows
    model=tmp_path/"model.bin"
    model.write_bytes(b"first")
    primary=tmp_path/"first.nemo"
    primary.write_bytes(b"primary")
    monkeypatch.setattr(model_setup,"configured_parakeet",lambda:primary)
    monkeypatch.setattr(model_setup,"configured_faster_whisper_directory",lambda:tmp_path)
    monkeypatch.setattr(asr_backend,"BACKEND","standalone-1")
    monkeypatch.setattr(speech_windows,"islands",lambda *a,**kw:[(0,16000)])
    loaded=[]
    def answer(word):
        return dict(text=word,language="en",words=[dict(text=word,start_sample=0,end_sample=16000)])
    class Whisper:
        identity="whisper"
        def __init__(self,path,**kwargs):
            assert path==tmp_path
            loaded.append("whisper")
        def __call__(self,job,window):
            assert job.locale=="auto"
            return answer("Wait")
    from said.dialogue import parakeet
    class Primary:
        identity="primary"
        def __init__(self,path):
            assert path==primary
            loaded.append("parakeet")
        def transcribe(self,window,locale,ffmpeg):
            assert locale=="de"
            return [dict(text="Warte",words=[dict(text="Warte",start_seconds=0,end_seconds=1)])]
    monkeypatch.setattr(cascade.spoken_reference,"Recognizer",Whisper)
    monkeypatch.setattr(parakeet,"Parakeet",Primary)
    session=SimpleNamespace()
    raw=base64.b64decode(clip())
    for _ in range(3):
        assert cascade.recognize_recording(session,raw,"auto")==("Wait","en")
        assert cascade.recognize_recording(session,raw,"de")=="Warte"
    with cascade.recording_word_times() as starts:
        assert cascade.recognize_recording(session,raw,"de")=="Warte"
    assert starts==[("Warte",0)]
    row=dict(target="Hallo",duration_ms=1000)
    quick.check_pronunciation(session,row,raw)
    assert row["mismatch_jumps"]==[[0,0,5]]
    row["target"]="Warte"
    quick.check_pronunciation(session,row,raw)
    assert "mismatch_jumps" not in row
    assert loaded==["whisper","parakeet"]
    primary.write_bytes(b"new primary")
    assert cascade.recognize_recording(session,raw,"de")=="Warte"
    assert loaded==["whisper","parakeet","parakeet"]
    model.write_bytes(b"second model")
    assert cascade.recognize_recording(session,raw,"auto")==("Wait","en")
    assert loaded==["whisper","parakeet","parakeet","whisper"]
    assert cascade.recognize_recording(session,raw,"de")=="Warte"
    assert loaded[-1]=="parakeet"
    primary=None
    assert cascade.recognize_recording(session,raw,"auto")==("Wait","en")
    monkeypatch.setattr(model_setup,"configured_faster_whisper_directory",lambda:None)
    with pytest.raises(ValueError,match="speech_setup"):
        cascade.recognize_recording(session,raw,"auto")


def test_auto_activity_precedes_model_and_keeps_quiet_speech(tmp_path,monkeypatch):
    from said.core import model_setup
    from said.dialogue import asr_backend, cascade, speech_windows
    (tmp_path/"model.bin").write_bytes(b"fixture")
    monkeypatch.setattr(model_setup,"configured_parakeet",lambda:None)
    monkeypatch.setattr(model_setup,"configured_faster_whisper_directory",lambda:tmp_path)
    monkeypatch.setattr(asr_backend,"BACKEND","standalone-1")
    calls=[]
    def islands(pcm,*,recognizer_defaults):
        assert recognizer_defaults and len(pcm)==32000
        return [(0,16000)] if pcm[0]==1 else []
    monkeypatch.setattr(speech_windows,"islands",islands)
    def factory(model):
        calls.append(model)
        return lambda job,window:dict(text="Wait",language="en",
            words=[dict(text="Wait",start_sample=0,end_sample=16000)])
    monkeypatch.setattr(cascade,"recognizer",factory)
    session=SimpleNamespace()
    raw=base64.b64decode(clip())
    quiet=raw[:44]+b"\x01\0"*16000
    noise=raw[:44]+b"\x02\0"*16000
    with pytest.raises(ValueError,match="no_activity"):
        cascade.recognize_recording(session,noise,"auto")
    assert calls==[]
    assert cascade.recognize_recording(session,quiet,"auto")==("Wait","en")
    with pytest.raises(ValueError,match="no_activity"):
        cascade.recognize_recording(session,noise,"auto")
    assert cascade.recognize_recording(session,quiet,"en")=="Wait"
    assert cascade.recognize_recording(session,quiet,"auto")==("Wait","en")
    assert calls==[tmp_path]


def short_recognizer(tmp_path,monkeypatch):
    import hashlib
    from said.dialogue import asr_backend, spoken_reference as spoken
    model = tmp_path/"model.bin"
    model.write_bytes(b"fixture")
    decoder = tmp_path/"decoder"
    decoder.write_bytes(b"test")
    monkeypatch.setattr(spoken,"which",lambda _:str(decoder))
    monkeypatch.setattr(spoken,"version",lambda _:"fixture")
    monkeypatch.setattr(asr_backend,"BACKEND","standalone-1")
    monkeypatch.setattr(asr_backend,"resolve_faster_whisper_model",lambda p:p)
    monkeypatch.setattr(asr_backend,"faster_whisper_artifact_hashes",
                        lambda p,h:{"model":hashlib.sha256((p/"model.bin").read_bytes()).hexdigest()})
    return spoken.Recognizer(tmp_path),model,decoder


def test_short_recording_reuse_checks_audio_language_and_model(tmp_path,monkeypatch):
    import hashlib
    from said.dialogue import spoken_reference as spoken
    engine,model,decoder=short_recognizer(tmp_path,monkeypatch)
    calls=[]
    def transcribe(path,language,**options):
        calls.append((language,options.get("detect_language")))
        word=SimpleNamespace(text="Wait",start_seconds=0,end_seconds=.5)
        return [SimpleNamespace(text="Wait",words=[word],detected_language="en")]
    engine.engine=SimpleNamespace(transcribe_window=transcribe)
    def hear(name,raw,locale="auto",detect=True):
        path=tmp_path/name
        path.write_bytes(raw)
        window=spoken.pcm_window(path,hashlib.sha256(raw).hexdigest(),{})
        job=SimpleNamespace(locale=locale,detect_language=detect)
        return engine._transcribe(job,window,SimpleNamespace(step=lambda _:None))
    raw=base64.b64decode(clip())
    first=hear("first.wav",raw)
    first["words"][0]["text"]="edited"
    assert hear("second.wav",raw)["words"][0]["text"]=="Wait"
    assert len(calls)==1
    hear("changed.wav",raw[:-2]+b"xx")
    hear("fixed.wav",raw,"en")
    hear("other.wav",raw,"en",False)
    assert len(calls)==4
    model.write_bytes(b"replacement")
    with pytest.raises(ValueError,match="ASR model changed"):
        hear("copy.wav",raw)
    model.write_bytes(b"fixture")
    decoder.write_bytes(b"replacement decoder")
    with pytest.raises(ValueError,match="audio decoder changed"):
        hear("copy.wav",raw)
    assert len(calls)==4


@pytest.mark.parametrize("reason",["voice_language","voice_review","no_activity"])
def test_review_reuse_is_verified_and_batch_local(tmp_path,monkeypatch,reason):
    from said.core import model_setup
    from said.dialogue import cascade, speech_windows
    engine,model,decoder=short_recognizer(tmp_path,monkeypatch)
    monkeypatch.setattr(model_setup,"configured_parakeet",lambda:None)
    monkeypatch.setattr(model_setup,"configured_faster_whisper_directory",lambda:tmp_path)
    monkeypatch.setattr(cascade,"recognizer",lambda *a:engine)
    monkeypatch.setattr(speech_windows,"islands",lambda *a,**kw:[(0,16000)])
    calls=[]
    def transcribe(path,language,**options):
        calls.append(language)
        raise ValueError("speech_setup" if len(calls)<3 else reason)
    engine.engine=SimpleNamespace(transcribe_window=transcribe)
    session=SimpleNamespace()
    raw=base64.b64decode(clip())
    def check(error,audio=raw,locale="auto"):
        with pytest.raises(ValueError,match=error):
            cascade.recognize_recording(session,audio,locale)
    with cascade.recording_batch():
        check("speech_setup")
        check("speech_setup")
        check(reason)
        check(reason)
        assert calls==["auto"]*3
        check(reason,locale="en")
        check(reason,raw[:-2]+b"xx")
        assert calls==["auto"]*3+["en","auto"]
        with cascade.recording_batch():
            check(reason)
            check(reason)
        check(reason)
        assert len(calls)==6
        model.write_bytes(b"replacement")
        check("ASR model changed")
        model.write_bytes(b"fixture")
        decoder.write_bytes(b"replacement decoder")
        check("audio decoder changed")
        decoder.write_bytes(b"test")
        assert len(calls)==6
    with cascade.recording_batch():
        check(reason)
        check(reason)
    check(reason)
    check(reason)
    assert len(calls)==9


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
    for probability in (.2,float("nan"),1.1):
        fake.language_probability = probability
        with pytest.raises(ValueError,match="voice_language"):
            run("auto")
    fake.duration_after_vad=0
    with pytest.raises(ValueError,match="no_activity"):
        run("auto")
    fake.duration_after_vad=1
    fake.language_probability=.91
    weak = SimpleNamespace(**vars(span))
    engine.model.transcribe=lambda *a,**kw: (iter([span,weak]),fake)
    for weak.no_speech_prob,weak.avg_logprob in ((.6,0),(.1,-1),(float("nan"),0)):
        with pytest.raises(ValueError,match="voice_review"):
            run("auto")
    weak.no_speech_prob,weak.avg_logprob=.1,-.2
    assert len(run("auto"))==2


def test_direction_is_scoped():
    from said.native.runtime import scene_direction
    ref = dict(scene=True,pcm=base64.b64encode(bytes(32000)).decode())
    assert scene_direction(dict(ref,direction="whisper"),"Hallo")[0] == "<whisper>Hallo</whisper>"
    assert scene_direction(dict(ref,direction="emphasis"),"Hallo")[0] == "<emphasis>Hallo</emphasis>"
    assert scene_direction(dict(ref,direction="joy"),"Hallo")[1]["delivery"] == "joy"
    assert scene_direction(dict(ref,direction="neutral"),"Hallo")[0] == "Hallo"

def test_per_line_language_and_take_verification(tmp_path,monkeypatch):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key = call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    calls = []
    def recognize(disc,audio,language):
        calls.append(language)
        if language=="de":
            raise ValueError("speech_setup")
        return "Bonjour"
    def translate(audio,source,target,language,context):
        calls.append(("translate",source,language))
        return source,"Hallo"
    def render(*args):
        calls.append("render")
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(disc,"_prepare_line",translate)
    options=dict(id=key,index=0,locale="en",backend="cpu")
    with pytest.raises(ValueError,match="invalid_selection"):
        call("process",**options,revision=2,source_locale="unknown")
    first = call("process",**options,revision=2,source_locale="fr")
    assert first["rows"][0]["issue"]=="translation_consent"
    doc = call("process",**options,revision=3,noncommercial=True)
    row = doc["rows"][0]
    assert doc["locale"]=="en" and row["language"]==row["source_locale"]=="fr"
    assert row["check_pending"] and row["take"] and row["issue"]=="speech_setup"
    assert calls==["fr",("translate","Bonjour","fr"),"render","de"]
    with pytest.raises(ValueError,match="stale"):
        call("check_take",id=key,index=0,revision=3)
    with pytest.raises(ValueError,match="invalid_selection"):
        call("check_take",id=key,index=1,revision=4)
    take = Path(doc["output"]).parent/row["take_file"]
    saved = take.read_bytes()
    take.write_bytes(saved+b"x")
    with pytest.raises(ValueError,match="stale"):
        call("check_take",id=key,index=0,revision=4)
    assert call("open",id=key)==doc
    take.write_bytes(saved)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo!")
    checked=call("check_take",id=key,index=0,revision=4,compact=True)["row"]
    assert checked["heard"]=="Hallo!" and not checked["issue"] and "check_pending" not in checked
    assert checked["take_hash"]==row["take_hash"] and checked["take_file"]==row["take_file"]
    assert "previous_file" not in checked and calls.count("render")==1
    assert call("open",id=key)["rows"][1]==first["rows"][1]
    with pytest.raises(ValueError,match="invalid_selection"):
        call("check_take",id=key,index=0,revision=5)
    cleared=call("process",**options,revision=5,source_locale="batch")
    assert cleared["rows"][0]["language"]=="en" and "source_locale" not in cleared["rows"][0]
    assert cleared["rows"][0]["target"]=="Hallo"


@pytest.mark.parametrize("detected_pair,expected_pair",[
    (["sv","en"],["sv","en"]),
    (["cmn-TW","zh-yue-HK"],["zh-Hant","yue"])])
def test_batch_switch_to_auto_survives_pause(tmp_path,monkeypatch,detected_pair,expected_pair):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    server.quick_batch=quick.QuickBatch()
    key = call("create",count=3,locale="fr")["id"]
    for i in range(3):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    edits=[dict(index=i,source=f"edited {i}",target="Hallo",role="",voice=i,
                effect="none",direction="auto",source_locale="ja" if i==2 else "batch")
           for i in range(3)]
    call("save_edits",id=key,revision=3,locale="fr",backend="cpu",edits=edits)
    detected=iter([None,*detected_pair])
    def recognize(disc,audio,language):
        if language=="de":
            return "Hallo"
        assert language=="auto"
        code=next(detected)
        if not code:
            raise ValueError("speech_setup")
        return "raw",code
    rendered=[]
    def render(*args):
        rendered.append(args[-1]["source_locale"])
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",render)
    for expected in ["paused","finished"]:
        doc=call("open",id=key)
        call("run_batch",id=key,revision=doc["revision"],locale="auto",backend="cpu")
        server.quick_batch.worker.join(10)
        assert server.quick_batch.snapshot()["state"]==expected
    rows=call("open",id=key)["rows"]
    assert rendered==[*expected_pair,"ja"]
    assert [r["source"] for r in rows]==[e["source"] for e in edits]
    assert [r.get("detected_language") for r in rows]==[*expected_pair,None]


@pytest.mark.parametrize("pause",[False,True])
def test_role_pilot_language_is_local(tmp_path,monkeypatch,pause):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=3,locale="fr")["id"]
    for i in range(3):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    edits=[dict(index=i,source=f"edited {i}",target="Hallo",role="Guide" if i==1 else "Guard",
                voice=i,effect="none",direction="auto",source_locale="batch") for i in range(3)]
    call("save_edits",id=key,revision=3,locale="fr",backend="cpu",edits=edits)
    before=call("open",id=key)
    def recognize(disc,audio,language):
        if language=="de":
            return "Hallo"
        assert language=="auto"
        if pause:
            raise ValueError("speech_setup")
        return "raw","ja"
    def render(*args):
        assert args[-1]["source_locale"]=="ja"
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",render)
    call("pilot_batch",id=key,revision=before["revision"],locale="auto",backend="cpu",indices=[1])
    server.quick_batch.worker.join(10)
    assert server.quick_batch.snapshot()["state"]==("paused" if pause else "sampled")
    after=call("open",id=key)
    assert after["locale"]==before["locale"]=="fr"
    assert after["rows"][::2]==before["rows"][::2]
    selected=after["rows"][1]
    assert selected["source"]=="edited 1" and selected["source_locale"]=="auto"
    assert selected["language"]==("auto" if pause else "ja")
    assert bool(selected.get("take"))== (not pause)


@pytest.mark.parametrize("detected",["en","ja"])
def test_selective_auto_detects_before_rerender(tmp_path,monkeypatch,detected):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(action,**kw):
        return quick.action(server,dict(action=action,**kw))
    key=call("create",count=1)["id"]
    call("add",id=key,revision=0,path="one.wav",audio=clip())
    refs=[]
    def render(*args):
        refs.append(args[-1]["source_locale"])
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    calls=[]
    def recognize(disc,audio,language):
        calls.append(language)
        return ("raw",detected) if language=="auto" else "Anders"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    options=dict(id=key,index=0,locale="en",backend="cpu")
    first=call("process",**options,revision=1,source="edited",target="Hallo")["rows"][0]
    saved=call("set_review",id=key,index=0,revision=2,reviewed=True,take_hash=first["take_hash"])["rows"][0]
    call("process",**options,revision=3,role="Guard",source_locale="auto",edited_only=True,single_line=True)
    row=call("open",id=key)["rows"][0]
    assert row["language"]==row["detected_language"]==detected
    assert (row["source"],row["target"],row["role"],row["source_locale"])==("edited","Hallo","Guard","auto")
    if detected=="en":
        assert refs==["en"] and calls==["de","auto"]
        assert quick.take_state(row)==quick.take_state(saved) and "previous_file" not in row
        def unavailable(*args):
            raise ValueError("speech_setup")
        with monkeypatch.context() as missing:
            missing.setattr(quick,"recognize_recording",unavailable)
            with pytest.raises(ValueError,match="speech_setup"):
                call("process",**options,revision=4,source="",source_locale="en",single_line=True)
            assert call("open",id=key)["rows"][0]==row
        forced=call("process",**options,revision=4,single_line=True,edited_only=False)["rows"][0]
        assert refs==["en","en"] and forced["previous_file"]==row["take_file"]
        assert forced["take_file"]!=row["take_file"]
    else:
        assert refs==["en","ja"] and calls==["de","auto","de"]
        assert row["previous_file"]==first["take_file"] and "reviewed_hash" not in row


def test_saved_auto_retries_detection_after_reopen(tmp_path,monkeypatch):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key = call("create",count=1)["id"]
    call("add",id=key,revision=0,path="one.wav",audio=clip())
    options=dict(id=key,locale="en",backend="cpu")
    edit=dict(index=0,source="edited",target="Hallo",role="",voice=0,
              effect="none",direction="auto",source_locale="fr")
    call("save_edits",**options,revision=1,edits=[edit])
    call("save_edits",**options,revision=2,edits=[dict(edit,source_locale="auto")])
    calls=[]
    def recognize(disc,audio,language):
        calls.append(language)
        if len(calls)==1:
            raise ValueError("speech_setup")
        return "raw", "sv"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",lambda *a: (dict(error="model_not_ready"),409))
    call("process",**options,revision=3,index=0)
    row=call("open",id=key)["rows"][0]
    assert row["issue"]=="speech_setup" and row["language"]=="auto"
    row=call("process",**options,revision=4,index=0)["rows"][0]
    assert (row["language"],row["source"],row["target"])==("sv","edited","Hallo")
    assert calls==["auto","auto"]


def test_auto_after_manual_language_keeps_edits(tmp_path,monkeypatch):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key = call("create",count=1)["id"]
    call("add",id=key,revision=0,path="one.wav",audio=clip())
    options=dict(id=key,index=0,locale="en",backend="cpu")
    calls=[]
    def recognize(disc,audio,language):
        calls.append(language)
        return "raw", "ja"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",lambda *a: (dict(error="model_not_ready"),409))
    call("process",**options,revision=1,source="edited",target="Hallo")
    for rev,override,expected in [(2,"auto","ja"),(3,"fr","fr"),(4,"auto","ja")]:
        row=call("process",**options,revision=rev,source_locale=override)["rows"][0]
        assert (row["language"],row["source"],row["target"])==(expected,"edited","Hallo")
        assert row["detected_language"]=="ja"
    for rev,tag,expected in [(5,"cmn-TW","zh-Hant"),(6,"zh-yue-HK","yue")]:
        call("process",**options,revision=rev,source_locale=tag)
        reopened=call("open",id=key)
        row=reopened["rows"][0]
        assert reopened["locale"]=="en" and row["source_locale"]==row["language"]==expected
        assert (row["source"],row["target"])==("edited","Hallo")
    assert calls==["auto"]


@pytest.mark.parametrize("detected,expected",[("en","en"),("cmn_TW","zh-Hant"),("zh-yue-HK","yue")])
def test_translation_consent_preserves_transcript(tmp_path,monkeypatch,detected,expected):
    disc = DiscSession(None,tmp_path)
    server = SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    key = quick.action(server,dict(action="create",count=1))["id"]
    quick.action(server,dict(action="add",id=key,revision=0,path="one.wav",audio=clip()))
    calls = []
    def recognize(*args):
        calls.append("asr")
        return "Hello",detected
    def translate(*args):
        assert args[3]==expected
        calls.append("mt")
        return "Hello","Hallo"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(disc,"_prepare_line",translate)
    monkeypatch.setattr(quick,"render_preview",lambda *args: (dict(error="model_not_ready"),409))
    data = dict(action="process",id=key,revision=1,index=0,locale="auto",backend="cpu")
    for value in (False,"true"):
        row = quick.action(server,dict(data,noncommercial=value))["rows"][0]
        data["revision"] += 1
        assert (row["issue"],row["source"],row["language"]) == ("translation_consent","Hello",expected)
        assert row["detected_language"]==expected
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
    comparison={}
    assert translate_dialogue(model,"The bank.","eng_Latn",("At the river.","Am Fluss."),
                              comparison=comparison) == expected
    assert comparison=={"standalone":"Die Bank."}


@pytest.mark.parametrize("failure",[RuntimeError,OSError])
@pytest.mark.parametrize("step",["source","pair","back"])
def test_adjacent_translation_keeps_completed_line_on_optional_failure(failure,step):
    from said.text.print_translation import translate_dialogue
    def translate(texts,*,source_language,**kwargs):
        text,=texts
        phase="back" if source_language=="deu_Latn" else "pair" if "|||" in text else "source"
        if phase==step:
            raise failure("translator unavailable")
        return {text:{"source":"Die Bank.","pair":"Am Fluss. ||| Das Ufer.","back":"The bank."}[phase]}
    args=(SimpleNamespace(translate=translate),"The bank.","eng_Latn",("At the river.","Am Fluss."))
    if step=="source":
        with pytest.raises(failure,match="translator unavailable"):
            translate_dialogue(*args)
    else:
        assert translate_dialogue(*args)=="Die Bank."


def test_save_edits_atomic_linked_and_selective(tmp_path,monkeypatch):
    disc=DiscSession(None,tmp_path)
    server=SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    assert call("list")["save_edits"]
    key=call("create",count=4)["id"]
    for i in range(4):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    calls=[]
    def render(server,setup,text,backend,current,ref):
        calls.append((text,ref["direction"]))
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a: "Hallo")
    for i in range(4):
        before=call("process",index=i,id=key,revision=i+4,locale="de",backend="cpu",
                    voice=0 if i==1 else i,source="Hallo",target="Hallo")
    assert len(calls)==4
    def line(i,**fields):
        return dict(index=i,source="Hallo",target="Hallo",role="",voice=i,
                    effect="none",direction="auto",source_locale="batch")|fields
    edits=[line(0,source="Hallo!",direction="whisper"),line(2,role="Guard"),
           line(3,target="Alles gut",effect="radio",voice=2,source_locale="de")]
    args=dict(id=key,revision=8,locale="de",backend="cpu",edits=edits)
    for invalid in (dict(revision=7),dict(edits=[]),dict(edits=edits+[edits[0]]),
                    dict(edits=edits+[line(1,voice=99)]),dict(edits=edits+[line(1,direction="bad")])):
        with pytest.raises(ValueError):
            call("save_edits",**(args|invalid))
        assert call("open",id=key)==before
    for changes in ([line(0,source="   ")],[line(2,voice=3),line(3,source="")],
                    [line(3,source=""),line(2,voice=3)]):
        with pytest.raises(ValueError,match="voice_in_use"):
            call("save_edits",**(args|dict(edits=changes)))
        assert call("open",id=key)==before
    assert call("preview_edits",**args)==dict(id=key,revision=8,affected=[0,1,3])
    assert call("preview_edits",**(args|dict(edits=[edits[1]])))["affected"]==[]
    # A pinned language with the same resolved value leaves the take valid.
    pinned=line(2,source_locale="de")
    assert call("preview_edits",**(args|dict(edits=[pinned])))["affected"]==[]
    # Only the edited, inheriting line changes when the batch language changes.
    mixed=[line(0,role="Guard"),pinned]
    assert call("preview_edits",**(args|dict(locale="ja",edits=mixed)))["affected"]==[0]
    assert call("preview_edits",**(args|dict(locale="auto",edits=mixed)))["affected"]==[0]
    with pytest.raises(ValueError,match="stale"):
        call("preview_edits",**(args|dict(revision=7)))
    assert call("open",id=key)==before and len(calls)==4
    saved=call("save_edits",**args)
    assert saved==call("open",id=key) and saved["revision"]==9 and len(calls)==4
    a,b,c,d=saved["rows"]
    assert c==before["rows"][2]|{"role":"Guard"}
    assert a["direction"]=="whisper" and b["issue"]=="voice_pending"
    assert d["voice"]==2 and d["source_locale"]=="de" and d["effect"]=="radio"
    for i in (0,1,3):
        assert not saved["rows"][i]["take"]
        assert call("listen",id=key,index=i,kind="previous",revision=9)["audio"]==clip()
    with pytest.raises(ValueError):
        call("export",id=key,revision=9)
    again=call("process",id=key,index=0,revision=9,locale="de",backend="cpu")
    assert calls[4:]==[("Hallo","whisper")]
    assert again["rows"][1:]==saved["rows"][1:]
    detached=call("save_edits",**(args|dict(revision=10,edits=[line(0,source=""),line(1)])))
    assert not detached["rows"][0]["source"] and detached["rows"][1]["voice"]==1
    pinned_doc=call("save_edits",**(args|dict(revision=11,edits=[pinned])))
    assert pinned_doc["rows"][2]==before["rows"][2]|{"source_locale":"de","role":""}
    inherited=call("process",id=key,index=2,revision=12,locale="de",backend="cpu",
                   source_locale="batch",single_line=True,edited_only=True)
    assert inherited["rows"][2]["take"] and "source_locale" not in inherited["rows"][2]
    assert len(calls)==5
    changed=call("process",id=key,index=2,revision=13,locale="ja",backend="cpu",
                 source_locale="batch",single_line=True,edited_only=True)
    assert len(calls)==6 and changed["rows"][2]["language"]=="ja"
    assert changed["rows"][:2]==inherited["rows"][:2] and changed["rows"][3]==inherited["rows"][3]


def test_translation_preview_keeps_receipt_and_respects_boundaries(tmp_path,monkeypatch):
    disc=DiscSession(None,tmp_path)
    server=SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    assert call("list")["translation_preview"]
    key=call("create",count=3)["id"]
    for i in range(3):
        doc=call("add",id=key,revision=i,path=f"scene/{i}.wav",audio=clip())
    rows=doc["rows"]
    rows[0].update(source="River",target="Fluss",language="en")
    rows[1].update(held=True,source="Ignore",target="Ignorieren",language="en")
    rows[2].update(source="Old",target="Alt",detected_language="en",language="en")
    receipt=tmp_path/"QuickAudio"/key/"project.json"
    quick.write_receipt(receipt,doc)
    before=receipt.read_bytes()
    calls=[]
    def translate(audio,source,target,locale,previous,*,comparison=None):
        if comparison is not None:
            comparison["standalone"]="Bank"
        calls.append((audio,source,target,locale,previous))
        return source,"Ufer"
    monkeypatch.setattr(disc,"_prepare_line",translate)
    def preview(**changes):
        args=dict(id=key,index=2,revision=3,locale="auto",source="Bank",noncommercial=True)
        return call("preview_translation",**{**args,**changes})
    for change in (dict(noncommercial="true"),dict(noncommercial=False),dict(source=" "),
                   dict(source="x"*401),dict(index=1),dict(index=True),dict(revision=2),dict(context="false"),
                   dict(following=True),dict(following="yes")):
        with pytest.raises(ValueError):
            preview(**change)
    assert not calls
    result=preview()
    assert result["target"]=="Ufer" and result["standalone"]=="Bank"
    assert calls==[(None,"Bank","","en",("River","Fluss"))]
    assert preview(source="No bank")["negation_checks"]==["target","standalone"]
    draft=dict(index=0,source="Sea",target="Meer")
    assert preview(context_draft=draft)["previous"]==("Sea","Meer")
    rows[1]["path"]="other/1.wav"
    quick.write_receipt(receipt,doc)
    with pytest.raises(ValueError,match="invalid_selection"):
        preview(context_draft=draft)
    rows[1]["path"]="scene/1.wav"
    quick.write_receipt(receipt,doc)
    for bad in (dict(index=1),dict(index=False),dict(source=" "),dict(target="x"*401)):
        with pytest.raises(ValueError,match="invalid_selection"):
            preview(context_draft={**draft,**bad})
    with pytest.raises(ValueError,match="invalid_selection"):
        preview(context_draft=draft,locale="fr")
    assert preview(locale="fr")["previous"] is None
    assert preview(context=False)["previous"] is None and calls[-1][-1] is None
    assert receipt.read_bytes()==before
    for barrier in (dict(path="elsewhere/noise.wav",held=True),dict(path="scene/1.wav"),
                    dict(path="scene/1.wav",language="en",source="Bad",target="X",source_error=True)):
        assert quick.adjacent_cue([rows[0],barrier,rows[2]],2,"en") is None


@pytest.mark.parametrize("pair,back,accepted",[
    ("Das Ufer. ||| Am Fluss.","The bank.",True),
    ("Das Ufer. ||| Am Fluss.","The coast.",False),
    ("Das Ufer. ||| Beim Fluss.","The bank.",False),
    ("Am Fluss. ||| Das Ufer.","The bank.",False),
    ("Das Ufer. Am Fluss.","The bank.",False),
    ("Das Ufer. ||| Am Fluss. ||| Nein.","The bank.",False),
    (None,None,False),
])
def test_following_translation_only_offers_checked_alternative(pair,back,accepted):
    from said.text.print_translation import translate_dialogue
    def translate(texts,**kwargs):
        text,=texts
        if text=="The bank. ||| At the river." and pair is None:
            raise OSError("offline")
        return {text:{"The bank.":"Die Bank.","The bank. ||| At the river.":pair,
                      "Das Ufer.":back,"Stop. ||| The bank.":"Halt. ||| Das Geldinstitut.",
                      "Das Geldinstitut.":"The bank."}[text]}
    comparison={}
    assert translate_dialogue(SimpleNamespace(translate=translate),"The bank.","eng_Latn",("Stop.","Halt."),
        comparison=comparison,following=("At the river.","Am Fluss."))=="Das Geldinstitut."
    assert comparison.get("with_following")==("Das Ufer." if accepted else None)
    assert comparison["standalone"]=="Die Bank."


def test_context_stays_within_folder_and_language():
    first = dict(path="a/1.wav",language="en",source="At the river.",target="Am Fluss.",take=True)
    rows = [first,dict(path="a/2.wav")]
    assert quick.adjacent_cue(rows,0,"en") is None
    assert quick.adjacent_cue(rows,1,"en") == ("At the river.","Am Fluss.")
    assert quick.adjacent_cue(rows,1,"fr") is None
    assert quick.adjacent_cue(rows[::-1],0,"en",1)==("At the river.","Am Fluss.")
    for change in (dict(language="fr"),dict(held=True),dict(source_error=True),dict(target=""),dict(path="b/a.wav")):
        assert quick.adjacent_cue([rows[1],first|change],0,"en",1) is None
    rows[1]["path"]="b/2.wav"
    assert quick.adjacent_cue(rows,1,"en") is None

def band_clip(low,high):
    import numpy as np
    # Fixed spectrum and phase seed, no microphone or model.
    noise=np.random.default_rng(42).standard_normal(16000)
    spectrum=np.fft.rfft(noise)
    spectrum[:low]=0
    spectrum[high:]=0
    pcm=np.rint(np.fft.irfft(spectrum)*3000).astype("<i2")
    return base64.b64decode(clip())[:44]+pcm.tobytes()


def test_channel_hints_need_audio_evidence(monkeypatch):
    import sys
    pytest.importorskip("numpy")
    narrow=band_clip(450,3100)
    assert quick.channel_hint(narrow,"lines/1.wav")=="band"
    for other in (band_clip(0,7600),band_clip(0,3000),band_clip(500,7600),
                  band_clip(0,0),band_clip(999,1000),base64.b64decode(clip())):
        assert quick.channel_hint(other,"radio/phone_1.wav") is None
    # Bass still present. Require a separate file-name cue.
    mild=band_clip(135,3200)
    assert quick.channel_hint(mild,"scene/radiator.wav") is None
    assert quick.channel_hint(mild,"scene/Radio_12.wav")=="band_path"
    mixed=bytearray(band_clip(0,7500))
    mixed[44:44+4096]=narrow[44:44+4096]
    assert quick.channel_hint(bytes(mixed),"scene/1.wav") is None
    monkeypatch.setitem(sys.modules,"numpy",None)
    assert quick.channel_hint(narrow,"radio/1.wav") is None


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


def voice_projects(server,extra=0):
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    def create(role,source,count=1):
        key=call("create",count=count,locale="de")["id"]
        for i in range(count):
            call("add",id=key,revision=i,path=role+(str(i) if i else "")+".wav",audio=clip())
        return call("save_edits",id=key,revision=count,locale="de",backend="cpu",edits=[
            dict(index=i,source=source,target=source,role=role,voice=1 if i==2 else i,direction="auto",
                 effect="none",source_locale="batch") for i in range(count)])
    return call,create("Guard","Bleib stehen"),create("Scout","Hallo",1+extra)


def test_voice_copy_is_pinned_and_independent(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    call,earlier,current=voice_projects(server)
    origin,key=earlier["id"],current["id"]
    requests=[]
    def render(*args):
        requests.append(args[-1].get("voice_prompt",{}).get("words"))
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
    before=call("process",index=0,id=key,revision=2,locale="de",backend="cpu")
    export=call("export",id=key,revision=3)
    assert requests==[None]
    info=call("voice_list",id=origin)
    assert info["voices"]==[dict(index=0,role="Guard",path="Guard.wav")]
    preview=call("preview_voice",id=origin,index=0,revision=2)
    assert preview["audio"]==clip() and preview["source"]=="Bleib stehen"
    args=dict(id=key,revision=3,origin=origin,index=0,origin_revision=2,token=preview["token"],sample_count=0)
    for change in (dict(origin=key),dict(origin="../outside"),dict(origin_revision=3),dict(index=False),
                   dict(index=-1),dict(token="changed"),dict(sample_count=1)):
        with pytest.raises(ValueError):
            call("copy_voice",**(args|change))
    assert call("open",id=key)==before
    saved=call("copy_voice",**args)
    assert saved["rows"]==before["rows"] and saved["revision"]==3 and len(saved["samples"])==1
    assert call("verify_export",id=key,revision=3,count=1)==export
    with pytest.raises(ValueError,match="duplicate"):
        call("copy_voice",**(args|dict(sample_count=1)))
    assert call("open",id=origin)==earlier
    root=tmp_path/"QuickAudio"
    (root/origin/earlier["rows"][0]["source_file"]).write_bytes(b"broken")
    with pytest.raises(ValueError,match="voice_review"):
        call("copy_voice",**(args|dict(sample_count=1)))
    assert call("listen",id=key,index=1,revision=3,kind="sample")["audio"]==clip()
    for voice in (-1,2,True):
        with pytest.raises(ValueError,match="invalid_selection"):
            call("process",id=key,index=0,revision=3,locale="de",backend="cpu",voice=voice)
    after=call("process",id=key,index=0,revision=3,locale="de",backend="cpu",voice=1)
    assert requests==[None,"Bleib stehen"] and after["rows"][0]["voice"]==1
    assert after["rows"][0]["previous_file"]==before["rows"][0]["take_file"]
    assert call("export",id=key,revision=4)["count"]==1
    (root/key/after["samples"][0]["source_file"]).write_bytes(b"broken")
    with pytest.raises(ValueError,match="voice_review"):
        call("process",id=key,index=0,revision=4,locale="de",backend="cpu",voice=1)
    assert call("open",id=key)==after and len(requests)==2


def test_full_mix_guards(tmp_path,monkeypatch):
    import shutil
    import subprocess
    from said.ui import share_clip
    if not all(shutil.which(name) for name in ("ffmpeg","ffprobe")):
        pytest.skip("media tools unavailable")
    source=tmp_path/"source"
    voice=tmp_path/"voice"
    def run(*args):
        subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi",*args],check=True)
    run("-i","sine=frequency=600:duration=1","-f","wav",str(voice))
    run("-i","testsrc2=s=128x72:r=25:d=1","-i",str(voice),"-map","0:v","-map","1:a",
        "-map","1:a","-c:v","libx264","-threads","1","-f","mp4",str(source))
    with pytest.raises(ValueError,match="layout"):
        share_clip.encode(tmp_path,dict(mode="full_mix"))
    assert not (tmp_path/"mix.mp4").exists()
    source.unlink()
    run("-i","testsrc2=s=128x72:r=25:d=1","-c:v","libx264","-threads","1","-f","mp4",str(source))
    with pytest.raises(ValueError,match="layout"):
        share_clip.encode(tmp_path,dict(mode="full_mix",start=0.1))
    # A changed packet digest must veto delivery even with the same duration and frame count.
    packets=share_clip._video_packets
    def changed(args,root):
        count,digest=packets(args,root)
        return count,digest if args[-1]==str(source) else bytes(32)
    with monkeypatch.context() as patch:
        patch.setattr(share_clip,"_video_packets",changed)
        with pytest.raises(ValueError,match="picture"):
            share_clip.encode(tmp_path,dict(mode="full_mix"))
    (tmp_path/"mix.mp4").unlink()
    assert share_clip.encode(tmp_path,dict(mode="full_mix")).is_file()
    # Existing small sharing exports remain separate.
    assert share_clip.encode(tmp_path,dict(mode="dub",mb=8)).name=="clip.mp4"


def test_full_mix_browser(tmp_path,monkeypatch):
    import os
    import shutil
    import subprocess
    from said.ui import share_clip
    from said.core.render_mark import read_export
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    if not all(shutil.which(name) for name in ("ffmpeg","ffprobe")):
        pytest.skip("media tools unavailable")
    def create(*args):
        subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi",*args],check=True)
    source=tmp_path/"scene.mp4"
    mix=tmp_path/"mix.wav"
    short=tmp_path/"short.wav"
    create("-i","testsrc2=s=128x72:r=25:d=1","-f","lavfi","-i","sine=frequency=230:duration=1",
           "-c:v","libx264","-threads","1",str(source))
    create("-i","sine=frequency=410:duration=1","-c:a","pcm_s24le",str(mix))
    create("-i","sine=frequency=410:duration=0.9",str(short))
    original=source.read_bytes()
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":700})
            page.set_default_timeout(60000)
            page.goto(server.url+"/?boot="+server.boot+"#/library")
            panel=page.locator(".share-clip")
            panel.locator("summary").click()
            panel.locator("select").first.select_option("full_mix")
            panel.locator('input[type=file]').first.set_input_files(source)
            wav=panel.locator('input[accept^=".wav"]')
            make=panel.get_by_text("Create clip",exact=True)
            save=panel.get_by_text("Save file",exact=True)
            wav.set_input_files(short)
            make.click()
            panel.get_by_text("The mix must match",exact=False).wait_for()
            assert not save.is_visible()
            wav.set_input_files(mix)
            make.click()
            save.wait_for()
            with page.expect_download() as downloaded:
                save.click()
            out=tmp_path/"verified.mp4"
            downloaded.value.save_as(out)
            assert read_export(out)["settings"]["mode"]=="full_mix"
            def args(path):
                return share_clip._probe(path)[0]
            assert share_clip._video_packets(args(source),tmp_path)==share_clip._video_packets(args(out),tmp_path)
            assert share_clip._pcm_digest(args(mix))==share_clip._pcm_digest(args(out))
            assert source.read_bytes()==original
            wav.set_input_files(short)
            assert not save.is_visible()
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


def test_voice_copy_browser(tmp_path,monkeypatch):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        call,earlier,current=voice_projects(server,extra=3)
        monkeypatch.setattr(quick,"render_preview",lambda *a:(
            dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
        monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
        current=call("process",index=3,id=current["id"],revision=5,locale="de",backend="cpu")
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":700})
            page.set_default_timeout(12000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            samples=panel.locator(".voice-samples")
            panel.get_by_text("Open unfinished batch",exact=True).first.click()
            samples.locator("summary").press("Enter")
            samples.get_by_text("Browse another batch",exact=True).click()
            samples.locator("select").first.select_option(earlier["id"])
            samples.locator("select").nth(1).select_option("0")
            pw.expect(samples).to_contain_text("Bleib stehen")
            pw.expect(samples.locator("audio")).to_have_js_property("duration",1)
            assert call("open",id=current["id"])==current
            samples.get_by_text("Copy original sample locally",exact=True).click()
            pw.expect(samples.locator("summary")).to_contain_text("1 / 32")
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).first.click()
            samples.locator("summary").press("Enter")
            samples.get_by_role("button",name="Voice sample 1 · Guard").press("Enter")
            pw.expect(samples.locator("audio")).to_have_attribute("data-kind","sample")
            line=panel.locator("details").filter(has=page.locator(":scope > summary").filter(has_text="Scout.wav"))
            line.locator(":scope > summary").press("Enter")
            voice=line.get_by_role("combobox",name="Voice",exact=True)
            pw.expect(voice).to_have_value("0")
            voice.select_option("4")
            line.get_by_text("Discard changes to this line",exact=True).click()
            pw.expect(voice).to_have_value("0")
            samples.locator("summary").press("Enter")
            samples.locator("select").select_option("Scout")
            checks=samples.get_by_role("checkbox")
            pw.expect(checks).to_have_count(2)
            checks.last.uncheck()
            samples.get_by_role("button",name="Use as draft").press("Enter")
            pw.expect(voice).to_have_value("4")
            assert call("open",id=current["id"])["rows"]==current["rows"]
            panel.get_by_text("Save edits without rendering",exact=True).click()
            pw.expect(panel.get_by_text("Save edits without rendering",exact=True)).to_be_hidden()
            updated=call("open",id=current["id"])["rows"]
            assert updated[0]["voice"]==4 and updated[1:]==current["rows"][1:]
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


def test_folder_voice_is_scoped_and_overridable(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    prompts=[]
    def render(server,setup,text,backend,current,ref):
        prompts.append(ref.get("voice_prompt",{}).get("words"))
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
    names=("A/Guard/1.wav","A/Guard/2.wav","B/Guard/1.wav","B/Guard/2.wav",
           "C.wav","D.wav","A/Guard/3.wav","A/Guard/4.wav")
    for labels,share in ((False,True),(True,False),(True,True)):
        prompts.clear()
        key=call("create",count=len(names),folder_roles=labels,folder_voice=share)["id"]
        for i,name in enumerate(names):
            call("add",id=key,revision=i,path=name,audio=clip())
        for i in range(len(names)):
            extra={"voice":i} if i==6 else {}
            change=call("process",index=i,id=key,revision=len(names)+i,locale="en",backend="cpu",
                        source=f"Line {i}",target="Hallo",compact=True,**extra)
            if labels and share:
                if i==0:
                    assert change["folder_defaults"]=={"1":0,"6":0,"7":0}
                elif i==2:
                    assert change["folder_defaults"]=={"3":2,"6":0,"7":0}
                elif i==6:
                    assert change["folder_defaults"]=={"7":0}
                elif i==7:
                    assert change["folder_defaults"]=={}
            else:
                assert "folder_defaults" not in change
        saved=call("open",id=key)
        if labels and share:
            assert [r["voice"] for r in saved["rows"]]==[0,0,2,2,4,5,6,0]
            assert prompts==[None,"Line 0",None,"Line 2",None,None,None,"Line 0"]
        else:
            assert prompts==[None]*len(names)


def test_intake_counts_and_legacy_batches(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def create(**options):
        return quick.action(server,dict(action="create",count=2,**options))
    counts=dict(empty=1,oversized=2,duplicate=3,unsupported=4)
    for malformed in (None, {}, dict(counts,path="secret.txt"),dict(counts,empty=-1),
                      dict(counts,unreadable=-1),dict(counts,unreadable=True),
                      dict(counts,empty=True),dict(counts,empty=1.5),dict(counts,empty=2**53)):
        with pytest.raises(ValueError,match="invalid_selection"):
            create(excluded=malformed)
    assert not quick.action(server,dict(action="list"))["ids"]
    assert "intake" not in create()
    key=create(excluded=counts)["id"]
    saved=quick.action(server,dict(action="open",id=key))
    assert saved["intake"]==dict(presented=12,selected=2,excluded=counts)
    mixed=dict(counts,unreadable=2)
    key=create(excluded=mixed)["id"]
    saved=quick.action(server,dict(action="open",id=key))
    assert saved["intake"]==dict(presented=14,selected=2,excluded=mixed)


def test_text_upload_keeps_stage_without_persisting_consent(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),quick_batch=quick.QuickBatch())
    for stage,field in (("transcribe","source"),("translate","target")):
        doc=quick.action(server,dict(action="create",count=2,text_stage=stage,noncommercial=True))
        key=doc["id"]
        quick.action(server,dict(action="add",id=key,revision=0,path="one.wav",audio=clip()))
        saved=quick.action(server,dict(action="open",id=key))
        assert saved[stage+"_only"] and "noncommercial" not in saved
        listing=quick.action(server,dict(action="list"))
        assert listing["text_modes"][key]==field
        assert " · 0/2 · " in listing["labels"][key]


def test_large_multilingual_receipt_remains_discoverable(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    count=call("list")["max_clips"]
    key=call("create",count=count)["id"]
    saved=call("add",id=key,revision=0,path="scene/0.wav",audio=clip())
    # Avoid quadratic file writes when simulating a full imported batch.
    saved["rows"]=[dict(saved["rows"][0],path=f"scene/{i}.wav",voice=i) for i in range(count)]
    receipt=tmp_path/"QuickAudio"/key/"project.json"
    quick.write_receipt(receipt,saved,full_snapshot=True)
    edits=[dict(index=i,source="前方の橋は通行止めです。"*33,target="Über die Brücke. "*23,
                role="旅人"*38,voice=i,direction="auto",effect="none",source_locale="ja")
           for i in range(count)]
    call("save_edits",id=key,revision=saved["revision"],locale="auto",backend="cpu",edits=edits)
    assert receipt.stat().st_size>4*1024**2
    listed=call("list")
    assert listed["unfinished_batches"]==[dict(id=key,missing=0)]
    assert listed["labels"][key].startswith("scene/0.wav")
    with receipt.open("ab") as stream:
        stream.truncate(quick.MAX_LIST_RECEIPT_BYTES+1)
    monkeypatch.setattr(quick,"read_json",lambda path:pytest.fail("oversized receipt opened"))
    oversized=call("list")
    assert oversized["ids"]==[key] and oversized["labels"][key]==key
    assert oversized["unfinished_batches"]==[]


def test_large_selection_resume_and_limit(tmp_path):
    import hashlib
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(**data):
        return quick.action(server,data)
    limit = call(action="list")["max_clips"]
    assert limit >= 1548
    digest = hashlib.sha256(base64.b64decode(clip())).hexdigest()
    selection = [dict(path=f"scene/{i}.wav",source_hash=digest) for i in range(limit)]
    with pytest.raises(ValueError,match="invalid_count"):
        call(action="create",count=limit+1)
    assert not call(action="list")["ids"]
    key = call(action="create",count=limit,selection=selection)["id"]
    call(action="add",id=key,revision=0,path="scene/0.wav",audio=clip(),compact=True)
    reopened = call(action="open",id=key)
    assert reopened["selection"] == selection
    assert reopened["revision"] == len(reopened["rows"]) == 1
    assert f"0/{limit}" in call(action="list")["labels"][key]
    with pytest.raises(ValueError,match="incomplete"):
        call(action="export",id=key,revision=1)


def test_quick_upload_retries_only_the_receipt_on_windows_reader_conflict(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    key=quick.action(server,dict(action="create",count=2))["id"]
    folder=tmp_path/"QuickAudio"/key
    receipt=folder/"project.json"
    replace=quick.os.replace
    attempts=[]
    def reader(source,target):
        if target==receipt:
            attempts.append(source)
            if len(attempts)==1:
                error=PermissionError("receipt in use")
                error.winerror=5
                raise error
        return replace(source,target)
    monkeypatch.setattr(quick.os,"replace",reader)
    saved=quick.action(server,dict(action="add",id=key,revision=0,path="A.wav",audio=clip()))
    assert len(attempts)==2 and attempts[0]==attempts[1]
    assert saved["revision"]==1 and len(saved["rows"])==1
    assert len(list((folder/"Input").iterdir()))==1
    assert quick.action(server,dict(action="open",id=key))==saved


@pytest.mark.parametrize("stage,field",[("transcribe","source"),("translate","target")])
def test_text_stage_completion_in_project_list(tmp_path,stage,field):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=2,text_stage=stage)["id"]
    doc=call("add",id=key,revision=0,path="one.wav",audio=clip())
    path=tmp_path/"QuickAudio"/key/"project.json"
    doc["rows"][0][field]="Hallo"
    quick.write_receipt(path,doc)
    assert call("list")["unfinished"]==key
    doc=call("add",id=key,revision=1,path="two.wav",audio=clip())
    assert call("list")["unfinished"]==key
    doc=call("set_hold",id=key,index=1,held=True,revision=2)
    result=call("list")
    assert result["unfinished"] is None
    assert result["completed_text"]==[dict(id=key,held=1)]
    doc=call("set_hold",id=key,index=1,held=False,revision=3)
    assert call("list")["unfinished"]==key
    doc["rows"][1][field]="Welt"
    quick.write_receipt(path,doc)
    assert call("list")["completed_text"]==[dict(id=key,held=0)]
    doc["rows"][0]["issue"]="speech_setup"
    quick.write_receipt(path,doc)
    assert call("list")["unfinished"]==key and not call("list")["completed_text"]


def test_recent_unfinished_ignores_finished_and_held_batches(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    def create(name):
        key=call("create",count=1)["id"]
        return call("add",id=key,revision=0,path=name,audio=clip())
    older=create("first.wav")
    newer=create("later.wav")
    def save(doc,**state):
        doc["rows"][0].update(state)
        quick.write_receipt(tmp_path/"QuickAudio"/doc["id"]/"project.json",doc)
    save(newer,held=True)
    assert call("list")["unfinished"]==older["id"]
    save(older,take=True)
    assert call("list")["unfinished"] is None
    save(older,check_pending=True)
    assert call("list")["unfinished"]==older["id"]
    save(older,check_pending=False,issue="speech_setup")
    assert call("list")["unfinished"]==older["id"]
    assert call("list")["review_batch"] is None
    for flags in (dict(issue="pronunciation_review"),dict(issue="ending"),
                  dict(issue="",timing_review=True),dict(timing_review=False,contour="unavailable")):
        save(older,**flags)
        assert call("list")["unfinished"] is None
        assert call("list")["review_batch"]==dict(id=older["id"],count=1)
    save(newer,held=False)
    assert call("list")["unfinished"]==newer["id"]
    assert call("list")["review_batch"]["id"]==older["id"]
    save(older,held=True)
    assert call("list")["review_batch"] is None
    save(older,held=False,contour="line")
    assert call("list")["review_batch"] is None


def test_review_resumes_after_last_decision(tmp_path,monkeypatch):
    import hashlib
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def call(op,**kw):
            return quick.action(server,dict(action=op,**kw))
        key=call("create",count=4)["id"]
        for i in range(4):
            name="long_dialogue_"*4+"line0.wav" if i==0 else f"line{i}.wav"
            doc=call("add",id=key,revision=i,path=name,audio=clip())
        folder=tmp_path/"QuickAudio"/key
        raw=base64.b64decode(clip())
        digest=hashlib.sha256(raw).hexdigest()
        for i,row in enumerate(doc["rows"]):
            row.update(take=True,take_hash=digest,take_file="Output/1/"+row["path"],
                       source="Hallo",target="Hallo",language="de",issue="pronunciation_review")
            quick.store(folder/row["take_file"],raw)
        doc["rows"][2]["issue"]=""
        receipt=folder/"project.json"
        quick.write_receipt(receipt,doc)
        def decide(index,mark):
            saved=call("open",id=key)
            call("set_review",id=key,index=index,revision=saved["revision"],
                 take_hash=digest,reviewed=mark,compact=True)
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            context=browser.new_context(locale="de-DE",viewport={"width":390,"height":844})
            def reopen(count,expected):
                before=receipt.read_bytes()
                page=context.new_page()
                try:
                    page.goto(server.url+("/?boot="+server.boot if server.boot else "/"))
                    panel=page.locator(".quick-audio")
                    panel.get_by_role("button",name=f"Zeile zur Prüfung öffnen ({count})",exact=True).click()
                    pw.expect(panel.locator("summary").filter(has_text=f"line{expected}.wav").last).to_be_focused()
                    assert receipt.read_bytes()==before
                finally:
                    page.close()
            decide(1,True)
            reopen(2,3)
            newer=call("create",count=1)["id"]
            second=call("add",id=newer,revision=0,path="recent.wav",audio=clip())
            second["rows"][0].update(take=True,take_hash=digest,take_file="Output/1/recent.wav",
                                     source="Hallo",target="Hallo",language="de",issue="pronunciation_review")
            second_folder=tmp_path/"QuickAudio"/newer
            quick.store(second_folder/"Output/1/recent.wav",raw)
            quick.write_receipt(second_folder/"project.json",second)
            listed=call("list")
            assert listed["review_batches"]==[dict(id=newer,count=1),dict(id=key,count=2)]
            assert listed["review_batch"]==listed["review_batches"][0]
            before=receipt.read_bytes()
            page=context.new_page()
            try:
                page.goto(server.url+"/")
                panel=page.locator(".quick-audio")
                older=panel.get_by_label("Weitere Stapel zur Prüfung",exact=True)
                pw.expect(older).to_be_visible()
                pw.expect(older.locator("option")).to_have_count(2)
                pw.expect(older.locator("option").last).to_contain_text("line0.wav")
                pw.expect(older.locator("option").last).to_contain_text("(2)")
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.locator("#language").select_option("en")
                pw.expect(panel.get_by_label("More batches to review",exact=True)).to_be_visible()
                page.locator("#language").select_option("de")
                older.select_option(key)
                pw.expect(panel.locator("summary").filter(has_text="line3.wav").last).to_be_focused()
                assert receipt.read_bytes()==before
            finally:
                page.close()
            call("set_review",id=newer,revision=second["revision"],index=0,take_hash=digest,reviewed=True)
            assert call("list")["review_batches"]==[dict(id=key,count=2)]
            decide(3,True)
            reopen(1,0)
            decide(1,False)
            reopen(2,1)
            saved=call("open",id=key)
            saved["rows"][1]["take_hash"]="f"*64
            quick.write_receipt(receipt,saved)
            reopen(2,0)
        finally:
            browser.close()
            server.shutdown()
            worker.join()


def test_review_is_bound_to_the_actual_take(tmp_path):
    import hashlib
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=1)["id"]
    doc=call("add",id=key,revision=0,path="a.wav",audio=clip())
    folder=tmp_path/"QuickAudio"/key
    raw=base64.b64decode(clip())
    digest=hashlib.sha256(raw).hexdigest()
    row=doc["rows"][0]
    row.update(take=True,take_hash=digest,take_file="Output/1/a.wav",issue="pronunciation_review")
    target=folder/row["take_file"]
    quick.store(target,raw)
    quick.write_receipt(folder/"project.json",doc)
    fields=dict(id=key,index=0,revision=doc["revision"],take_hash=digest,reviewed=True)
    for wrong in (dict(take_hash="f"*64),dict(reviewed=1),dict(revision=0)):
        with pytest.raises(ValueError):
            call("set_review",**(fields|wrong))
    target.write_bytes(b"changed")
    with pytest.raises(ValueError,match="stale"):
        call("set_review",**fields)
    target.write_bytes(raw)
    updated=call("set_review",**fields)
    assert call("list")["review_batch"] is None
    reviewed=updated["rows"][0]
    assert reviewed["reviewed_hash"]==digest
    quick.retire_take(reviewed)
    assert "reviewed_hash" not in reviewed


def test_selection_binds_unfinished_files(tmp_path):
    import hashlib
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(**data):
        return quick.action(server,data)
    digest = hashlib.sha256(base64.b64decode(clip())).hexdigest()
    a,b = [dict(path=n,source_hash=digest) for n in ("A.wav","B.wav")]
    for invalid in ([a], [a,a], [a,dict(b,path="a.wav")], [a,dict(b,path="../B.wav")],
                    [a,dict(b,source_hash="x")], [a,dict(b,extra="!")], None):
        with pytest.raises(ValueError):
            call(action="create",count=2,selection=invalid)
    assert not call(action="list")["ids"]
    key = call(action="create",count=2,selection=[a,b])["id"]
    assert call(action="list")["labels"][key].startswith("A.wav")
    assert call(action="list")["unfinished"]==key
    call(action="add",id=key,revision=0,path=a["path"],audio=clip())
    for name,payload in (("C.wav",clip()),("B.wav","AQ==")):
        with pytest.raises(ValueError,match="selection_changed"):
            call(action="add",id=key,revision=1,path=name,audio=payload)
    doc = call(action="open",id=key)
    assert doc["selection"]==[a,b] and doc["revision"]==1
    assert len(list((tmp_path/"QuickAudio"/key/"Input").iterdir()))==1
    done = call(action="add",id=key,revision=1,path="B.wav",audio=clip())
    assert "selection" not in done and len(done["rows"])==2
    assert call(action="open",id=key)==done


def test_translation_pass_preserves_edits_and_uses_previous_text_without_render(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    assert call("list")["translate_batch"]
    for invalid in ("render",True,1,"",["transcribe"]):
        with pytest.raises(ValueError,match="invalid_selection"):
            call("create",count=1,text_stage=invalid)
    assert not call("list")["ids"]
    key=call("create",count=6)["id"]
    for i in range(6):
        doc=call("add",id=key,revision=i,path=f"Guard/{i}.wav",audio=clip())
    rows=doc["rows"]
    rows[0].update(source="River",target="Fluss",language="en")
    rows[3].update(held=True)
    rows[4].update(take=True,issue="speech_setup",check_pending=True)
    quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",doc)
    texts=iter(["Bank","Boat","Shore"])
    seen=[]
    def translate(audio,source,target,locale,previous):
        seen.append((source,previous))
        return source,{"Bank":"Ufer","Boat":"Boot","Shore":"Küste"}[source]
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:(next(texts),"en"))
    monkeypatch.setattr(server.disc,"_prepare_line",translate)
    monkeypatch.setattr(quick,"render_preview",lambda *a:pytest.fail("unexpected render"))
    def run(revision,consent):
        call("translate_batch",id=key,revision=revision,noncommercial=consent,retry_pronunciation=True)
        server.quick_batch.worker.join(10)
        state=server.quick_batch.snapshot()
        assert state["translate_only"] and not state["retry_pronunciation"] and "export" not in state
        return state
    with pytest.raises(ValueError):
        call("translate",id=key,index=1,revision=6,noncommercial=True)
    assert run(6,"true")["state"]=="paused" and not seen
    paused=call("open",id=key)
    assert paused["translate_only"] and paused["rows"][1]["issue"]=="translation_consent"
    assert run(7,True)["state"]=="translated"
    saved=call("open",id=key)
    assert seen==[("Bank",("River","Fluss")),("Boat",("Bank","Ufer")),("Shore",None)]
    for i in (0,3,4):
        assert saved["rows"][i]==rows[i]
    assert run(10,False)["revision"]==10
    saved_list=call("list")
    assert saved_list["text_modes"]=={key:"target"}
    assert " · 4/6 · " in saved_list["labels"][key]
    assert not (tmp_path/"QuickAudio"/key/"Output").exists()


def test_fullscreen_pause_stops_between_saved_clips(tmp_path,monkeypatch):
    batch=quick.QuickBatch()
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=batch,model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    calls=[]
    def recognize(*args):
        calls.append(1)
        return "Door closed","en"
    waiting=threading.Event()
    def busy():
        if calls:
            waiting.set()
        return bool(calls)
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"fullscreen_active",busy)
    assert call("list")["fullscreen_pause"]
    monkeypatch.setattr(quick,"fullscreen_active",lambda:None)
    job=call("transcribe_batch",id=key,revision=2,fullscreen_pause=True)
    try:
        import time
        for _ in range(100):
            if batch.snapshot().get("desktop_unknown"):
                break
            time.sleep(.02)
        assert batch.snapshot()["desktop_unknown"] and not calls
        call("stop_batch",id=key,run=job["run"])
    finally:
        batch.close()
    monkeypatch.setattr(quick,"fullscreen_active",busy)
    job=call("transcribe_batch",id=key,revision=2,fullscreen_pause=True)
    try:
        assert waiting.wait(10)
        assert call("list")["active"]["fullscreen_pause"]
        with pytest.raises(ValueError,match="stale"):
            call("disable_fullscreen_pause",id=key,run="older")
        call("stop_batch",id=key,run=job["run"])
    finally:
        batch.close()
    assert batch.snapshot()["state"]=="stopped" and len(calls)==1
    saved=call("open",id=key)
    assert saved["rows"][0]["source"]=="Door closed"
    call("transcribe_batch",id=key,revision=saved["revision"])
    batch.worker.join(10)
    assert batch.snapshot()["state"]=="transcribed" and len(calls)==2


def test_transcribe_mixed_batch_then_dub_without_repeating_asr(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    assert call("list")["transcribe_batch"]
    key=call("create",count=4,folder_roles=True,folder_voice=True)["id"]
    for i in range(4):
        call("add",id=key,revision=i,path=f"Guard/{i}.wav",audio=clip())
    calls=[]
    def recognize(*args):
        calls.append(args[-1])
        if len(calls)==1:
            raise ValueError("speech_setup")
        if len(calls)==3:
            raise ValueError("no_activity")
        return "Door closed","en"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(server.disc,"_prepare_line",lambda *a:pytest.fail("unexpected translation"))
    monkeypatch.setattr(quick,"render_preview",lambda *a:pytest.fail("unexpected render"))
    def run(op,revision,**kw):
        job=call(op,id=key,revision=revision,**kw)
        server.quick_batch.worker.join(10)
        assert not server.quick_batch.worker.is_alive()
        return call("batch_status",id=key,run=job["run"])
    with pytest.raises(ValueError,match="invalid_selection"):
        call("transcribe",id=key,index=0,revision=4)
    assert run("transcribe_batch",4)["state"]=="paused"
    assert call("open",id=key)["transcribe_only"]
    result=run("transcribe_batch",5,noncommercial=True)
    assert result["state"]=="transcribed" and "export" not in result
    rows=call("open",id=key)["rows"]
    assert [r["issue"] for r in rows]==["","no_activity","",""]
    assert all(not r.get("take") and not r["target"] and "voice" not in r for r in rows)
    assert calls==["auto"]*5
    assert run("transcribe_batch",9)["revision"]==10
    assert calls==["auto"]*6
    assert run("transcribe_batch",10)["revision"]==10
    assert run("run_batch",10)["state"]=="paused"
    saved=call("open",id=key)
    assert saved["rows"][0]["issue"]=="translation_consent"
    assert not saved.get("transcribe_only") and calls==["auto"]*6
    assert not (tmp_path/"QuickAudio"/key/"Output").exists()


def test_quick_worker_lifecycle_consent_and_revision(tmp_path,monkeypatch):
    from said.ui.lifecycle import Lifecycle
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    owner=server.lifecycle=Lifecycle(server,server.model_setup)
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=2)["id"]
    call("add",id=key,revision=0,path="one.wav",audio=clip())
    with pytest.raises(ValueError,match="incomplete"):
        call("run_batch",id=key,revision=1)
    call("add",id=key,revision=1,path="two.wav",audio=clip())
    with pytest.raises(ValueError,match="stale"):
        call("run_batch",id=key,revision=1)
    calls=[]
    def recognize(*args):
        assert server.quick_batch.snapshot()["stage"]=="recognize"
        calls.append("asr")
        return "Hello","en"
    def translate(*args):
        assert server.quick_batch.snapshot()["stage"]=="translate"
        calls.append("mt")
        return "Hello","Hallo"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(server.disc,"_prepare_line",translate)
    monkeypatch.setattr(quick,"render_preview",lambda *args:(dict(error="model_not_ready"),409))
    def run(revision,consent):
        job=call("run_batch",id=key,revision=revision,noncommercial=consent)
        server.quick_batch.worker.join(10)
        assert not server.quick_batch.worker.is_alive()
        assert owner.pending==0
        return call("batch_status",id=key,run=job["run"])
    paused=run(2,"true")
    assert paused["state"]=="paused" and calls==["asr"]
    assert call("open",id=key)["rows"][0]["issue"]=="translation_consent"
    blocked=run(3,True)
    assert blocked["state"]=="paused" and calls==["asr","mt"]
    assert "stage" not in blocked and "stage_seconds" not in blocked
    assert call("open",id=key)["rows"][0]["issue"]=="model_not_ready"
    def closing(server,folder,doc,index,data):
        assert owner.pending==1 and index==0
        owner.closing=True
        doc["rows"][index]["issue"]="no_activity"
    monkeypatch.setattr(quick,"process",closing)
    stopped=run(4,False)
    assert stopped["state"]=="stopped" and stopped["revision"]==5
    with pytest.raises(ValueError,match="batch_busy"):
        call("run_batch",id=key,revision=5)
    assert not (tmp_path/"QuickAudio"/key/"Exports").exists()


@pytest.mark.parametrize("changed",[False,True])
def test_restart_waits_for_verified_model_and_can_stop(tmp_path,monkeypatch,changed):
    from said.core import model_setup
    from said.native import runtime
    config=tmp_path/"model-setup.json"
    model=tmp_path/"voice.gguf"
    model.write_bytes(b"GGUF0000")
    setup=model_setup.ModelSetup(config)
    monkeypatch.setattr(model_setup.ModelSetup,"describe",lambda self:{})
    setup.update(dict(revision=0,inspect="drama3",variant="local",existing=str(model),parent=None,verify=True))
    if setup.installing:
        setup.installing.join(5)
    models={k:dict(v) for k,v in setup.settings.items()}
    models["drama3"]["existing"]=str(model)
    setup.update(dict(revision=setup.revision,install=None,models=models))
    assert setup.saved_digest
    setup=model_setup.ModelSetup(config)
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=setup,
                           retiring=threading.Event(),quick_batch=quick.QuickBatch())
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=1)["id"]
    doc=call("add",id=key,revision=0,path="one.wav",audio=clip())
    pending=threading.Event()
    release=threading.Event()
    fingerprint=model_setup.PinnedDownload.fingerprint_gguf
    def delayed(path):
        pending.set()
        assert release.wait(15)
        return fingerprint(path)
    monkeypatch.setattr(model_setup.PinnedDownload,"fingerprint_gguf",staticmethod(delayed))
    monkeypatch.setattr(quick,"recognize_recording",lambda d,a,l: ("Hallo","de") if l=="auto" else "Hallo")
    calls=[]
    def render(*args,**kwargs):
        calls.append(args[0])
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,backend="cpu",
                    engine="test",variant="local",model_sha256=kwargs["expected_sha256"],frame_budget=100)
    monkeypatch.setattr(runtime,"render",render)
    setup.start()
    try:
        assert pending.wait(5)
        first=call("run_batch",id=key,revision=doc["revision"],backend="cpu")
        assert first.get("checking_model")
        call("stop_batch",id=key,run=first["run"])
        server.quick_batch.worker.join(3)
        assert server.quick_batch.snapshot()["state"]=="stopped"
        assert not calls and call("open",id=key)["revision"]==doc["revision"]
        again=call("run_batch",id=key,revision=doc["revision"],backend="cpu")
        assert again.get("checking_model")
        if changed:
            model.write_bytes(b"GGUF1111")
    finally:
        release.set()
        setup.restore_check.join(5)
        server.quick_batch.worker.join(5)
    if changed:
        assert setup.drama_install["state"]=="check_mismatch"
        assert server.quick_batch.snapshot()["state"]=="paused" and not calls
        assert call("open",id=key)["rows"][0]["issue"]=="model_not_ready"
    else:
        assert server.quick_batch.snapshot()["state"]=="finished"
        assert calls==[model]


def test_quick_batch_survives_tab_close_and_can_stop(tmp_path,monkeypatch):
    from said.ui.server import make_server
    import os
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ):
        pytest.skip("Edge unavailable")
    setup=SimpleNamespace(needs_input=True,read_only=False)
    started=[threading.Event(),threading.Event()]
    release=[threading.Event(),threading.Event()]
    calls=[]
    def render(server,setup,text,backend,current,ref):
        pos=len(calls)
        calls.append(backend)
        started[pos].set()
        assert release[pos].wait(60)
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"recognize_recording",lambda d,a,l: ("Hallo","de") if l=="auto" else "Hallo")
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            context=browser.new_context(locale="de-DE",viewport={"width":390,"height":844})
            page=context.new_page()
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            with page.expect_file_chooser() as picker:
                panel.get_by_role("button",name="Dateien",exact=True).click()
            picker.value.set_files([
                dict(name=name,mimeType="audio/wav",buffer=base64.b64decode(clip()))
                for name in ("a.wav","b.wav")])
            pw.expect(panel.locator("output")).to_contain_text("b.wav")
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            panel.get_by_role("checkbox",name="Bei abweichender Aussprache").check()
            panel.locator(".retry-limit").select_option("3")
            panel.get_by_role("checkbox",name="Identische Aufnahmen").check()
            ready=threading.Event()
            setup.restore_check=threading.Thread(target=ready.wait,args=(30,),daemon=True)
            setup.restore_check.start()
            try:
                panel.get_by_role("button",name="Stapel starten").click()
                pw.expect(panel.locator("output")).to_contain_text("Modell wird überprüft")
                assert not calls
            finally:
                ready.set()
                setup.restore_check.join(5)
            pw.expect(panel.locator("output")).to_contain_text("SAID arbeitet lokal",timeout=15000)
            assert started[0].wait(10)
            current=server.quick_batch.active()
            page.close()
            assert server.quick_batch.active()["run"]==current["run"]
            assert current["reuse_exact"] and current["retry_limit"]==3
            assert current["stage"]=="synthesize" and current["stage_seconds"]>=0
            with pytest.raises(ValueError,match="batch_busy"):
                quick.action(server,dict(action="run_batch",id=current["id"],revision=2))
            with pytest.raises(ValueError,match="stale"):
                quick.action(server,dict(action="stop_batch",id=current["id"],run="wrong"))
            page=context.new_page()
            page.goto(server.url+"/")
            panel=page.locator(".quick-audio")
            pw.expect(panel.locator("output")).to_contain_text("SAID arbeitet lokal",timeout=15000)
            pw.expect(panel.locator(".retry-limit")).to_have_value("3")
            pw.expect(panel.get_by_role("checkbox",name="Identische Aufnahmen")).to_be_checked()
            pw.expect(panel.locator(".quick-phase")).to_contain_text("Sprache erzeugen")
            pw.expect(panel.locator(".quick-phase time")).to_have_count(1)
            stop=page.get_by_role("button",name="Nach dieser Zeile stoppen")
            with page.expect_response(lambda r:r.url.endswith("/api/quick-audio") and
                                      r.request.post_data_json.get("action")=="stop_batch"):
                stop.press("Enter")
            release[0].set()
            pw.expect(panel.locator("output")).to_contain_text("Stapel angehalten",timeout=15000)
            assert len(calls)==1 and not server.quick_batch.active()
            pw.expect(panel.locator(".quick-phase")).to_be_hidden()
            first=quick.action(server,dict(action="open",id=current["id"]))
            assert first["rows"][0]["take"] and not first["rows"][1].get("take")
            assert first["batch_preferences"]==dict(retry_limit=3,retry_pronunciation=True,reuse_exact=True)
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            pw.expect(panel.locator(".retry-limit")).to_be_hidden()
            pw.expect(panel.get_by_role("checkbox",name="Identische Aufnahmen")).not_to_be_checked()
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            panel.locator("details").first.locator("select").last.select_option(current["id"])
            pw.expect(panel.locator(".retry-limit")).to_have_value("3")
            pw.expect(panel.get_by_role("checkbox",name="Identische Aufnahmen")).to_be_checked()
            panel.get_by_role("button",name="Stapel starten").press("Enter")
            assert started[1].wait(10)
            assert server.quick_batch.active()["retry_limit"]==3
            page.close()
            release[1].set()
            server.quick_batch.worker.join(20)
            done=server.quick_batch.status
            assert done["state"]=="finished" and len(calls)==2
            assert sorted(p.name for p in Path(done["export"]["folder"]).glob("*.wav"))==["a.wav","b.wav"]
            saved=quick.action(server,dict(action="open",id=current["id"]))
            assert saved["rows"][0]["take_hash"]==first["rows"][0]["take_hash"]
            page=context.new_page()
            page.goto(server.url+"/")
            page.get_by_role("button",name="Zuletzt exportierten Stapel öffnen").press("Enter")
            pw.expect(page.locator(".quick-audio code")).to_contain_text(done["export"]["folder"])
            assert len(calls)==2
        finally:
            for gate in release:
                gate.set()
            browser.close()
            server.shutdown()
            worker.join()


def download_reference_comparison(page,report):
    import json
    with page.expect_download() as grab:
        report.get_by_role("button",name="Vergleich als JSON speichern").press("Enter")
    assert grab.value.suggested_filename.startswith("said-reference-")
    return json.loads(grab.value.path().read_bytes())


def check_large_reference_comparison(server,page,panel,tmp_path,pw):
    # Synthetic saved detections exercise matching and navigation, not ASR quality.
    from hashlib import sha256
    reference=tmp_path/"reference-large"
    reference.mkdir()
    raw=base64.b64decode(clip())
    doc=quick.action(server,dict(action="create",count=1548))
    doc["transcribe_only"]=True
    folder=tmp_path/"QuickAudio"/doc["id"]
    for i in range(doc["count"]):
        data=raw[:-2]+i.to_bytes(2,"little")
        digest=sha256(data).hexdigest()
        row=dict(path=f"scene/{i}.wav",source_hash=digest,source="Text",detected_language="en",language="en")
        if i<621:
            parent=reference/"nested" if i==620 else reference
            parent.mkdir(exist_ok=True)
            (parent/f"ref-{i}.wav").write_bytes(data)
        if i==620:
            # One file in the reference folder is absent from the batch.
            row["source_hash"]=sha256(b"unrelated").hexdigest()
        if i==619:
            row.update(original_hash=digest,source_hash=sha256(b"replacement").hexdigest())
        if 600<=i<619:
            row.pop("detected_language")
            row.update(source="",issue="no_activity")
        if 590<=i<600:
            row.update(detected_language="de",language="de")
        doc["rows"].append(row)
    quick.write_receipt(folder/"project.json",doc)
    page.reload()
    panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
    panel.locator("details").first.locator("select").last.select_option(doc["id"])
    report=panel.locator(".batch-report")
    report.locator("summary").press("Enter",timeout=30000)
    with page.expect_file_chooser() as picker:
        report.get_by_role("button",name="Referenzordner vergleichen").press("Enter")
    picker.value.set_files(reference)
    result=report.locator(".reference-results")
    pw.expect(result).to_contain_text("Identische Dateien · 620 / 621",timeout=90000)
    pw.expect(result).to_contain_text("Fehlen im Stapel · 1 · Zusätzlich im Stapel · 928")
    pw.expect(result.locator(".matched-languages li")).to_have_text([
        "Englisch · 590 / 621","Deutsch · 10 / 621","Keine Sprache erkannt · 19 / 621","Original ersetzt · 1 / 621"])
    select=result.get_by_role("combobox")
    select.select_option("missing")
    pw.expect(result).to_contain_text("ref-620.wav")
    pw.expect(result.get_by_role("button")).to_have_count(0)
    pw.expect(result.locator("li:visible").filter(has_text="ref-")).to_have_count(1)
    snapshot=download_reference_comparison(page,report)
    assert snapshot["schema"]=="said.quick_audio.reference.v1" and snapshot["revision"]==doc["revision"]
    assert snapshot["reference_total"]==621 and snapshot["batch_total"]==1548
    assert snapshot["matched_languages"]=={"en":590,"de":10,"unknown":19,"replaced":1}
    assert snapshot["extra_languages"]=={"en":928}
    pw.expect(result.locator(".extra-languages li")).to_have_text(["Englisch · 928 / 928"])
    groups=snapshot["groups"]
    for key,n in (("matched",620),("extra",928),("missing",1)):
        assert sum(g[key] for g in groups)==snapshot[key]==n
    assert [g["references"] for g in groups if g["missing"]]==[["nested/ref-620.wav"]]
    replaced=next(g for g in groups if g["references"]==["ref-619.wav"])
    assert replaced["original_sha256"]!=replaced["clips"][0]["source_sha256"]
    assert replaced["clips"][0]["language_result"]=="replaced"
    assert "reference-large" not in str(snapshot) and "Text" not in str(snapshot)
    select.select_option("extra")
    pw.expect(result.get_by_role("button")).to_have_count(928)
    select.select_option("extra:en")
    pw.expect(result.get_by_role("button")).to_have_count(928)
    select.select_option("replaced")
    pw.expect(result.get_by_role("button")).to_have_count(1)
    result.get_by_role("button",name="scene/619.wav",exact=True).press("Enter")
    pw.expect(panel.locator("summary").filter(has_text="scene/619.wav")).to_be_focused()


def test_first_launch_audio_entry(tmp_path, monkeypatch):
    from said.ui.server import make_server
    pw = pytest.importorskip("playwright.sync_api")
    import os
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    setup = SimpleNamespace(needs_input=True, read_only=False)
    with make_server({}, 0, model_setup=setup) as server, pw.sync_playwright() as driver:
        server.disc = DiscSession(None, tmp_path)
        server.disc.picker = True
        browser = driver.chromium.launch(channel="msedge", args=["--disable-gpu", "--mute-audio"])
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            # A saved choice follows this site, even when the browser locale changes.
            first = browser.new_context(locale="fr-CA")
            page = first.new_page()
            page.goto(server.url + "/?boot=" + server.boot)
            pw.expect(page.locator(".quick-audio")).to_be_visible(timeout=15000)
            pw.expect(page.locator("html")).to_have_attribute("lang","fr")
            pw.expect(page.locator("#language")).to_have_value("auto")
            page.locator("#language").select_option("es")
            pw.expect(page.locator(".quick-audio legend")).to_have_text("Doblar audio")
            page.reload()
            pw.expect(page.locator("#language")).to_have_value("es")
            saved = first.storage_state()
            first.close()
            context = browser.new_context(locale="ja-JP", storage_state=saved,
                                          viewport={"width":390,"height":844})
            page = context.new_page()
            page.goto(server.url + "/")
            pw.expect(page.locator("html")).to_have_attribute("lang","es")
            page.locator("#language").select_option("auto")
            pw.expect(page.locator("html")).to_have_attribute("lang","ja")
            page.reload()
            pw.expect(page.locator("#language")).to_have_value("auto")
            pw.expect(page.locator("html")).to_have_attribute("lang","ja")
            page.set_default_timeout(15000)
            panel = page.locator(".quick-audio")
            pw.expect(panel).to_be_in_viewport()
            assert page.url.endswith("#/library")
            import json
            from said.ui.locales import interface_locales
            for tag in (*interface_locales(),"de"):
                catalog = Path(quick.__file__).parent/"i18n"/tag/"strings.json"
                labels = json.loads(catalog.read_bytes())
                page.locator("#language").select_option(tag)
                pw.expect(panel.locator("legend")).to_have_text(labels["quick.title"])
                pw.expect(panel.get_by_role("button",name=labels["quick.start"],exact=True)).to_be_disabled()
                pw.expect(panel.get_by_role("button",name=labels["quick.files"],exact=True)).to_be_enabled()
                assert panel.evaluate("el=>el.scrollWidth <= el.clientWidth + 1"), tag
                assert "quick." not in panel.text_content()
            pw.expect(panel.get_by_text("Stapel starten", exact=True)).to_be_visible()
            def drop_many(count):
                panel.evaluate("""(panel,count)=>{
                  const files=Array.from({length:count},(_,i)=>new File(["a"],i+".wav"));
                  const e=new Event("drop",{bubbles:true,cancelable:true});
                  Object.defineProperty(e,"dataTransfer",{value:{items:[],files}});
                  panel.dispatchEvent(e);
                }""",count)
            # A locked non-audio asset must not abort the rest of a folder drop.
            panel.evaluate("""panel=>{
              const other=Array.from({length:1200},(_,i)=>({isFile:true,name:i+".bin",
                file(ok,no){no(new Error("locked asset"))}}));
              const pages=[other,[{isFile:true,name:"locked.wav",file(ok,no){no(new Error("locked"))}},
                {isFile:true,name:"line.wav",
                file(ok){ok(new File(["a"],this.name))}}],[]];
              const folder={name:"Game",createReader:()=>({readEntries:ok=>ok(pages.shift())})};
              const e=new Event("drop",{bubbles:true,cancelable:true});
              Object.defineProperty(e,"dataTransfer",{value:{items:[
                {kind:"string",webkitGetAsEntry:()=>null},
                {kind:"file",webkitGetAsEntry:()=>folder},
                {kind:"file",webkitGetAsEntry:()=>null,getAsFile:()=>new File(["x"],"loose.wav")}
              ],files:[]}});
              panel.dispatchEvent(e);
            }""")
            locked=panel.get_by_text("Game/locked.wav · Datei nicht lesbar",exact=True)
            pw.expect(locked).to_be_visible()
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_disabled()
            panel.get_by_role("button",name="Nur passende Dateien übernehmen (2)").press("Enter")
            pw.expect(locked).to_be_visible()
            pw.expect(panel.locator("output")).to_contain_text("2 · Game/line.wav, loose.wav")
            ignored=panel.locator("details").filter(has=page.locator("summary",has_text="Nicht importiert"))
            pw.expect(ignored.locator("summary")).to_contain_text("1200")
            pw.expect(ignored.locator("li")).to_have_count(0)
            ignored.locator("summary").press("Enter")
            pw.expect(ignored.locator("li").last).to_have_text("Game/1199.bin")
            pw.expect(ignored.locator("summary")).to_be_focused()
            # A missing handle must not silently select a subset or clear an earlier drop.
            panel.evaluate("""panel=>{
              const e=new Event("drop",{bubbles:true,cancelable:true});
              const file=new File(["x"],"orphan.wav");
              Object.defineProperty(e,"dataTransfer",{value:{items:[
                {kind:"file",getAsFile:()=>file},{kind:"file",getAsFile:()=>null}
              ],files:[file]}});
              panel.dispatchEvent(e);
            }""")
            pw.expect(panel.locator("output")).to_contain_text("Datei nicht lesbar")
            # A reader may fail after returning part of a nested directory.
            for failure in ("create","page"):
                panel.evaluate("""(panel,failure)=>{
                  const e=new Event("drop",{bubbles:true,cancelable:true});
                  const partial={isFile:true,name:"partial.wav",file(ok){ok(new File(["x"],this.name))}};
                  const nested={name:"Locked-"+failure,createReader(){
                    if(failure==="create")throw Error("private browser detail");
                    let first=true;
                    return {readEntries(ok,no){
                      if(first){first=false;ok([partial]);}
                      else no(Error("private browser detail"));
                    }};
                  }};
                  const pages=[[partial,nested],[]];
                  const root={name:"Game",createReader:()=>({readEntries:ok=>ok(pages.shift())})};
                  Object.defineProperty(e,"dataTransfer",{value:{items:[
                    {kind:"file",webkitGetAsEntry:()=>root}],files:[]}});
                  panel.dispatchEvent(e);
                }""",failure)
                output=panel.locator("output")
                pw.expect(output).to_contain_text("Game/Locked-"+failure)
                pw.expect(output).to_contain_text("2 · Game/line.wav, loose.wav")
                pw.expect(output).not_to_contain_text("partial.wav")
                pw.expect(output).not_to_contain_text("private browser detail")
            pw.expect(locked).to_be_visible()
            pw.expect(ignored.locator("summary")).to_contain_text("1200")
            pw.expect(panel.get_by_role("button",name="Stapel starten",exact=True)).to_be_enabled()
            panel.get_by_role("button",name="Auswahl leeren",exact=True).press("Enter")
            pw.expect(ignored.locator("li")).to_have_count(0)
            with page.expect_file_chooser() as picker:
                panel.get_by_role("button",name="Dateien",exact=True).click()
            picker.value.set_files([dict(name=n,mimeType="audio/wav",buffer=b"x")
                                    for n in ("NUL.wav","Straße.wav","Strasse.wav","valid.wav")])
            panel.get_by_role("button",name="Stapel starten",exact=True).press("Enter")
            valid_only=panel.get_by_role("button",name="Nur passende Dateien übernehmen (1)")
            pw.expect(valid_only).to_be_visible()
            valid_only.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("1 · valid.wav")
            pw.expect(panel.get_by_text("NUL.wav · Ungültiger Pfad",exact=True)).to_be_visible()
            panel.get_by_role("button",name="Auswahl leeren",exact=True).press("Enter")
            drop_many(quick.MAX_CLIPS+1)
            pw.expect(panel.locator("output")).to_contain_text(f"Höchstens {quick.MAX_CLIPS}")
            drop_many(1548)
            pw.expect(panel.locator("output")).to_contain_text("1548 · 0.wav")
            assert len(panel.locator("output").inner_text())<100
            listing=panel.locator("details").filter(has=page.locator("ol"))
            listing.locator("summary").press("Enter")
            pw.expect(listing.locator("li")).to_have_count(1548)
            pw.expect(listing.locator("li").last).to_have_text("1547.wav")
            panel.get_by_role("button",name="Auswahl leeren",exact=True).press("Enter")
            pw.expect(listing).to_be_hidden()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            pw.expect(panel.get_by_role("combobox", name="Original", exact=True)).to_be_visible()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            pw.expect(panel.get_by_role("combobox", name="Original", exact=True)).to_be_hidden()
            device = panel.get_by_role("combobox", name="Ger\u00e4t", exact=True)
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            pw.expect(device).to_have_value("auto")
            source_menu=panel.get_by_role("combobox",name="Original",exact=True)
            pw.expect(source_menu.locator("option")).to_have_count(99)
            pw.expect(source_menu).to_have_value("auto")
            source_menu.select_option("uk")
            pw.expect(source_menu.locator("option:checked")).to_have_text("Ukrainisch")
            page.locator("#language").select_option("en")
            pw.expect(panel.locator('option[value="uk"]:checked')).to_have_text("Ukrainian")
            page.locator("#language").select_option("de")
            source_menu.select_option("auto")
            device.select_option("vulkan")
            calls = []
            def render(server, setup, text, backend, current, ref):
                calls.append(backend)
                if backend == "vulkan" and len(calls) == 2:
                    return {"error":"vulkan_unavailable"}, 409
                return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
            monkeypatch.setattr(quick, "render_preview", render)
            monkeypatch.setattr(quick, "recognize_recording",
                                lambda d,a,l: ("Hallo","de") if l=="auto" else "Hallo")
            folder = tmp_path/"Scene"
            for name in ("Guard/a.wav","Guard/b.wav","Other/c.wav"):
                path = folder/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(base64.b64decode(clip()))
            panel.get_by_role("checkbox",name="Unterordner als Rollennamen").check()
            (folder/"Notes.txt").write_text("Production notes",encoding="utf8")
            (folder/"empty.wav").touch()
            with (folder/"large.ogg").open("wb") as stream:
                stream.truncate(5*1024**2+1)
            panel.locator('input[webkitdirectory]').set_input_files(folder)
            proceed = panel.get_by_role("button",name="Nur passende Dateien übernehmen (3)")
            pw.expect(proceed).to_be_visible()
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_disabled()
            pw.expect(panel.get_by_text("Scene/empty.wav · Leere Datei",exact=True)).to_be_visible()
            pw.expect(panel.get_by_text("Scene/large.ogg · Über 5 MiB",exact=True)).to_be_visible()
            assert not list((tmp_path/"QuickAudio").glob("*/Input/*"))
            proceed.press("Enter")
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_focused()
            pw.expect(panel.get_by_text("Scene/empty.wav · Leere Datei",exact=True)).to_be_visible()
            panel.locator('input[webkitdirectory]').set_input_files(folder)
            pw.expect(panel.get_by_text("Scene/Guard/a.wav · Doppelter Pfad",exact=True)).to_be_visible()
            pw.expect(proceed).to_have_count(0)
            panel.get_by_role("button",name="Hinzufügen abbrechen").press("Enter")
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_focused()
            pw.expect(panel.locator("output")).to_contain_text("3 · Scene/Guard/a.wav")
            panel.get_by_text("Nicht importiert",exact=False).first.press("Enter")
            pw.expect(panel.get_by_text("Scene/Notes.txt",exact=True)).to_be_visible()
            # Rejecting another folder leaves this batch and its intake counts intact.
            panel.evaluate("""panel=>{
                const event=new Event("drop",{bubbles:true,cancelable:true});
                Object.defineProperty(event,"dataTransfer",{value:{items:[],files:[new File(["x"],"other.pak")]}});
                panel.dispatchEvent(event);
            }""")
            pw.expect(panel.get_by_text("0 von 1 Dateien für den Stapel übernommen",exact=True)).to_be_visible()
            pw.expect(panel.get_by_text("Scene/Notes.txt",exact=True)).to_be_visible()
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_enabled()
            page.locator("#language").select_option("es")
            pw.expect(panel.get_by_text("Iniciar lote",exact=True)).to_be_enabled()
            pw.expect(panel.locator("output")).to_contain_text("Guard/b.wav")
            page.locator("#language").select_option("de")
            def interrupt_upload(route):
                body = route.request.post_data_json
                if body.get("action")=="add" and body.get("revision")==1:
                    route.abort()
                else:
                    route.continue_()
            page.route("**/api/quick-audio",interrupt_upload)
            start = panel.get_by_text("Stapel starten",exact=True)
            # Lose access after the chooser succeeds, before reading any file bytes.
            lost=tmp_path/"lost.wav"
            lost.write_bytes(base64.b64decode(clip()))
            panel.locator('input[type="file"]').first.set_input_files(lost)
            pw.expect(panel.locator("output")).to_contain_text("4 · ")
            lost.rename(tmp_path/"moved.wav")
            start.press("Enter")
            pw.expect(panel.get_by_text("lost.wav · Datei nicht lesbar",exact=True)).to_be_visible()
            pw.expect(start).to_be_disabled()
            assert not list((tmp_path/"QuickAudio").glob("*/Input/*"))
            panel.get_by_role("button",name="Hinzufügen abbrechen").press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("4 · ")
            start.press("Enter")
            proceed.press("Enter")
            pw.expect(start).to_be_focused()
            pw.expect(panel.locator("output")).to_contain_text("3 · Scene/Guard/a.wav")
            start.press("Enter")
            pw.expect(start).to_be_enabled(timeout=12000)
            page.unroute("**/api/quick-audio",interrupt_upload)
            pw.expect(panel.locator(".batch-report")).to_be_visible()
            pw.expect(panel.locator(".intake")).to_contain_text("3 von 7 Dateien")
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==1
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            saved = panel.locator("details").first.locator("select").last
            pw.expect(saved.locator("option")).to_have_count(2)
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            recent=panel.get_by_role("button",name="Offenen Stapel laden")
            recent.press("Enter")
            pw.expect(panel.get_by_role("button",name="Dateien",exact=True)).to_be_focused()
            pw.expect(recent).to_be_hidden()
            pw.expect(panel.locator("output")).to_contain_text("1 / 3")
            missing=panel.locator(".missing-inputs")
            missing.locator("summary").press("Enter")
            pw.expect(missing.locator("li")).to_have_text(["Scene/Guard/b.wav","Scene/Other/c.wav"])
            assert not calls
            report = panel.locator(".batch-report")
            def download_report():
                if not report.evaluate("node=>node.open"):
                    report.locator("summary").press("Enter")
                save_report = report.get_by_role("button",name="Bericht als JSON speichern")
                pw.expect(save_report).to_be_enabled()
                with page.expect_download() as download:
                    save_report.press("Enter")
                return json.loads(download.value.path().read_bytes())
            initial_report = download_report()
            pw.expect(report.locator(".reference-check")).to_have_count(0)
            assert initial_report["uploaded"]==1 and initial_report["total"]==3
            assert initial_report["intake"]==dict(presented=7,selected=3,
                excluded=dict(empty=1,oversized=1,duplicate=0,unsupported=1,unreadable=1))
            for name in ("Notes.txt","empty.wav","large.ogg","lost.wav"):
                assert name not in json.dumps(initial_report)
            pw.expect(report.locator(".intake")).to_contain_text("3 von 7 Dateien")
            pw.expect(report.locator(".intake li")).to_have_count(4)
            report.locator("summary").press("Enter")
            last = folder/"Other/c.wav"
            picker = panel.locator(':scope > .row > input[webkitdirectory]')
            picker.set_input_files(folder)
            pw.expect(panel.locator("output")).to_contain_text("Scene/Other/c.wav")
            moved=last.rename(tmp_path/"moved-again.wav")
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Datei nicht lesbar: Scene/Other/c.wav")
            pw.expect(proceed).to_have_count(0)
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==1
            moved.rename(last)
            last.write_bytes(b"changed")
            picker.set_input_files(folder)
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Original geändert: Scene/Other/c.wav")
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==1
            assert not calls
            # A flat file picker can restore unique original names, never a changed file.
            individual=panel.locator('input[type="file"]').first
            individual.set_input_files([last,folder/"Guard/b.wav"])
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Original geändert: Scene/Other/c.wav")
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==1
            last.write_bytes(base64.b64decode(clip()))
            individual.set_input_files([last,folder/"Guard/b.wav"])
            pw.expect(missing).to_be_hidden()
            # A file can disappear after hashing but before FileReader uploads it.
            second=folder/"Guard/b.wav"
            moved=tmp_path/"moved-before-upload.wav"
            def lose_access(route):
                if route.request.post_data_json.get("action")=="open":
                    second.rename(moved)
                route.continue_()
            page.route("**/api/quick-audio",lose_access)
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Datei nicht lesbar: Scene/Guard/b.wav")
            page.unroute("**/api/quick-audio",lose_access)
            pw.expect(missing).to_be_visible()
            assert download_report()["uploaded"]==1 and not calls
            moved.rename(second)
            individual.set_input_files([last,second])
            pw.expect(missing).to_be_hidden()
            def lose_receipt(route):
                body = route.request.post_data_json
                if body.get("action")=="add" and body.get("revision")==1:
                    assert route.fetch().ok
                    route.abort()
                else:
                    route.continue_()
            page.route("**/api/quick-audio",lose_receipt)
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Import unterbrochen")
            page.unroute("**/api/quick-audio",lose_receipt)
            recovered = download_report()
            assert recovered["uploaded"]==2 and recovered["by_status"]["awaiting_upload"]==1
            assert recovered["intake"]==initial_report["intake"]
            report.locator("summary").press("Enter")
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==2
            assert not calls
            # Reopening succeeds first, then both upload and verification are offline.
            offline = False
            def unavailable(route):
                nonlocal offline
                if route.request.post_data_json["action"]=="add":
                    offline = True
                if offline:
                    route.abort()
                else:
                    route.continue_()
            page.route("**/api/quick-audio",unavailable)
            start.press("Enter")
            pw.expect(start).to_be_enabled(timeout=12000)
            assert offline
            pw.expect(report).to_be_hidden()
            pw.expect(panel.locator("output")).to_contain_text("Import unterbrochen")
            page.unroute("**/api/quick-audio",unavailable)
            start.press("Enter")
            resume = panel.get_by_text("Mit CPU fortsetzen",exact=True)
            pw.expect(resume).to_be_visible(timeout=15000)
            assert calls == ["vulkan","vulkan"]
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==3
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects = panel.locator("details").first.locator("select").last
            pw.expect(projects.locator("option")).to_have_count(2)
            recent.click()
            pw.expect(start).to_be_focused()
            pw.expect(resume).to_be_visible()
            assert calls==["vulkan","vulkan"]
            pw.expect(device).to_have_value("vulkan")
            resume.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("3 Aufnahmen",timeout=15000)
            assert calls == ["vulkan","vulkan","cpu","cpu"]
            mixed=download_report()
            assert mixed["intake"]==initial_report["intake"]
            assert mixed["rendered_devices"]=={"cpu":2,"vulkan":1}
            assert [c["backend"] for c in mixed["clips"]]==["vulkan","cpu","cpu"]
            assert mixed["cpu_fallbacks"]==0  # Explicit CPU resume.
            pw.expect(report.locator(".rendered-devices")).to_contain_text("VULKAN × 1, CPU × 2")
            report.locator("summary").press("Enter")
            pw.expect(device).to_have_value("cpu")
            output = panel.locator("code")
            pw.expect(output).to_contain_text("Exports")
            initial = Path(output.text_content())
            assert sorted(p.relative_to(initial).as_posix() for p in initial.rglob("*.wav")) == [
                "Scene/Guard/a.wav","Scene/Guard/b.wav","Scene/Other/c.wav"]
            line = panel.locator("details").filter(has=page.locator("summary").filter(has_text="Guard/a.wav"))
            line.locator("summary").press("Enter")
            import re
            player = line.locator("audio")
            original_button = line.get_by_role("button",name="A · Original",exact=True)
            original_button.press("Enter")
            pw.expect(player).to_have_attribute("src",re.compile("^blob:"))
            page.wait_for_function("() => document.querySelector('.quick-audio audio').readyState >= 2")
            src = player.get_attribute("src")
            player.evaluate("a=>{a.pause();a.currentTime=0.25}")
            page.locator("#language").select_option("fr")
            pw.expect(panel.locator("legend")).to_have_text(json.loads((catalog.parent.parent/"fr/strings.json").read_bytes())["quick.title"])
            pw.expect(output).to_have_text(str(initial))
            pw.expect(player).to_be_visible()
            assert player.get_attribute("src")==src
            assert abs(player.evaluate("a=>a.currentTime")-.25)<.02
            pw.expect(panel.locator("output")).to_contain_text("Prises : 3")
            page.locator("#language").select_option("de")
            pw.expect(panel.locator("output")).to_contain_text("3 Aufnahmen")
            pw.expect(original_button).to_have_attribute("aria-pressed","true")
            same_position=line.get_by_label("Beim Wechsel an derselben Stelle weiterhören")
            same_position.check()
            german_button=line.get_by_role("button",name="B · DE",exact=True)
            # Stall metadata delivery, switch back and deliver the stale callback last.
            player.evaluate("""a=>{
                Object.defineProperty(a,"onloadedmetadata",{configurable:true,
                    set(fn){if(fn)a.stalled=fn;}});
            }""")
            german_button.press("Enter")
            pw.expect(german_button).to_be_focused()
            assert player.evaluate("a=>typeof a.stalled==='function'")
            player.evaluate("a=>{delete a.onloadedmetadata}")
            same_position.uncheck()
            original_button.press("Enter")
            pw.expect(original_button).to_have_attribute("aria-pressed","true")
            page.wait_for_function("() => document.querySelector('.quick-audio audio').readyState >= 2")
            player.evaluate("""a=>{a.pause();a.currentTime=.25;a.stalled();delete a.stalled;}""")
            assert player.evaluate("a=>a.paused&&a.currentTime===.25&&a.onseeked===null")
            same_position.check()
            src=player.get_attribute("src")
            player.evaluate("""a=>a.addEventListener("playing",()=>{
                a.dataset.position=String(a.currentTime); a.pause();
            },{once:true})""")
            german_button.press("Enter")
            pw.expect(german_button).to_be_focused()
            pw.expect(german_button).to_have_attribute("aria-pressed","true")
            pw.expect(original_button).to_have_attribute("aria-pressed","false")
            pw.expect(player).to_have_attribute("data-position",re.compile(".+"))
            assert .23<=float(player.get_attribute("data-position"))<.5
            assert player.get_attribute("src")!=src
            neighbour=line.locator(".neighbour-audio")
            pw.expect(neighbour).to_have_count(1)
            pw.expect(neighbour).to_contain_text("Guard/b.wav")
            playing=line.locator(".listening-path")
            def listen(button,path,kind):
                player.evaluate("""a=>{
                    a.pause();
                    const old=a.src;
                    delete a.dataset.position;
                    a.currentTime=.45;
                    function started(){
                        if(a.currentSrc===old)return;
                        a.removeEventListener("playing",started);
                        a.dataset.position=String(a.currentTime);
                        a.dataset.playedSrc=a.currentSrc;
                        a.pause();
                    }
                    a.addEventListener("playing",started);
                }""")
                with page.expect_response(lambda r:r.url.endswith("/api/quick-audio") and
                                          r.request.post_data_json.get("action")=="listen") as response:
                    button.press("Enter")
                assert response.value.ok
                sent=response.value.request.post_data_json
                assert sent["index"]==(1 if path.endswith("b.wav") else 0) and sent["kind"]==kind
                pw.expect(button).to_have_attribute("aria-pressed","true")
                pw.expect(playing).to_contain_text(path)
                pw.expect(player).to_have_attribute("data-position",re.compile(".+"))
                assert player.get_attribute("data-played-src")==player.get_attribute("src")
                pw.expect(player).to_have_js_property("paused",True)
                return float(player.get_attribute("data-position"))
            assert listen(neighbour.get_by_role("button",name="Danach im Stapel · A · Original"),
                          "Guard/b.wav","source")<.2
            adjacent_row=panel.locator("details").filter(has=page.locator("summary").filter(has_text="Guard/b.wav"))
            adjacent_row.locator("summary").press("Enter")
            adjacent_target=adjacent_row.locator("textarea").last
            saved_text=adjacent_target.input_value()
            adjacent_target.fill("Noch nicht eingesprochen.")
            pw.expect(neighbour).to_contain_text(saved_text)
            pw.expect(neighbour).to_contain_text("Noch nicht eingesprochen.")
            assert .42<=listen(neighbour.get_by_role("button",name="Danach im Stapel · B · DE"),
                               "Guard/b.wav","take")<.7
            adjacent_target.fill(saved_text)
            pw.expect(neighbour).not_to_contain_text("Noch nicht eingesprochen.")
            adjacent_row.locator("summary").press("Enter")
            assert listen(original_button,"Guard/a.wav","source")<.2
            for _ in range(3):
                assert .42<=listen(german_button,"Guard/a.wav","take")<.7
                assert .42<=listen(original_button,"Guard/a.wav","source")<.7
            same_position.uncheck()
            assert listen(german_button,"Guard/a.wav","take")<.2
            another=panel.locator("details").filter(has=page.locator("summary").filter(has_text="Other/c.wav"))
            another.locator("summary").press("Enter")
            other_player=another.locator("audio")
            pw.expect(another.locator(".neighbour-audio")).to_have_count(0)
            original_button.press("Enter")
            pw.expect(original_button).to_be_focused()
            player.evaluate("a=>{a.loop=true;a.play()}")
            another.get_by_role("button",name="B · DE",exact=True).press("Enter")
            pw.expect(other_player).to_have_attribute("data-kind","take")
            assert player.evaluate("a=>a.paused")
            another.locator("summary").press("Enter")
            pw.expect(other_player).to_be_hidden()
            pw.expect(other_player).to_have_js_property("paused",True)
            assert len(calls)==4
            apply = line.get_by_role("button",name="Originalstimme",exact=False)
            pw.expect(apply).to_contain_text("Guard")
            pw.expect(apply).to_contain_text("(1)")
            apply.press("Enter")
            pw.expect(line.locator("summary")).to_be_focused(timeout=15000)
            assert calls == ["vulkan","vulkan","cpu","cpu","cpu"]
            updated = quick.action(server,dict(action="open",id=projects.input_value()))
            assert [r["voice"] for r in updated["rows"]] == [0,0,2]
            assert [bool(r.get("previous_file")) for r in updated["rows"]] == [False,True,False]
            target = line.locator("textarea").last
            second = panel.locator("details").filter(has=page.locator("summary").filter(has_text="Guard/b.wav"))
            second.locator("summary").press("Enter")
            other = second.locator("textarea").last
            original = other.input_value()
            other.fill("Separater Entwurf")
            second.locator("select").last.select_option("whisper")
            pw.expect(second.get_by_role("button",name="Originalstimme")).to_be_disabled()
            pw.expect(line.locator("summary")).to_be_enabled()
            target.fill("Noch nicht gespeichert")
            page.locator("#language").select_option("fr")
            pw.expect(line.get_by_text("R\u00e9g\u00e9n\u00e9rer cette r\u00e9plique",exact=True)).to_be_visible()
            pw.expect(target).to_have_value("Noch nicht gespeichert")
            page.locator("#language").select_option("de")
            line.get_by_text("Diese Zeile neu rendern",exact=True).press("Enter")
            pw.expect(line.locator("summary")).to_be_focused()
            pw.expect(other).to_have_value("Separater Entwurf")
            pw.expect(second.locator("select").last).to_have_value("whisper")
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_disabled()
            pw.expect(panel.get_by_role("button",name="Aktuelle Aufnahmen exportieren")).to_be_hidden()
            pw.expect(projects).to_be_disabled()
            assert len(calls)==6
            second.get_by_role("button",name="Änderungen an dieser Zeile verwerfen").press("Enter")
            pw.expect(second.locator("summary")).to_be_focused()
            pw.expect(other).to_have_value(original)
            pw.expect(projects).to_be_enabled()
            assert len(calls)==6
            pw.expect(panel.get_by_text("Stapel starten",exact=True)).to_be_enabled()
            role_only=line.get_by_role("textbox",name="Rolle",exact=True)
            prior=quick.action(server,dict(action="open",id=projects.input_value()))
            role_only.fill("Guard Alpha")
            panel.get_by_role("button",name="Geänderte Zeilen neu rendern").press("Enter")
            pw.expect(line.locator("summary")).to_be_focused(timeout=15000)
            renamed=quick.action(server,dict(action="open",id=projects.input_value()))
            assert len(calls)==6 and renamed["rows"][0]==prior["rows"][0]|{"role":"Guard Alpha"}
            assert renamed["rows"][1:]==prior["rows"][1:]
            target.fill("Korrektur A")
            preview_edits=panel.get_by_role("button",name="Vor dem Speichern betroffene Aufnahmen prüfen")
            preview_edits.press("Enter")
            impact=panel.locator(".edit-impact")
            pw.expect(impact).to_contain_text("Neu zu rendernde Aufnahmen · 1")
            other.fill("Korrektur B")
            pw.expect(impact).to_be_hidden()
            preview_edits.press("Enter")
            pw.expect(impact).to_contain_text("Neu zu rendernde Aufnahmen · 2")
            assert impact.locator("option").all_text_contents()[1:]==["Scene/Guard/a.wav","Scene/Guard/b.wav"]
            impact.locator("select").select_option("1")
            pw.expect(second.locator("summary")).to_be_focused()
            assert len(calls)==6
            pw.expect(second.locator("summary strong")).to_be_visible()
            pw.expect(second.locator("summary strong")).to_contain_text("Ungespeichert")
            assert page.evaluate("!window.dispatchEvent(new Event('beforeunload',{cancelable:true}))")
            def interrupt_second(route):
                body = route.request.post_data_json
                if body.get("action")=="process" and body.get("index")==1:
                    route.abort()
                else:
                    route.continue_()
            page.route("**/api/quick-audio",interrupt_second)
            render_edits = panel.get_by_role("button",name="Geänderte Zeilen neu rendern")
            render_edits.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused(timeout=15000)
            pw.expect(line.locator("summary strong")).to_be_hidden()
            pw.expect(second.locator("summary strong")).to_be_visible()
            pw.expect(other).to_have_value("Korrektur B")
            assert len(calls)==7
            page.unroute("**/api/quick-audio",interrupt_second)
            completed=[]
            recoveries=[]
            def lose_render_reply(route):
                body=route.request.post_data_json
                if body.get("action")=="process" and body.get("index")==1:
                    response=route.fetch()
                    assert response.ok
                    completed.append(response.json()["revision"])
                    route.abort()
                elif body.get("action")=="recover_render":
                    recoveries.append(body["render_request"])
                    if len(recoveries)==1:
                        route.abort()
                    else:
                        route.continue_()
                else:
                    route.continue_()
            page.route("**/api/quick-audio",lose_render_reply)
            render_edits.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused(timeout=15000)
            pw.expect(second.locator("summary strong")).to_be_visible()
            pw.expect(other).to_have_value("Korrektur B")
            assert len(completed)==len(recoveries)==1 and len(calls)==8
            render_edits.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused(timeout=15000)
            pw.expect(second.locator("summary strong")).to_be_hidden()
            page.unroute("**/api/quick-audio",lose_render_reply)
            assert len(completed)==1 and len(recoveries)==2 and recoveries[0]==recoveries[1]
            assert len(calls)==8
            latest = quick.action(server,dict(action="open",id=projects.input_value()))
            assert [r["target"] for r in latest["rows"]] == ["Korrektur A","Korrektur B","Hallo"]
            # The next click must not silently mark a changed draft as already saved.
            completed.clear()
            recoveries.clear()
            second_role=second.get_by_role("textbox",name="Rolle",exact=True)
            saved_role=second_role.input_value()
            second_role.fill("Temporary guard")
            page.route("**/api/quick-audio",lose_render_reply)
            render_edits.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused()
            assert len(completed)==len(recoveries)==1
            second_role.fill("Updated guard")
            render_edits.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused()
            pw.expect(second_role).to_have_value("Updated guard")
            pw.expect(second.locator("summary strong")).to_be_visible()
            assert len(completed)==1 and len(recoveries)==2
            assert quick.action(server,dict(action="open",id=projects.input_value()))["rows"][1]["role"]=="Temporary guard"
            page.unroute("**/api/quick-audio",lose_render_reply)
            second_role.fill(saved_role)
            render_edits.press("Enter")
            pw.expect(second.locator("summary strong")).to_be_hidden()
            latest=quick.action(server,dict(action="open",id=projects.input_value()))
            assert latest["rows"][1]["role"]==saved_role and len(calls)==8
            assert page.evaluate("window.dispatchEvent(new Event('beforeunload',{cancelable:true}))")
            panel.get_by_role("button",name="Aktuelle Aufnahmen exportieren").press("Enter")
            pw.expect(output).to_contain_text("Exports")
            revised = Path(output.text_content())
            assert revised != initial and initial.exists()
            assert len(list(revised.rglob("*.wav")))==3
            per_clip = line.get_by_label("Originalsprache dieser Zeile")
            pw.expect(per_clip).to_be_visible()
            pw.expect(line.get_by_text("Sprechfenster 1000 ms · DE 1000 ms (0 ms) · Original 1000 ms",exact=True)).to_be_visible()
            pw.expect(per_clip.locator("option")).to_have_count(100)
            info=line.locator(".clip-language-status")
            batch_language=panel.get_by_role("combobox",name="Original",exact=True)
            prior_language=batch_language.input_value()
            pw.expect(per_clip).to_have_value("batch")
            batch_language.select_option("ja")
            pw.expect(info).to_contain_text("Nächste Vertonung · Japanisch → Deutsch")
            pw.expect(info).to_contain_text("Bisherige Aufnahme · Deutsch → Deutsch")
            batch_language.select_option(prior_language)
            pw.expect(info).not_to_contain_text("Nächste Vertonung")
            per_clip.select_option("auto")
            pw.expect(per_clip).to_have_value("auto")
            pw.expect(info).to_contain_text("Deutsch → Deutsch")
            pw.expect(info).not_to_contain_text("Bisherige Aufnahme")
            per_clip.select_option("fr")
            pw.expect(info).to_contain_text("Bisherige Aufnahme · Deutsch → Deutsch")
            pw.expect(info).to_contain_text("Nächste Vertonung · Französisch → Deutsch")
            pw.expect(info).to_contain_text("· Deutsch")
            pw.expect(target).to_have_value("Korrektur A")
            def missing_check(*args):
                raise ValueError("speech_setup")
            monkeypatch.setattr(quick,"recognize_recording",missing_check)
            line.get_by_text("Diese Zeile neu rendern",exact=True).press("Enter")
            pw.expect(line.locator("summary")).to_contain_text("Aussprache ungeprüft")
            pw.expect(per_clip).to_have_value("fr")
            pw.expect(info).not_to_contain_text("Bisherige Aufnahme")
            pw.expect(info).to_contain_text("Französisch → Deutsch")
            pw.expect(panel.get_by_text("Einrichten und nach dem Speichern fortsetzen",exact=True)).to_be_visible()
            partial = quick.action(server,dict(action="open",id=projects.input_value()))
            assert partial["locale"]=="auto" and partial["rows"][0]["language"]=="fr"
            assert partial["rows"][1:]==latest["rows"][1:]
            assert len(calls)==9
            jump = panel.get_by_label("Zeile zur Prüfung öffnen")
            pw.expect(jump.locator("option")).to_have_count(3)
            pw.expect(jump.locator("option").nth(1)).to_contain_text("Aussprache ungeprüft")
            jump.select_option("1")
            pw.expect(second.locator("summary")).to_be_focused()
            pw.expect(second.locator("summary")).to_be_in_viewport()
            jump.select_option("0")
            pw.expect(line.locator("summary")).to_be_focused()
            assert panel.evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
            monkeypatch.setattr(quick,"recognize_recording",lambda *args:"Korrektur A")
            start.press("Enter")
            pw.expect(line.locator("summary")).not_to_contain_text("Aussprache ungeprüft")
            pw.expect(output).to_contain_text("Exports")
            checked = quick.action(server,dict(action="open",id=projects.input_value()))
            assert len(calls)==9 and checked["rows"][0]["heard"]=="Korrektur A"
            assert checked["rows"][0]["take_file"]==partial["rows"][0]["take_file"]
            assert checked["rows"][1:]==latest["rows"][1:]
            pw.expect(jump.locator("option")).to_have_count(2)
            pw.expect(jump.locator("option").last).to_contain_text("Guard/b.wav")
            if not line.evaluate("node=>node.open"):
                line.locator("summary").press("Enter")
            source_edit=line.locator("textarea").first
            old_words=source_edit.input_value()
            source_edit.fill("Korrigierter Originaltext")
            warning=line.get_by_text("Stimmvorlage geändert. Weitere Aufnahmen zum Neuberechnen (1)")
            pw.expect(warning).to_be_visible()
            source_edit.fill(old_words)
            pw.expect(warning).to_be_hidden()
            source_edit.fill("Korrigierter Originaltext")
            line.get_by_text("Diese Zeile neu rendern",exact=True).press("Enter")
            pw.expect(second.locator("summary")).to_contain_text("Neue Stimme vorgemerkt")
            pw.expect(panel.get_by_role("button",name="Aktuelle Aufnahmen exportieren")).to_be_hidden()
            assert len(calls)==10
            voices=panel.get_by_role("button",name="Nur vorgemerkte Stimmänderungen rendern (1)")
            voices.press("Enter")
            pw.expect(second.locator("summary")).to_be_focused()
            pw.expect(voices).to_be_hidden()
            assert len(calls)==11
            panel.get_by_role("button",name="Aktuelle Aufnahmen exportieren").press("Enter")
            pw.expect(output).to_contain_text("Exports")
            refreshed=quick.action(server,dict(action="open",id=projects.input_value()))
            assert len(calls)==11 and refreshed["rows"][2]==checked["rows"][2]
            assert refreshed["rows"][1]["previous_file"]==checked["rows"][1]["take_file"]
            # A damaged middle clip must not strand the rest of the batch.
            listing=threading.Event()
            resume_list=threading.Event()
            original_action=quick.action
            def delayed_list(owner,data,**kwargs):
                response=original_action(owner,data,**kwargs)
                if data["action"]=="list":
                    listing.set()
                    assert resume_list.wait(20)
                return response
            with monkeypatch.context() as slow:
                slow.setattr(quick,"action",delayed_list)
                try:
                    panel.get_by_role("button",name="Auswahl leeren").press("Enter")
                    assert listing.wait(10)
                    monkeypatch.setattr(quick,"recognize_recording",
                                        lambda d,a,l: ("Hallo","de") if l=="auto" else "Hallo")
                    source_bytes = base64.b64decode(clip())
                    def wav(name,data):
                        return {"name":name,"mimeType":"audio/wav","buffer":data}
                    panel.locator('input[type="file"]').first.set_input_files([
                        wav("a.wav",source_bytes),wav("bad.wav",b"broken"),wav("c.wav",source_bytes)])
                    pw.expect(panel.locator("output")).to_contain_text("bad.wav")
                    pw.expect(start).to_be_enabled()
                finally:
                    resume_list.set()
            start.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("2 Aufnahmen",timeout=15000)
            broken_id = projects.input_value()
            before = quick.action(server,dict(action="open",id=broken_id))
            assert [r["take"] for r in before["rows"]]==[True,False,True]
            assert len(calls)==13
            partial = download_report()
            assert partial["total"]==partial["uploaded"]==3 and partial["takes"]==2
            assert partial["intake"]["presented"]==3 and not any(partial["intake"]["excluded"].values())
            assert partial["verified_export"] is None
            assert partial["detected_languages"]=={"de":2}
            assert sum(partial["by_status"].values())==3
            assert [r["path"] for r in partial["clips"]]==["a.wav","bad.wav","c.wav"]
            assert partial["clips"][1]["source_error"] and partial["clips"][1]["needs_review"]
            first_clip=panel.locator("details").filter(has=page.locator("summary").filter(has_text="a.wav ")).last
            if not first_clip.evaluate("d=>d.open"):
                first_clip.locator(":scope > summary").press("Enter")
            first_voice=first_clip.locator("select").filter(has=page.locator("option",has_text="c.wav"))
            pw.expect(first_voice).to_be_visible()
            pw.expect(first_voice.locator("option[value='1']")).to_have_count(0)
            pw.expect(first_voice.locator("option[value='2']")).to_have_count(1)
            assert not any(key in r for r in partial["clips"] for key in ("source","target","take_file","source_file"))
            pw.expect(report).to_contain_text("1 · Audio und FFmpeg prüfen")
            report.get_by_role("button",name="bad.wav",exact=True).press("Enter")
            pw.expect(panel.locator("summary:focus")).to_contain_text("bad.wav")
            panel.locator("summary:focus").press("Enter")
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(broken_id)
            pw.expect(report).to_be_visible()
            assert download_report()==partial
            project_dir = Path(before["output"]).parent
            assert not (project_dir/"Exports").exists()
            part_button = panel.get_by_role("button",name="Teilexport · 2 von 3 Aufnahmen")
            pw.expect(part_button).to_be_visible()
            part_button.press("Enter")
            pw.expect(output).to_contain_text("DE-partial-")
            part_dir = Path(output.text_content())
            assert {p.name for p in part_dir.iterdir()}=={"a.wav","c.wav"}
            for i in (0,2):
                take=before["rows"][i]
                assert (part_dir/take["path"]).read_bytes()==quick.read(project_dir,take,"take")
            receipt = download_report()
            assert receipt["verified_export"] is None
            assert [r["exported_path"] for r in receipt["clips"]]==["a.wav",None,"c.wav"]
            assert receipt["verified_partial_export"]=={"count":2,"revision":before["revision"]}
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(broken_id)
            pw.expect(report).to_be_visible()
            assert download_report()==receipt
            changed=part_dir/"a.wav"
            original_take=changed.read_bytes()
            unexpected=[]
            def track_download(download):
                unexpected.append(download)
            page.on("download",track_download)
            finish_read=threading.Event()
            stable_read=quick.read_stable_bytes
            def unavailable(path,**kwargs):
                if path==changed:
                    finish_read.wait(15)
                    raise PermissionError()
                return stable_read(path,**kwargs)
            with monkeypatch.context() as delayed:
                delayed.setattr(quick,"read_stable_bytes",unavailable)
                save=report.get_by_role("button",name="Bericht als JSON speichern")
                save.press("Enter")
                try:
                    pw.expect(report).to_contain_text("Dateien werden geprüft")
                    pw.expect(save).to_be_disabled()
                finally:
                    finish_read.set()
                pw.expect(panel).to_contain_text("Export fehlgeschlagen")
                pw.expect(report).not_to_contain_text("Dateien werden geprüft")
                pw.expect(save).to_be_enabled()
                assert not unexpected
            changed.write_bytes(b"edited externally")
            report.get_by_role("button",name="Bericht als JSON speichern").press("Enter")
            pw.expect(panel).to_contain_text("Der Ausgabeordner wurde verändert")
            page.remove_listener("download",track_download)
            assert not unexpected and changed.read_bytes()==b"edited externally"
            changed.write_bytes(original_take)
            assert download_report()==receipt
            assert quick.action(server,dict(action="open",id=broken_id))==before
            broken = panel.locator("details").filter(has=page.locator("summary").filter(has_text="bad.wav"))
            broken.locator("summary").press("Enter")
            repair = broken.get_by_role("button",name="Korrigierte Audiodatei wählen")
            with page.expect_file_chooser(timeout=5000) as chooser:
                repair.press("Enter")
            chooser.value.set_files(wav("still-broken.wav",b"unreadable"))
            pw.expect(panel.locator("output")).to_contain_text("Audio und FFmpeg prüfen")
            assert quick.action(server,dict(action="open",id=broken_id))==before
            with page.expect_file_chooser(timeout=5000) as chooser:
                repair.press("Enter")
            chooser.value.set_files(wav("corrected.wav",source_bytes))
            pw.expect(broken.locator("summary")).to_be_focused()
            pw.expect(broken.locator("summary")).to_contain_text("Noch keine Aufnahme")
            start.press("Enter")
            pw.expect(output).to_contain_text("Exports",timeout=15000)
            after = quick.action(server,dict(action="open",id=broken_id))
            pw.expect(broken.locator("summary")).to_contain_text("Korrigierte Quelle")
            assert len(calls)==14 and (Path(output.text_content())/"bad.wav").is_file()
            complete = download_report()
            assert complete["verified_export"]=={"count":3,"revision":after["revision"]}
            assert complete["takes"]==3 and complete["detected_languages"]=={"de":3}
            assert complete["pending_languages"]=={}
            assert all(c["pending_language"] is None for c in complete["clips"])
            pw.expect(part_button).to_be_hidden()
            assert complete["verified_partial_export"] is None
            assert [r["exported_path"] for r in complete["clips"]]==["a.wav","bad.wav","c.wav"]
            assert Path(output.text_content())!=part_dir
            assert {p.name for p in part_dir.iterdir()}=={"a.wav","c.wav"}
            assert complete["clips"][1]["original_hash"]==partial["clips"][1]["source_hash"]
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(broken_id)
            pw.expect(report).to_be_visible()
            assert download_report()==complete
            altered = Path(output.text_content())/"bad.wav"
            altered.write_bytes(b"edited outside")
            panel.get_by_role("button",name="Aktuelle Aufnahmen exportieren").press("Enter")
            pw.expect(output).to_contain_text("Der Ausgabeordner wurde verändert")
            unverified = download_report()
            assert unverified["verified_export"] is None
            assert all(r["exported_path"] is None for r in unverified["clips"])
            assert altered.read_bytes()==b"edited outside"
            assert all(before["rows"][i]==after["rows"][i] for i in (0,2))
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            roles=panel.get_by_role("checkbox",name="Unterordner als Rollennamen")
            roles.check()
            share=panel.get_by_role("checkbox",name="Eine Stimmvorlage pro Ordner")
            pw.expect(share).not_to_be_checked()
            share.press("Space")
            picker.set_input_files(folder/"Guard")
            start.press("Enter")
            pw.expect(output).to_contain_text("Exports",timeout=15000)
            shared_id=projects.input_value()
            shared=quick.action(server,dict(action="open",id=shared_id))
            assert [r["voice"] for r in shared["rows"]]==[0,0]
            # A completed export can still need review after the browser is closed.
            receipt=tmp_path/"QuickAudio"/shared_id/"project.json"
            flagged=quick.read_json(receipt)
            for row in flagged["rows"]:
                row.update(issue="",timing_review=False,contour="line")
            flagged["rows"][0]["timing_review"]=True
            mismatch=flagged["rows"][1]
            mismatch["issue"]="pronunciation_review"
            mismatch.update(backend="cpu",cpu_fallback=True)
            mismatch["mismatch_jumps"]=[[650,7,9],[900,34,37]]
            mismatch["target"]="\U00010400 Noch 1,5 Sekunden bis zur Brücke."
            mismatch["heard"]="\U00010400 Noch 15 Sekunden bis direkt zur Tür."
            mismatch["pronunciation_ranges"]=quick.pronunciation_ranges(mismatch["target"],mismatch["heard"])
            quick.write_receipt(receipt,flagged)
            before_review=list(calls)
            page.reload()
            panel.get_by_role("button",name="Zeile zur Prüfung öffnen (2)",exact=True).press("Enter")
            # A pronunciation mismatch ranks above timing alone in the picker.
            # Sequential playback and marking still start at the first line.
            review_options=panel.get_by_label("Zeile zur Prüfung öffnen",exact=True).locator("option")
            pw.expect(review_options).to_have_count(3)
            assert review_options.evaluate_all("opts=>opts.map(o=>o.value)")==["","1","0"]
            advance=panel.get_by_role("button",name="Als geprüft markieren und weiter",exact=True)
            advance.press("Enter")
            pw.expect(panel.locator("summary").filter(has_text=flagged["rows"][1]["path"]).last).to_be_focused()
            pw.expect(advance).to_have_count(0)
            listen=panel.get_by_role("button",name="Abweichung anhören · 15 · 650 ms",exact=True)
            take=listen.locator("..").locator("audio").first
            take.evaluate("""a=>a.addEventListener("play",()=>{
                a.dataset.seekTest=String(a.currentTime); a.pause();
            },{once:true})""")
            listen.press("Enter")
            pw.expect(take).to_have_attribute("data-seek-test",re.compile(".+"))
            assert abs(float(take.get_attribute("data-seek-test"))-.25)<.03
            pw.expect(take).to_have_attribute("data-kind","take")
            first_url=take.get_attribute("src")
            take.evaluate("""a=>a.addEventListener("play",()=>{
                a.dataset.seekNext=String(a.currentTime); a.pause();
            },{once:true})""")
            panel.get_by_role("button",name="Abweichung anhören · Tür · 900 ms",exact=True).click()
            pw.expect(take).to_have_attribute("data-seek-next",re.compile(".+"))
            assert abs(float(take.get_attribute("data-seek-next"))-.5)<.03
            assert take.get_attribute("src")==first_url
            jump=panel.get_by_role("button",name="Im Zieltext auswählen · 1,5",exact=True)
            second=panel.get_by_role("button",name="Im Zieltext auswählen · Brücke",exact=True)
            extra=panel.get_by_role("button",name="Zusatz im Zieltext verorten · direkt",exact=True)
            extra.press("Enter")
            field=panel.locator("textarea:focus")
            pw.expect(field).to_have_value(mismatch["target"])
            assert field.evaluate("e=>e.selectionStart===e.selectionEnd && e.value.slice(e.selectionStart)==='zur Brücke.'")
            jump.click()
            pw.expect(field).to_have_value(mismatch["target"])
            assert field.evaluate("e=>e.value.slice(e.selectionStart,e.selectionEnd)")=="1,5"
            field.fill("Entwurf")
            pw.expect(second).to_be_disabled()
            pw.expect(extra).to_be_disabled()
            pw.expect(jump).to_be_disabled()
            field.fill(mismatch["target"])
            pw.expect(jump).to_be_enabled()
            second.press("Enter")
            pw.expect(field).to_have_value(mismatch["target"])
            assert field.evaluate("e=>e.value.slice(e.selectionStart,e.selectionEnd)")=="Brücke"
            pw.expect(panel.locator("mark:visible").last).to_have_text("Tür")
            flagged=quick.read_json(receipt)
            assert flagged["rows"][0]["reviewed_hash"]==flagged["rows"][0]["take_hash"]
            assert not flagged["rows"][1].get("reviewed_hash")
            page.reload()
            panel.get_by_role("button",name="Zeile zur Prüfung öffnen (1)",exact=True).press("Enter")
            pw.expect(panel.locator("summary").filter(has_text=flagged["rows"][1]["path"]).last).to_be_focused()
            assert calls==before_review and quick.read_json(receipt)==flagged
            panel.get_by_role("button",name="Als geprüft markieren",exact=True).press("Enter")
            undo=panel.get_by_role("button",name="Prüfung zurücknehmen",exact=True)
            pw.expect(undo).to_be_visible()
            reviewed=download_report()
            assert reviewed["review"]==0 and reviewed["clips"][1]["reviewed"]
            assert reviewed["clips"][1]["issue"]=="pronunciation_review"
            assert reviewed["clips"][1]["cpu_fallback"] and reviewed["cpu_fallbacks"]==1
            pw.expect(report.locator(".rendered-devices")).to_contain_text("Automatisch von Vulkan auf CPU gewechselt × 1")
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(shared_id)
            panel.locator("summary").filter(has_text=flagged["rows"][1]["path"]).last.click()
            undo.press("Enter")
            pw.expect(panel.get_by_role("button",name="Als geprüft markieren",exact=True)).to_be_visible()
            assert calls==before_review and download_report()["review"]==1
            retry=panel.get_by_role("checkbox",name="Bei abweichender Aussprache")
            pw.expect(retry).not_to_be_checked()
            budget=panel.locator(".retry-limit")
            pw.expect(budget).to_be_hidden()
            retry.check()
            budget.select_option("1")
            start.click()
            pw.expect(output).to_contain_text("Exports",timeout=15000)
            pw.expect(panel.locator(".retry-count")).to_contain_text("1 von 1")
            assert server.quick_batch.snapshot()["retry_limit"]==1
            decision=download_report()
            # This fake always returns identical bytes, so it must not replace the first take.
            assert len(calls)==len(before_review)+1
            assert decision["clips"][0]["retry_outcome"] is None
            assert decision["clips"][1]["retry_outcome"]=="retained"
            assert decision["clips"][1]["issue"]=="pronunciation_review"
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(shared_id)
            pw.expect(share).to_be_checked()
            pw.expect(share).to_be_disabled()
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            pw.expect(share).to_be_enabled()
            pw.expect(share).not_to_be_checked()
            # A quiet radio line must remain playable and manually correctable.
            attempts=[]
            def uncertain(disc,raw,locale):
                if locale=="auto":
                    attempts.append(raw==source_bytes)
                    if raw==source_bytes:
                        raise ValueError("no_activity")
                    return "Hallo","de"
                return "Hallo"
            monkeypatch.setattr(quick,"recognize_recording",uncertain)
            source_menu.select_option("auto")
            panel.locator('input[type="file"]').first.set_input_files([
                wav("radio.wav",source_bytes),wav("speech.wav",source_bytes[:-2]+b"xx")])
            start.press("Enter")
            radio=panel.locator("details").filter(has=page.locator("summary").filter(has_text="radio.wav"))
            pw.expect(radio.locator("summary")).to_contain_text("Keine Sprachaktivität erkannt")
            original_report=download_report()
            assert original_report["by_status"]["no_activity"]==1 and original_report["takes"]==1
            original_take=original_report["clips"][1]["take_hash"]
            assert original_take
            radio.locator("summary").press("Enter")
            radio.get_by_role("button",name="A · Original",exact=True).press("Enter")
            pw.expect(radio.locator("audio")).to_have_attribute("data-kind","source")
            radio_id=projects.input_value()
            skip_button=radio.get_by_role("button",name="Im Stapel überspringen")
            pw.expect(skip_button).to_be_enabled()
            skip_button.press("Enter")
            pw.expect(radio.locator("summary")).to_be_focused()
            pw.expect(radio.locator("summary")).to_contain_text("Manuell übersprungen")
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            projects.select_option(radio_id)
            pw.expect(start).to_be_enabled()
            start.press("Enter")
            pw.expect(start).to_be_enabled()
            held_report=download_report()
            assert attempts==[True,False]
            assert held_report["takes"]==1 and held_report["clips"][1]["take_hash"]==original_take
            assert held_report["by_status"]["held"]==1 and not held_report["clips"][0]["needs_review"]
            assert held_report["verified_export"] is None
            pw.expect(panel.get_by_role("button",name="Teilexport · 1 von 2 Aufnahmen")).to_be_visible()
            assert held_report["clips"][0]["issue"]=="no_activity"
            assert held_report["clips"][0]["exported_path"] is None
            # A renamed original still matches. Two copies cannot cover two different clips.
            reference=tmp_path/"verified"
            reference.mkdir()
            (reference/"renamed.wav").write_bytes(source_bytes)
            (reference/"duplicate.WAV").write_bytes(source_bytes)
            (reference/"notes.txt").write_text("ignored")
            compare=report.get_by_role("button",name="Referenzordner vergleichen")
            comparison=report.locator(".reference-results")
            def compare_folder(keyboard):
                with page.expect_file_chooser() as picker:
                    if keyboard:
                        compare.press("Enter")
                    else:
                        compare.click()
                picker.value.set_files(reference)
                pw.expect(compare).to_be_enabled()
            compare_folder(True)
            pw.expect(comparison).to_contain_text("Identische Dateien · 1 / 2")
            pw.expect(comparison).to_contain_text("Fehlen im Stapel · 1 · Zusätzlich im Stapel · 1")
            counts=comparison.locator(".matched-languages")
            pw.expect(counts).to_have_text("Keine Sprache erkannt · 1 / 2")
            pw.expect(comparison).to_contain_text("Manuell übersprungen")
            pw.expect(comparison).to_contain_text("speech.wav")
            pw.expect(comparison).to_contain_text("anderes Dateiformat · 1")
            assert "notes.txt" not in comparison.inner_text()
            assert download_report()==held_report
            snapshot=download_reference_comparison(page,report)
            assert snapshot["ignored_files"]==1 and snapshot["matched"]==1
            assert snapshot["extra"]==snapshot["missing"]==1
            pair=next(g for g in snapshot["groups"] if g["matched"])
            assert pair["references"]==["duplicate.WAV","renamed.wav"]
            assert pair["clips"][0]["held"] and pair["missing"]==1
            assert "verified/" not in str(snapshot) and "notes.txt" not in str(snapshot)
            (reference/"duplicate.WAV").write_bytes(source_bytes[:-2]+b"xx")
            page.set_viewport_size({"width":1280,"height":800})
            compare_folder(False)
            pw.expect(comparison).to_contain_text("Identische Dateien · 2 / 2")
            pw.expect(counts.locator("li")).to_have_text(["Keine Sprache erkannt · 1 / 2","Deutsch · 1 / 2"])
            picker_language=comparison.get_by_role("combobox")
            picker_language.select_option("de")
            pw.expect(comparison.get_by_role("button",name="radio.wav")).to_have_count(0)
            comparison.get_by_role("button",name="speech.wav").press("Enter")
            pw.expect(panel.locator("summary").filter(has_text="speech.wav").last).to_be_focused()
            picker_language.select_option("")
            comparison.locator("summary").press("Enter")
            pw.expect(comparison).to_contain_text("renamed.wav")
            assert comparison.evaluate("node=>node.scrollWidth<=node.clientWidth+1")
            page.set_viewport_size({"width":390,"height":844})
            assert comparison.evaluate("node=>node.scrollWidth<=node.clientWidth+1")
            def changed_batch(route):
                assert route.request.post_data_json=={"action":"revision","id":radio_id}
                response=route.fetch()
                current=response.json()
                current["revision"]+=1
                route.fulfill(response=response,json=current)
            save_comparison=report.get_by_role("button",name="Vergleich als JSON speichern")
            page.route("**/api/quick-audio",changed_batch)
            downloads=[]
            def track_download(download):
                downloads.append(download)
            page.on("download",track_download)
            save_comparison.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Stapel erneut öffnen")
            assert not downloads
            page.remove_listener("download",track_download)
            compare_folder(True)
            pw.expect(save_comparison).to_have_count(0)
            pw.expect(comparison).to_contain_text("Stapel erneut öffnen")
            pw.expect(comparison).not_to_contain_text("2 / 2")
            page.unroute("**/api/quick-audio",changed_batch)
            (reference/"empty.wav").touch()
            compare_folder(True)
            pw.expect(save_comparison).to_have_count(0)
            pw.expect(comparison).to_contain_text("Leere Datei")
            pw.expect(comparison).not_to_contain_text("2 / 2")
            report.get_by_role("button",name="Vergleich schließen").press("Enter")
            pw.expect(compare).to_be_focused()
            pw.expect(comparison).to_be_empty()
            pw.expect(report.get_by_role("button",name="Vergleich schließen")).to_have_count(0)
            assert attempts==[True,False]
            panel.get_by_role("combobox",name="Manuell übersprungen").select_option("0")
            pw.expect(radio.locator("summary")).to_be_focused()
            radio.get_by_role("button",name="A · Original",exact=True).press("Enter")
            pw.expect(radio.locator("audio")).to_have_attribute("data-kind","source")
            restore_button=radio.get_by_role("button",name="Wieder in den Stapel aufnehmen")
            pw.expect(restore_button).to_be_enabled()
            restore_button.press("Enter")
            pw.expect(radio.locator("summary")).to_contain_text("Keine Sprachaktivität erkannt")
            radio.get_by_label("Originalsprache dieser Zeile").select_option("en")
            pw.expect(radio.get_by_role("button",name="Im Stapel überspringen")).to_be_disabled()
            radio.get_by_label("Original",exact=True).fill("Hello")
            radio.get_by_label("Deutsch",exact=True).fill("Hallo")
            radio.get_by_text("Diese Zeile neu rendern",exact=True).press("Enter")
            pw.expect(radio.get_by_role("button",name="B · DE",exact=True)).to_be_visible()
            corrected=download_report()
            assert corrected["takes"]==2 and corrected["clips"][0]["source_language"]=="en"
            assert corrected["clips"][1]["take_hash"]==original_take
            assert "held" not in corrected["by_status"]
            assert corrected["clips"][0]["detected_language"] is None
            variant=radio.get_by_role("button",name="Alternative rendern",exact=True)
            swap=radio.get_by_role("button",name="Vorherige Aufnahme übernehmen",exact=True)
            pw.expect(variant).to_be_enabled()
            with page.expect_response(lambda r:r.url.endswith("/api/quick-audio") and
                                      r.request.post_data_json["action"]=="alternate_take") as response:
                variant.press("Enter")
            assert response.value.json()["row"]["take_variant"]==corrected["revision"]
            pw.expect(swap).to_be_enabled()
            swap.press("Enter")
            pw.expect(radio.locator("summary")).to_be_focused()
            assert download_report()["clips"]==corrected["clips"]
            radio.get_by_label("Deutsch",exact=True).fill("Weitere Änderung")
            pw.expect(swap).to_be_disabled()
            pw.expect(variant).to_be_disabled()
            radio.get_by_label("Deutsch",exact=True).fill("Hallo")
            pw.expect(swap).to_be_enabled()
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            # Analysis is explicit and keeps going after an unrecognizable clip.
            detections=iter([("Bridge","en"),("Brücke","de")])
            monkeypatch.setattr(quick,"recognize_recording",lambda *a:next(detections))
            with page.expect_file_chooser() as picker:
                panel.get_by_role("button",name="Dateien",exact=True).click()
            picker.value.set_files([wav("first.wav",source_bytes),wav("bad.wav",b"bad"),wav("last.wav",source_bytes)])
            scan=panel.get_by_role("button",name="Nur transkribieren",exact=True)
            pw.expect(scan).to_be_enabled()
            before_scan=list(calls)
            scan.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Transkript vorhanden · 2 / 3",timeout=15000)
            analysis=download_report()
            assert analysis["by_status"]=={"transcribed":2,"audio_error":1}
            jump_menu=report.get_by_role("combobox",name="2 · Transkript vorhanden")
            expected_paths=[c["path"] for c in analysis["clips"] if c["status"]=="transcribed"]
            assert jump_menu.locator("option").all_text_contents()[1:]==expected_paths
            jump_menu.select_option(index=2)
            pw.expect(panel.locator("summary:focus")).to_contain_text(expected_paths[1])
            pw.expect(jump_menu).to_have_value("")
            panel.locator("summary:focus").press("Enter")
            assert analysis["review"]==1 and analysis["transcripts"]==2
            assert analysis["takes"]==0 and analysis["verified_export"] is None
            assert "Bridge" not in json.dumps(analysis)
            assert calls==before_scan and analysis["detected_languages"]=={"en":1,"de":1}
            assert analysis["pending_languages"]=={"en":1,"de":1,"unknown":1}
            assert sorted(c["pending_language"] for c in analysis["clips"])==["de","en","unknown"]
            # Two identical inputs have conflicting detection results. One
            # matching reference cannot establish which result to count.
            (reference/"empty.wav").unlink()
            compare_folder(True)
            pw.expect(counts).to_have_text("Kopien nicht eindeutig zuordenbar · 1 / 2")
            ambiguous=download_reference_comparison(page,report)
            assert ambiguous["matched_languages"]=={"ambiguous":1} and ambiguous["missing"]==1
            assert ambiguous["extra_languages"]=={"ambiguous":1,"unknown":1}
            picker_language.select_option("extra:unknown")
            pw.expect(comparison.get_by_role("button")).to_have_count(1)
            pw.expect(comparison.get_by_role("button",name="bad.wav")).to_be_visible()
            group=next(g for g in ambiguous["groups"] if g["ambiguous_language"])
            assert group["extra"]==1 and group["matched"]==1 and len(group["clips"])==2
            assert "Bridge" not in str(ambiguous) and "Brücke" not in str(ambiguous)
            picker_language.select_option("ambiguous")
            pw.expect(comparison.get_by_role("button")).to_have_count(2)
            (reference/"duplicate.WAV").write_bytes(source_bytes)
            compare_folder(False)
            pw.expect(counts.locator("li")).to_have_text(["Englisch · 1 / 2","Deutsch · 1 / 2"])
            assert download_report()==analysis
            pending=panel.get_by_role("combobox",name="Offene Zeilen nach erkannter Sprache")
            pending.select_option("en")
            unknown=panel.get_by_role("checkbox",name="Auch ohne erkannte Sprache zurückstellen · 1")
            pw.expect(unknown).not_to_be_checked()
            hold_one=panel.get_by_role("button",name="Auswahl zurückstellen · 1")
            hold_one.click()
            undo_one=panel.get_by_role("button",name="Sprachauswahl aufheben · 1")
            pw.expect(undo_one).to_be_visible()
            assert download_report()["by_status"]=={"transcribed":1,"language_hold":1,"audio_error":1}
            undo_one.click()
            pw.expect(pending).to_be_visible()
            analysis=analysis|{"revision":analysis["revision"]+2}
            assert download_report()==analysis
            pending.select_option("en")
            unknown.press("Space")
            apply_language=panel.get_by_role("button",name="Auswahl zurückstellen · 2")
            inspect_holds=panel.get_by_role("combobox",name="Vor dem Zurückstellen prüfen")
            options=inspect_holds.locator("option")
            pw.expect(options).to_have_count(3)
            pw.expect(options.nth(1)).to_contain_text("bad.wav · Keine Sprache erkannt · Audio und FFmpeg prüfen")
            pw.expect(options.nth(2)).to_contain_text("last.wav · Deutsch")
            pending.select_option("de")
            pw.expect(options.nth(2)).to_contain_text("first.wav · Englisch")
            pending.select_option("")
            pw.expect(inspect_holds).to_be_hidden()
            pending.select_option("en")
            inspect_holds.focus()
            inspect_holds.press("ArrowDown")
            pw.expect(panel.locator("summary:focus")).to_contain_text("bad.wav")
            assert download_report()==analysis
            apply_language.press("Enter")
            pw.expect(start).to_be_focused()
            grouped=download_report()
            assert grouped["by_status"]=={"transcribed":1,"language_hold":2}
            assert {r["path"]:r["held_for_language"] for r in grouped["clips"]}=={
                "bad.wav":"en","first.wav":None,"last.wav":"en"}
            ready_text=panel.get_by_label("Abgeschlossene Textaufträge",exact=True)
            page.reload()
            pw.expect(ready_text.locator("option").nth(1)).to_contain_text("Zurückgestellte Zeilen · 2")
            ready_text.select_option(index=1)
            clear_language=panel.get_by_role("button",name="Sprachauswahl aufheben · 2")
            pw.expect(clear_language).to_be_visible()
            assert download_report()==grouped
            clear_language.press("Enter")
            pw.expect(pending).to_be_visible()
            assert download_report()["clips"]==analysis["clips"] and calls==before_scan
            script=panel.locator(".script-sheet")
            script.locator("summary").press("Enter")
            with page.expect_download() as grab:
                script.get_by_role("button",name="Tabelle speichern").click()
            table=grab.value.path().read_bytes().decode("utf-8-sig")
            assert table.startswith("Datei\tOriginal\tZiel\tStand") and "first.wav\tBridge\t\t" in table
            changed=table.replace("first.wav\tBridge\t\t","first.wav\tBridge\tBrücke\t")
            sheet_id=projects.input_value()
            def upload_sheet():
                with page.expect_file_chooser() as picker:
                    script.get_by_role("button",name="Tabelle prüfen").click()
                picker.value.set_files([dict(name="script.tsv",mimeType="text/tab-separated-values",
                                             buffer=changed.encode())])
            upload_sheet()
            pw.expect(script).to_contain_text("Geänderte Zeilen · 1")
            def saved_target():
                entries=quick.action(server,dict(action="open",id=sheet_id))["rows"]
                return next(r for r in entries if r["path"]=="first.wav")["target"]
            assert not saved_target()
            script.get_by_role("button",name="Texte übernehmen").press("Enter")
            pw.expect(start).to_be_focused()
            assert saved_target()=="Brücke" and calls==before_scan
            script.locator("summary").press("Enter")
            upload_sheet()
            pw.expect(panel.locator("output")).to_contain_text("Stapel erneut öffnen")
            pw.expect(panel.locator("output")).to_contain_text("TSV #3")
            assert saved_target()=="Brücke"
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            # A consent pause must resume the text pass without starting speech synthesis.
            monkeypatch.setattr(quick,"recognize_recording",lambda *a:("Bridge","en"))
            translations=[]
            def fake_translation(audio,source,target,locale,previous):
                translations.append(source)
                return source,"Brücke"
            monkeypatch.setattr(server.disc,"_prepare_line",fake_translation)
            with page.expect_file_chooser() as picker:
                panel.get_by_role("button",name="Dateien",exact=True).click()
            picker.value.set_files([wav("text.wav",source_bytes),wav("text2.wav",source_bytes)])
            page.route("**/api/quick-audio",interrupt_upload)
            translate_only=panel.get_by_role("button",name="Nur übersetzen",exact=True)
            translate_only.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Import unterbrochen")
            page.unroute("**/api/quick-audio",interrupt_upload)
            page.reload()
            pw.expect(panel.get_by_text("Nur übersetzen · text.wav · 0/2",exact=False).filter(visible=True)).to_be_visible()
            recent.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("1 / 2")
            pw.expect(panel.locator("output")).to_contain_text("fehlenden Dateien")
            resume_text=panel.get_by_role("button",name="Stapel fortsetzen · Nur übersetzen")
            pw.expect(resume_text).to_be_hidden()
            individual.set_input_files([wav("text2.wav",source_bytes)])
            pw.expect(resume_text).to_be_enabled()
            resume_text.press("Enter")
            accept=panel.get_by_role("button",name="Nichtkommerziell übersetzen und fortsetzen")
            pw.expect(accept).to_be_enabled(timeout=15000)
            assert not translations and calls==before_scan
            pw.expect(resume_text).to_be_hidden()
            accept.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Zieltext vorhanden · 2 / 2",timeout=15000)
            text_report=download_report()
            assert text_report["by_status"]=={"translated":2}
            assert text_report["takes"]==0 and text_report["verified_export"] is None
            assert translations==["Bridge","Bridge"] and calls==before_scan
            pw.expect(resume_text).to_be_hidden()
            page.reload()
            pw.expect(ready_text.locator("option").nth(1)).to_contain_text("Nur übersetzen · text.wav · 2/2")
            ready_text.select_option(index=1)
            pw.expect(panel.locator("output")).to_contain_text("Zieltext vorhanden · 2 / 2")
            pw.expect(translate_only).to_be_focused()
            pw.expect(projects.locator("option:checked")).to_contain_text("Nur übersetzen · text.wav · 2/2")
            assert download_report()==text_report
            row1=panel.locator("details").filter(has=page.locator("summary").filter(has_text="text.wav · "))
            row2=panel.locator("details").filter(has=page.locator("summary").filter(has_text="text2.wav · "))
            for detail in (row1,row2):
                detail.locator("summary").press("Enter")
            row1.get_by_label("Deutsch",exact=True).fill("Über die Brücke")
            row2.locator("select").last.select_option("whisper")
            save_text=panel.get_by_role("button",name="Änderungen ohne Rendern speichern")
            pw.expect(save_text).to_be_enabled()
            save_text.press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Geänderte Zeilen gespeichert · 2")
            pw.expect(row1.locator(":scope > summary")).to_be_focused()
            pw.expect(row1.locator(".saved-translations summary")).to_have_text("Gespeicherte Übersetzungen · 1")
            pw.expect(save_text).to_be_hidden()
            page.reload()
            ready_text.select_option(index=1)
            for detail in (row1,row2):
                detail.locator("summary").press("Enter")
            pw.expect(row1.get_by_label("Deutsch",exact=True)).to_have_value("Über die Brücke")
            pw.expect(row2.locator("select").last).to_have_value("whisper")
            assert translations==["Bridge","Bridge"] and calls==before_scan
            panel.get_by_role("button",name="Auswahl leeren").press("Enter")
            # A bare filename shared across two roles cannot identify the missing path.
            import hashlib
            plan=[dict(path=f"Actors/{role}/line.wav",source_hash=hashlib.sha256(source_bytes).hexdigest())
                  for role in ("A","B")]
            created=quick.action(server,dict(action="create",selection=plan,count=2))
            quick.action(server,dict(action="add",id=created["id"],revision=0,
                                     path=plan[0]["path"],audio=base64.b64encode(source_bytes).decode()))
            newer_plan=[dict(entry,path=entry["path"].replace("Actors","Extras")) for entry in plan]
            newer=quick.action(server,dict(action="create",selection=newer_plan,count=2))
            listed=quick.action(server,dict(action="list"))
            assert listed["unfinished"]==newer["id"]
            assert listed["unfinished_batches"][:2]==[dict(id=newer["id"],missing=2),dict(id=created["id"],missing=1)]
            page.reload()
            older=panel.get_by_label("Weitere offene Stapel",exact=True)
            pw.expect(older).to_be_visible()
            pw.expect(older.locator("option").filter(has_text="Actors/A/line.wav")).to_contain_text("Fehlende Dateien · 1")
            older.select_option(created["id"])
            pw.expect(missing.locator("summary")).to_contain_text("Fehlende Dateien · 1")
            assert quick.action(server,dict(action="open",id=newer["id"]))==newer
            individual.set_input_files([wav("line.wav",source_bytes)])
            pw.expect(panel.locator("output")).to_contain_text("dieselbe Auswahl")
            pw.expect(start).to_be_disabled()
            assert quick.action(server,dict(action="open",id=created["id"]))["revision"]==1
            def previous_list(route):
                if route.request.post_data_json["action"]!="list":
                    return route.continue_()
                response=route.fetch()
                data=response.json()
                for key in ("source_languages","parakeet_languages","unfinished","unfinished_batches","completed_text","review_batch","review_batches","transcribe_batch","translate_batch"):
                    data.pop(key)
                route.fulfill(response=response,json=data)
            page.route("**/api/quick-audio",previous_list)
            page.reload()
            panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            pw.expect(source_menu.locator("option")).to_have_count(12)
            pw.expect(recent).to_have_count(0)
            pw.expect(scan).to_have_count(0)
            pw.expect(translate_only).to_have_count(0)
            projects.select_option(shared_id)
            pw.expect(share).to_be_checked()
            page.unroute("**/api/quick-audio",previous_list)
            check_large_reference_comparison(server,page,panel,tmp_path,pw)
            server.disc.picker = False
            page.goto(server.url + "/")
            page.wait_for_url("**/#/models")
            pw.expect(panel).to_have_count(0)
            from said.ui.project_create import BrowserProjects
            server.browser_projects = BrowserProjects(tmp_path,server.workspaces,server.games)
            server.model_setup = None
            server.disc.picker = True
            page.goto(server.url + "/#/projects")
            page.reload()
            for tag in interface_locales():
                labels = json.loads((catalog.parent.parent/tag/"strings.json").read_bytes())
                page.locator("#language").select_option(tag)
                buttons = page.locator(".start-types")
                for kind in ("audiobook","book","picturebook","comic","manga"):
                    button = buttons.locator(f'button[value="{kind}"]')
                    key = "picture" if kind=="picturebook" else kind
                    pw.expect(button).to_contain_text(labels["medium."+key])
                buttons.locator('button[value="game"]').press("Enter")
                pw.expect(page.locator(".game-quick")).to_contain_text(labels["medium.sync"])
                buttons.locator('button[value="film"]').click()
                pw.expect(page.locator(".video-quick")).to_contain_text(labels["medium.videoDub"])
                buttons.locator('button[value="book"]').click()
                pw.expect(page.locator('input[accept*=".saidbook"]').first).to_be_attached()
        finally:
            browser.close()
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("failure,expected",[
    ("vulkan_unavailable",["vulkan","vulkan","cpu","cpu"]),
    ("model_not_ready",["vulkan","vulkan"]),
    (None,["vulkan","vulkan","vulkan"]),
])
def test_auto_backend_after_native_preview(tmp_path,monkeypatch,failure,expected):
    from said.native import runtime
    server = SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    calls = []
    def native(setup,text,*,backend,**kwargs):
        calls.append(backend)
        if failure and len(calls)>1 and backend=="vulkan":
            raise RuntimeError(failure)
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,backend=backend,
                    engine='drama3',variant='test',model_sha256='0'*64,frame_budget=22)
    monkeypatch.setattr(runtime,"render_selected",native)
    monkeypatch.setattr(quick,"recognize_recording",lambda d,a,l: "Hallo")
    assert quick.render_preview(server,server.model_setup,"Hallo","vulkan")[1]==200
    assert server.last_speech_backend=="vulkan"
    job=quick.action(server,dict(action="create",count=2,backend="auto",locale="de"))
    key=job["id"]
    for i in range(2):
        quick.action(server,dict(action="add",id=key,revision=i,path=f"{i}.wav",audio=clip()))
    opened=quick.action(server,dict(action="open",id=key))
    assert (opened["backend"],opened["locale"])==("auto","de")
    for i in range(2):
        job=quick.action(server,dict(action="process",id=key,index=i,revision=i+2,backend="auto",locale="de"))
        assert job["backend"]=="auto"
        if failure=="model_not_ready":
            assert job["rows"][i]["issue"]==failure
            break
        assert job["rows"][i]["take"]
        assert job["rows"][i]["backend"]==expected[-1]
        assert bool(job["rows"][i].get("cpu_fallback"))==(failure=="vulkan_unavailable" and i==0)
    assert calls==expected


def test_dialogue_sheet_stale_rollback_and_voice_links(tmp_path):
    import csv
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=4)["id"]
    for i,name in enumerate(["=Actor/a.wav","Scene/a.wav","Sub/b.wav","c.wav"]):
        doc=call("add",id=key,revision=i,path=name,audio=clip())
    for i,row in enumerate(doc["rows"]):
        row.update(source='=Hello, "friend"',target="'Hallo",take=True,
                   take_file=f"Output/1/{row['path']}",take_hash=str(i)*64,voice=0 if i<2 else i)
    folder=tmp_path/"QuickAudio"/key
    quick.write_receipt(folder/"project.json",doc)
    args=dict(id=key,revision=4)
    sheet=call("script_sheet",**args)["sheet"]
    table=list(csv.reader(io.StringIO(sheet),delimiter="\t"))
    assert table[1][:3]==["'=Actor/a.wav", chr(39)+'=Hello, "friend"', "''Hallo"]
    assert call("preview_script",sheet=sheet,**args)["edited"]==0
    table[1][1]="Hello friend"
    table[3][2]="Guten Morgen"
    stream=io.StringIO(newline="")
    csv.writer(stream,delimiter="\t").writerows([table[0],table[3],table[1]])
    edit=stream.getvalue()
    for broken in (edit+edit.splitlines()[1], edit+"unknown.wav\tHello\tHallo\tfoo",
                   edit.replace("Guten Morgen","[bad]"),edit.replace("Guten Morgen",""),
                   edit.replace("v1-","invalid-"),edit.replace("Hello friend","bad\nline")):
        with pytest.raises(ValueError):
            call("preview_script",sheet=broken,**args)
    result=call("preview_script",sheet=edit,**args)
    assert result["edited"]==2 and result["renders"]==3
    assert result["paths"]==["=Actor/a.wav","Scene/a.wav","Sub/b.wav"]
    with pytest.raises(ValueError,match="stale"):
        call("apply_script",sheet=edit.replace("Guten Morgen","Andere"),token=result["token"],**args)
    assert call("open",id=key)==doc
    updated=call("apply_script",sheet=edit,token=result["token"],**args)
    assert updated["revision"]==5
    rows=updated["rows"]
    assert rows[0]["source"]=="Hello friend" and rows[1]["issue"]=="voice_pending"
    assert rows[2]["target"]=="Guten Morgen" and rows[3]==doc["rows"][3]
    assert all(not row["take"] and row["previous_file"]==doc["rows"][i]["take_file"]
               for i,row in enumerate(rows[:3]))
    with pytest.raises(ValueError,match="stale"):
        call("preview_script",id=key,revision=5,sheet=sheet)


def test_dialogue_sheet_existing_template_cannot_overwrite(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=1)["id"]
    call("add",id=key,revision=0,path="A/a.wav",audio=clip())
    sheet="Datei\tOriginal\tZiel\nA/a.wav\tHello\tHallo"
    preview=call("preview_script",id=key,revision=1,sheet=sheet)
    updated=call("apply_script",id=key,revision=1,sheet=sheet,token=preview["token"])
    assert updated["rows"][0]["target"]=="Hallo" and not updated["rows"][0]["take"]
    with pytest.raises(ValueError,match="stale"):
        call("preview_script",id=key,revision=2,sheet=sheet+"!")


def test_language_holds_respect_corrections_and_reject_stale_preview():
    rows=[dict(detected_language="de",source_locale="fr"),
          dict(detected_language="fr",source_locale="de"),
          dict(source_locale="de"),dict(source_locale="auto",detected_language="de"),{}]
    for selection in (None,[1,4],[False,4],[0,0]):
        with pytest.raises(ValueError,match="invalid_selection"):
            quick.set_language_holds(rows,"de",2,selection=selection)
        assert not any(row.get("held") for row in rows)
    quick.set_language_holds(rows,"de",2,selection=[0,4])
    assert [i for i,row in enumerate(rows) if row.get("held")]==[0,4]
    quick.set_language_holds(rows,"",2)
    quick.set_language_holds(rows,"de",1,keep_unknown=True,selection=[0])
    assert [i for i,row in enumerate(rows) if row.get("held")]==[0]
    assert rows[0]["detected_language"]=="de" and rows[1]["detected_language"]=="fr"


def test_language_holds_are_atomic_and_only_apply_to_pending_lines(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=5)["id"]
    for i in range(5):
        doc=call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    path=tmp_path/"QuickAudio"/key/"project.json"
    rows=doc["rows"]
    rows[0].update(held=True)
    rows[1].update(issue="no_activity")
    rows[2].update(detected_language="fr",source="Bonjour")
    rows[3].update(detected_language="de",source="Hallo",voice=2)
    rows[4].update(take=True,detected_language="fr",source="Salut")
    quick.write_receipt(path,doc)
    fields=dict(id=key,revision=5,language="de",count=2)
    with pytest.raises(ValueError,match="voice_in_use"):
        call("language_holds",**fields)
    assert call("open",id=key)==doc
    rows[3].pop("voice")
    quick.write_receipt(path,doc)
    for invalid in (dict(language="zz"),dict(revision=4),dict(count=3),dict(count=True)):
        with pytest.raises(ValueError):
            call("language_holds",**(fields|invalid))
    assert call("open",id=key)==doc
    for changes in (dict(keep_unknown=1),dict(keep_unknown=True),
                    dict(keep_unknown=True,language="zz"),dict(keep_unknown=True,count=1,revision=4)):
        with pytest.raises(ValueError):
            call("language_holds",**(fields|changes))
        assert call("open",id=key)==doc
    chosen=call("language_holds",**fields)
    assert [r.get("held_for_language") for r in chosen["rows"]]==[None,"de","de",None,None]
    processed=[]
    def record(server,folder,doc,index,data):
        processed.append(index)
        doc["rows"][index]["issue"]="model_not_ready"
    monkeypatch.setattr(quick,"process",record)
    call("run_batch",id=key,revision=6)
    server.quick_batch.worker.join(10)
    assert processed==[3] and server.quick_batch.snapshot()["state"]=="paused"
    call("set_hold",id=key,index=2,held=False,revision=7)
    with pytest.raises(ValueError):
        call("language_holds",id=key,language="",count=2,revision=8)
    restored=call("language_holds",id=key,language="",count=1,revision=8)
    assert restored["rows"][:3]==rows[:3] and restored["rows"][4]==rows[4]


def test_skip_decision_is_reversible_and_cannot_break_voice_links(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    def call(op,**kw):
        return quick.action(server,dict(action=op,**kw))
    key=call("create",count=3,folder_roles=True)["id"]
    for i in range(3):
        call("add",id=key,revision=i,path=f"Guard/{i}.wav",audio=clip())
    doc=call("open",id=key)
    doc["rows"][0].update(source="Hello",take=True,take_file="Output/1/Guard/0.wav",take_hash="1"*64)
    doc["rows"][1].update(source="Wait",issue="no_speech")
    quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",doc)
    def hold(i,rev,held=True):
        return call("set_hold",id=key,revision=rev,index=i,held=held,compact=True)
    with pytest.raises(ValueError,match="invalid_selection"):
        hold(0,3)
    with pytest.raises(ValueError,match="invalid_selection"):
        hold(1,3,1)
    with pytest.raises(ValueError,match="stale"):
        hold(1,2)
    change=hold(1,3)
    assert change["row"]==dict(doc["rows"][1],held=True)
    assert base64.b64decode(call("listen",id=key,revision=4,index=1,kind="source")["audio"])==base64.b64decode(clip())
    for i,voice in ((1,1),(2,1)):
        with pytest.raises(ValueError,match="invalid_selection"):
            call("process",index=i,voice=voice,id=key,revision=4,backend="cpu",locale="auto")
    with pytest.raises(ValueError,match="invalid_selection"):
        call("role_voice",index=1,role="Guard",id=key,revision=4)
    call("role_voice",index=0,role="Guard",id=key,revision=4)
    reopened=call("open",id=key)
    assert reopened["rows"][1]==change["row"] and reopened["rows"][2]["voice"]==0
    assert hold(1,5,False)["row"]==doc["rows"][1]
    call("role_voice",index=1,role="Guard",id=key,revision=6)
    with pytest.raises(ValueError,match="invalid_selection"):
        hold(1,7)
    assert call("open",id=key)["revision"]==7


def test_single_resume_survives_channel_and_role_labels(tmp_path,monkeypatch):
    pytest.importorskip("numpy")
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    key=quick.action(server,dict(action="create",count=2))["id"]
    def call(op,revision,**fields):
        return quick.action(server,dict(action=op,id=key,revision=revision,**fields))
    for i in range(2):
        call("add",i,path=f"Guard_{i}.wav",audio=base64.b64encode(band_clip(450,3100)).decode())
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(error="model_not_ready"),409))
    paused=call("process",2,index=0,source="Hello",target="Hallo",locale="en",backend="cpu",single_line=True)
    assert paused["resume_line"]==0
    row=paused["rows"][0]
    with pytest.raises(ValueError,match="stale"):
        call("review_channel",3,index=0,keep_dry=True,source_hash="other")
    reviewed=call("review_channel",3,index=0,keep_dry=True,source_hash=row["source_hash"])
    assert reviewed["resume_line"]==0
    labeled=call("label_roles",4,indices=[0,1],role="Guard")
    assert labeled["resume_line"]==0
    assert labeled["rows"][0]==dict(row,dry_choice=row["source_hash"],role="Guard")
    assert labeled["rows"][1]==dict(paused["rows"][1],role="Guard")


def test_voice_resume_survives_independent_review_and_edits(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object())
    key=quick.action(server,dict(action="create",count=4,folder_roles=True))["id"]
    def call(op,revision,**fields):
        return quick.action(server,dict(action=op,id=key,revision=revision,**fields))
    for i,name in enumerate(("Guard/a.wav","Guard/b.wav","Other/c.wav","Guard/d.wav")):
        doc=call("add",i,path=name,audio=clip())
    for row in doc["rows"]:
        row.update(source="Hello",target="Hallo",language="en")
    quick.queue_voice(doc["rows"][1],0)
    quick.queue_voice(doc["rows"][3],0)
    doc.update(locale="en",backend="cpu",pending_voice_role="Guard")
    quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",doc)
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(error="model_not_ready"),409))
    paused=call("process",4,index=1,locale="en",backend="cpu",voice_scope="role",single_line=True)
    assert paused["resume_line"]==1
    unrelated=paused["rows"][2]
    raw=base64.b64decode(clip())
    import hashlib
    unrelated.update(take=True,take_file="Output/4/Other/c.wav",take_hash=hashlib.sha256(raw).hexdigest(),
                     issue="timing",timing_review=True)
    quick.store(tmp_path/"QuickAudio"/key/unrelated["take_file"],raw)
    quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",paused)
    checked=call("set_review",5,index=2,reviewed=True,take_hash=unrelated["take_hash"],compact=True)
    assert checked["resume_line"]==1 and checked["resume_voices"]=="role"
    def change(revision,index):
        edit=dict(index=index,source="Corrected",target="Hallo",source_locale="batch",
                  direction="auto",effect="none",voice=index,role="Guard" if index==0 else "Other")
        return call("save_edits",revision,locale="en",backend="cpu",edits=[edit])
    independent=change(6,2)
    assert independent["resume_line"]==1 and independent["pending_voice_role"]=="Guard"
    changed=change(7,0)
    assert all(k not in changed for k in ("resume_line","resume_voices","pending_voice_role"))


def test_role_change_is_atomic_and_resumable(tmp_path,monkeypatch):
    from said.native import runtime
    server = SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key = call("create",count=3,folder_roles=True)["id"]
    for i,name in enumerate(("Guard/a.wav","Guard/b.wav","Other/c.wav")):
        raw = base64.b64decode(clip()).replace(b"\x01\x10"*16000,bytes([i+1,16])*16000)
        call("add",id=key,revision=i,path=name,audio=base64.b64encode(raw).decode())
    def native(setup,text,*,backend,reference):
        ref = reference
        assert "effect" not in ref
        if "voice_prompt" in ref:
            assert ref["words"]=="Second" and ref["direction"]=="joy"
            assert ref["pcm"] != ref["voice_prompt"]["pcm"]
            args=runtime.reference_args(ref,tmp_path)
            assert args[-1]==expected_prompt
            with wave.open(args[1],"rb") as stream:
                assert stream.readframes(1)==bytes([1,16])
            assert ref["words"]=="Second"
            with pytest.raises(ValueError,match="invalid_reference"):
                runtime.reference_args(dict(ref,voice_prompt=ref),tmp_path)
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,backend=backend,
                    engine="drama3",variant="test",model_sha256="0"*64,frame_budget=22)
    monkeypatch.setattr(runtime,"render_selected",native)
    monkeypatch.setattr(quick,"recognize_recording",lambda *args:"Hallo")
    expected_prompt="First"
    for i,source in enumerate(("First","Second","Third")):
        job=call("process",index=i,id=key,revision=i+3,locale="en",backend="cpu",
                 source=source,target="Hallo",direction="joy")
    for rev,role in ((5,"Guard"),(6,""),(6,"Other")):
        with pytest.raises(ValueError):
            call("role_voice",id=key,revision=rev,index=0,role=role)
    assert call("open",id=key)==job
    call("role_voice",id=key,revision=6,index=0,role="Guard")
    pending=call("open",id=key)["rows"]
    assert pending[0]==job["rows"][0] and pending[2]==job["rows"][2]
    assert pending[1]["issue"]=="voice_pending" and not pending[1]["take"]
    assert pending[1]["previous_file"]==job["rows"][1]["take_file"]
    done=call("process",id=key,revision=7,index=1,locale="auto",backend="cpu")["rows"]
    assert done[1]["take"] and done[1]["voice"]==0 and done[1]["target"]=="Hallo"
    assert done[1]["previous_file"]==pending[1]["previous_file"]
    assert done[0]==pending[0] and done[2]==pending[2]
    # The reference uses the original words, not the German line or its direction.
    same=call("process",id=key,revision=8,index=0,locale="en",backend="cpu",
              source="  First  ",target="Hallo!",direction="fear",compact=True)
    assert not same.get("linked")
    assert call("open",id=key)["rows"][1:]==done[1:]
    expected_prompt="First corrected"
    delta=call("process",id=key,revision=9,index=0,locale="en",backend="cpu",
               source=expected_prompt,compact=True,render_request="a"*32)
    recover=dict(id=key,index=0,revision=10,render_request="a"*32)
    assert call("recover_render",**recover)==delta
    for wrong in (dict(index=1),dict(revision=9),dict(render_request="b"*32),dict(render_request=None)):
        with pytest.raises(ValueError,match="stale"):
            call("recover_render",**(recover|wrong))
    saved=call("open",id=key)
    linked=saved["rows"][1]
    assert not linked["take"] and linked["issue"]=="voice_pending"
    assert linked["previous_file"]==done[1]["take_file"] and linked["target"]=="Hallo"
    assert delta["linked"]==[dict(index=1,row=linked)] and saved["rows"][2]==done[2]
    with pytest.raises(ValueError,match="incomplete"):
        call("export",id=key,revision=10)
    final=call("process",id=key,revision=10,index=1,locale="en",backend="cpu")
    assert final["rows"][1]["take"] and final["rows"][2]==done[2]
    with pytest.raises(ValueError,match="stale"):
        call("recover_render",**(recover|dict(revision=11)))


@pytest.mark.parametrize("language,source,target,heard,checks",[
    ("en","Don’t go!","Geh!","Geh!",["translation"]),
    ("en","Go!","Geh nicht!","Geh!",["translation","recording"]),
    ("en","Don't go!","Geh nicht!","Geh!",["recording"]),
    ("en","Never.","Niemals.","Nie.",[]),
    ("en","No. 5","Nr. 5","Nummer fünf",[]),
    ("en","Dr. No","Doktor No","Doktor No",[]),
    ("de","Keiner kommt.","Alle kommen.","",["translation"]),
    ("fr","Personne.","Niemand.","Jemand.",["recording"]),
    ("auto","No!","Ja!","Ja!",[]),
    ("en","","Nein.","",[]),
])
def test_negation_checks(language,source,target,heard,checks):
    row=dict(language=language,source=source,target=target,heard=heard,take=True)
    assert quick.negation_checks(row)==checks
    assert quick.negation_checks(row|dict(held=True))==[]
    assert quick.negation_checks(row|dict(source_error=True))==[]
    assert "recording" not in quick.negation_checks(row|dict(check_pending=True))
    compact=dict(index=0,row=row,linked=[dict(index=1,row=dict(row))])
    quick.review_wording(compact)
    assert row.get("negation_checks",[])==compact["linked"][0]["row"].get("negation_checks",[])==checks
    row.update(language="en",source="Go",target="Geh",heard="Geh")
    quick.review_wording(dict(revision=1,count=1,rows=[row]))
    assert "negation_checks" not in row


def test_project_terms_are_revisioned_without_replacing_audio(tmp_path,monkeypatch):
    disc=DiscSession(None,tmp_path)
    server=SimpleNamespace(disc=disc,model_setup=object(),retiring=threading.Event())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=1)["id"]
    call("add",id=key,revision=0,path="one.wav",audio=clip())
    monkeypatch.setattr(quick,"render_preview",lambda *a:(
        dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
    monkeypatch.setattr(quick,"recognize_recording",lambda *args:"Wo ist Sam?")
    saved=call("process",index=0,id=key,revision=1,locale="en",backend="cpu",
               source="Where is Sam?",target="Wo ist Sam?")
    export=call("export",id=key,revision=2)
    entry=dict(language="en",source="Sam",target="Samuel")
    params=dict(id=key,revision=2,terms_revision=0,term=entry)
    added=call("add_term",**params)
    assert added["terms_revision"]==1 and added["revision"]==2
    assert added["rows"]==saved["rows"]
    assert call("verify_export",id=key,revision=2,count=1)==export
    assert call("create",count=1).get("terms") is None
    with pytest.raises(ValueError,match="stale"):
        call("remove_term",**params)
    with pytest.raises(ValueError,match="stale"):
        call("set_hold",id=key,revision=2,compact=True,terms_revision=0,index=0,held=True)
    params["terms_revision"]=1
    for changes in (dict(source="sam"),dict(source="X"*81),dict(source=" "),dict(source="a\nb"),
                    dict(language="auto"),dict(target=1),dict(other=1)):
        with pytest.raises(ValueError,match="invalid_selection"):
            call("add_term",**(params|dict(term=entry|changes)))
    other=entry|dict(source="Other")
    with pytest.raises(ValueError,match="invalid_selection"):
        call("import_terms",id=key,revision=2,terms_revision=1,terms=[other,entry])
    assert call("read_terms",id=key)==dict(id=key,terms=[entry])
    assert call("open",id=key)==added
    row=added["rows"][0]
    for changes in (dict(language="fr"),dict(held=True),dict(source="Same"),dict(target="SAMUEL!")):
        assert not quick.term_hints([entry],row|changes)
    monkeypatch.setattr(disc,"_prepare_line",lambda *a,**kw:("Sam","Samm"))
    preview=call("preview_translation",id=key,revision=2,index=0,locale="en",source="Sam",noncommercial=True)
    assert preview["term_hints"]=={"target":[0]}
    quick.review_wording(added)
    assert row["term_hints"]==[0]
    assert "term_hints" not in call("open",id=key)["rows"][0]
    removed=call("remove_term",**params)
    assert removed["terms"]==[] and removed["rows"]==saved["rows"] and removed["terms_revision"]==2


def test_quick_audio_catalogs():
    import json
    import re
    from said.ui.locales import interface_locales
    ui = Path(quick.__file__).parent
    source = (ui/"static/quick-audio.js").read_text(encoding="utf8")
    keys = {"quick."+k for k in re.findall(r'\b(?:q|label)\("([A-Za-z]+)"',source)}
    assert "quick.title" in keys and "quick.applyRole" in keys
    for tag in interface_locales():
        labels = json.loads((ui/"i18n"/tag/"strings.json").read_bytes())
        assert {k for k in labels if k.startswith("quick.")} == keys, tag
        for key in keys:
            assert labels[key].strip() and "\ufffd" not in labels[key], (tag,key)
            expected = {"quick.retryCount":["count","total"],"quick.selectionCount":["count","total"],"quick.exportPartial":["count","total"],"quick.maxClips":["count"],"quick.applyRole":["count","role"],
                        "quick.savedDirection":["role"],"quick.repeatTranslation":["count","role"],"quick.takes":["count"],"quick.renderVoices":["count"],"quick.resumeVoices":["count"],
                        "quick.linked":["count"],"quick.acceptValid":["count"],"quick.saved":["count"]}.get(key,[])
            assert sorted(re.findall(r"\{([^{}]*)\}",labels[key])) == expected, (tag,key)
        assert "CC BY-NC 4.0" in labels["quick.terms"]
        assert "CC BY-NC 4.0" in labels["quick.confirmTranslation"]


def test_large_batch_export(tmp_path):
    import hashlib
    import tempfile
    with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
        root = Path(folder)
        rows = []
        expected = {}
        for i in range(1548):
            name = f"scene-{i//100}/{i%100}.wav"
            raw = str(i).encode()
            relative = f"Output/1/{name}"
            quick.store(root/relative,raw)
            expected[name] = raw
            rows.append(dict(path=name,take=True,take_file=relative,
                             take_hash=hashlib.sha256(raw).hexdigest()))
        result = quick.export_batch(root,dict(revision=2,count=len(rows),rows=rows))
        output = Path(result["folder"])
        assert result["count"] == len(rows)
        assert {p.relative_to(output).as_posix():p.read_bytes()
                for p in output.rglob("*.wav")} == expected


def test_partial_export_is_explicit_and_verified(tmp_path):
    import hashlib
    server = SimpleNamespace(disc=DiscSession(None,tmp_path))
    key = quick.action(server,dict(action="create",count=3))["id"]
    root = tmp_path/"QuickAudio"/key
    def export(action="export_partial",**kwargs):
        return quick.action(server,dict(action=action,id=key,revision=3,**kwargs))
    for i,name in enumerate(("A/a.wav","B/a.mp3","broken.wav")):
        quick.action(server,dict(action="add",id=key,revision=i,path=name,audio=clip()))
    doc = quick.action(server,dict(action="open",id=key))
    for i,row in enumerate(doc["rows"][:2]):
        raw = bytes([i])
        relative = f"Output/{i}/{quick.wav_path(row['path'])}"
        quick.store(root/relative,raw)
        row.update(take=True,take_file=relative,take_hash=hashlib.sha256(raw).hexdigest())
    quick.write_receipt(root/"project.json",doc)
    assert export("revision")=={"id":key,"revision":3}
    for params in ({},{"count":None},{"count":True},{"count":0},{"count":3},{"count":4}):
        with pytest.raises(ValueError,match="incomplete"):
            export(**params)
    with pytest.raises(ValueError,match="stale"):
        export(count=1)
    with pytest.raises(ValueError,match="incomplete"):
        export("export",count=2)
    assert not (root/"Exports").exists()
    with pytest.raises(ValueError,match="export_changed"):
        export("verify_export",count=2)
    assert not (root/"Exports").exists()
    result = export(count=2)
    assert result==export(count=2)==export("verify_export",count=2)
    wav=Path(result["folder"])/"A/a.wav"
    original=wav.read_bytes()
    wav.write_bytes(b"changed")
    with pytest.raises(ValueError,match="export_changed"):
        export("verify_export",count=2)
    assert wav.read_bytes()==b"changed"
    wav.write_bytes(original)
    assert result["paths"]==["A/a.wav","B/a.mp3.wav"]
    folder=Path(result["folder"])
    assert folder==root/"Exports"/"DE-partial-3"
    assert (folder/"A/a.wav").read_bytes()==bytes([0])
    edited = folder/"B/a.mp3.wav"
    assert edited.read_bytes()==bytes([1])
    edited.write_bytes(b"edited")
    with pytest.raises(ValueError,match="export_changed"):
        export(count=2)
    assert edited.read_bytes()==b"edited"
    assert quick.action(server,dict(action="open",id=key))==doc


def test_complete_export(tmp_path,monkeypatch):
    from hashlib import sha256
    root = tmp_path/"project"
    def take(name,index,raw):
        relative=f"Output/{index}/{quick.wav_path(name)}"
        quick.store(root/relative,raw)
        return dict(path=name,take=True,take_file=relative,take_hash=sha256(raw).hexdigest())
    first=take("A/line.wav",1,b"first")
    other=take("B/line.mp3",2,b"second")
    doc=dict(revision=3,count=2,rows=[first,other])
    result=quick.export_batch(root,doc)
    assert quick.export_batch(root,doc)==result
    initial=Path(result["folder"])
    assert (initial/"A/line.wav").read_bytes()==b"first"
    path=initial/"B/line.mp3.wav"
    assert path.read_bytes()==b"second"
    path.write_bytes(b"edited")
    with pytest.raises(ValueError,match="export_changed"):
        quick.export_batch(root,doc)
    assert path.read_bytes()==b"edited"
    doc.update(revision=4,rows=[take("A/line.wav",3,b"new"),other])
    revised=Path(quick.export_batch(root,doc)["folder"])
    assert (revised/"A/line.wav").read_bytes()==b"new"
    assert (revised/"B/line.mp3.wav").read_bytes()==b"second"
    assert (initial/"A/line.wav").read_bytes()==b"first"
    doc.update(revision=5)
    for conflict in ("b/LINE.mp3.wav","B/line.mp3.wav/sub.wav"):
        with pytest.raises(ValueError,match="export_collision"):
            quick.export_batch(root,dict(doc,rows=[dict(first,path=conflict),other]))
    with pytest.raises(ValueError,match="incomplete"):
        quick.export_batch(root,dict(doc,rows=[first,dict(other,take=False)]))
    for relative in ("Input/original","Output/5/A/line.wav","Output/1/B/line.mp3.wav"):
        with pytest.raises(ValueError,match="stale"):
            quick.export_batch(root,dict(doc,rows=[dict(first,take_file=relative),other]))
    with monkeypatch.context() as patch:
        patch.setattr(quick.shutil,"disk_usage",lambda _:SimpleNamespace(free=0))
        with pytest.raises(ValueError,match="export_space"):
            quick.export_batch(root,doc)
    (root/other["take_file"]).write_bytes(b"changed")
    with pytest.raises(ValueError,match="stale"):
        quick.export_batch(root,doc)
    assert set((root/"Exports").iterdir())=={initial,revised}


def test_compact_updates_match_reopened_project(tmp_path,monkeypatch):
    import json
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    job=quick.action(server,dict(action="create",count=12,folder_roles=True,locale="auto",backend="auto"))
    def apply(op,index,**fields):
        if op=="process":
            fields["index"]=index
        delta=quick.action(server,dict(action=op,id=job["id"],revision=job["revision"],compact=True,**fields))
        assert delta["index"]==index and "rows" not in delta and delta["revision"]==job["revision"]+1
        assert delta["id"]==job["id"]
        job["rows"][index:index+1]=[delta["row"]]
        job.update({k:delta[k] for k in ("revision","locale","backend")})
        assert job==quick.action(server,dict(action="open",id=job["id"]))
        return len(json.dumps(delta))
    for pos in range(job["count"]):
        size=apply("add",pos,path=f"Guard/{pos}.wav",audio=clip())
    assert size*5<len(json.dumps(job))
    monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(error="model_not_ready"),409))
    apply("process",4,locale="de",backend="cpu",source="Hallo",target="Hallo")
    assert job["rows"][4]["issue"]=="model_not_ready"


def test_quick_hardware_thresholds():
    from said.core import model_setup
    def variant(ram,gpu=None):
        hw=SimpleNamespace(gpu_mib=gpu,gpu_name=None,system="test",physical_cores=2,ram_mib=ram)
        return model_setup.hardware_advice(hw)["drama_variant"]
    assert variant(None) is None
    assert variant(16*1024,24*1024) is None
    assert variant(24*1024)=="q2"
    assert variant(28*1024)=="q3"
    assert variant(32*1024)=="q4"
    sizes={pin["id"]:pin["size"] for pin in model_setup.drama_presets()}
    for key in ("q4","q3","q2"):
        minimum=(sizes[key]*4+3*1024**2-1)//(3*1024**2)
        assert variant(minimum)==key and variant(minimum-1)!=key


def test_filename_roles_browser(tmp_path,monkeypatch):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def call(op,**data):
            return quick.action(server,dict(action=op,**data))
        paths=["one/Guard_001.wav","one/Guard_002.wav","one/Guard_003.wav","two/Guard_004.wav",
               "one/守衛_1.wav","one/守衛_2.wav","one/001.wav","one/002.wav","one/Guard_005.wav"]
        import importlib.util
        spectrum=importlib.util.find_spec("numpy") is not None
        key=call("create",count=len(paths),locale="de")["id"]
        for i,path in enumerate(paths):
            audio=clip()
            if spectrum and i<3:
                audio=base64.b64encode(band_clip(450,3100) if i==1 else band_clip(0,7600)).decode()
            doc=call("add",id=key,revision=i,path=path,audio=audio)
        monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
        call("transcribe_batch",id=key,revision=doc["revision"],locale="de",backend="cpu")
        server.quick_batch.worker.join(10)
        assert server.quick_batch.snapshot()["state"]=="transcribed"
        doc=call("open",id=key)
        monkeypatch.setattr(quick,"render_preview",lambda *a:(
            dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
        doc=call("process",index=0,id=key,revision=doc["revision"],locale="de",backend="cpu",
                 source="Hallo",target="Hallo",direction="whisper")
        doc=call("set_hold",index=8,id=key,revision=doc["revision"],held=True)
        for indices in ([0,8],[0,True],[0,0],[1,99],[]):
            with pytest.raises(ValueError,match="invalid_selection"):
                call("label_roles",id=key,revision=doc["revision"],indices=indices,role="Guard")
        assert call("open",id=key)==doc
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":700})
            page.set_default_timeout(12000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            panel.get_by_text("Open unfinished batch",exact=True).click()
            groups=panel.locator(".role-suggestions")
            groups.locator("summary").press("Enter")
            pw.expect(groups.locator("option")).to_have_count(2)
            assert groups.locator("option").all_text_contents()==["one/Guard · 3","one/守衛 · 2"]
            if spectrum:
                contrast=groups.locator(".role-contrast")
                assert contrast.locator("button").all_text_contents()==paths[:2]
                pw.expect(groups).to_contain_text("Check radio or phone sound")
                contrast.locator("button").last.press("Enter")
            else:
                groups.get_by_role("button",name="Original",exact=True).nth(1).press("Enter")
            pw.expect(groups.locator(".listening-path")).to_contain_text(paths[1])
            groups.get_by_role("checkbox").nth(1).uncheck()
            groups.get_by_role("textbox",name="Role",exact=True).fill("Wache")
            groups.get_by_role("button",name="Assign role (2)").press("Enter")
            pw.expect(groups.locator("option")).to_have_count(1)
            pw.expect(groups.locator(".role-contrast")).to_be_hidden()
            saved=call("open",id=key)
            for i,row in enumerate(doc["rows"]):
                assert saved["rows"][i]==(dict(row,role="Wache") if i in (0,2) else row)
            with pytest.raises(ValueError,match="invalid_selection"):
                call("label_roles",id=key,revision=saved["revision"],indices=[1,2],role="Other")
            assert call("open",id=key)==saved
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


def test_role_pilot_browser(tmp_path,monkeypatch):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def call(op,**data):
            return quick.action(server,dict(action=op,**data))
        key=call("create",count=6)["id"]
        edits=[]
        texts=["Hallo","Ja","Guten Tag","Bitte warten","Bleiben Sie bitte hier","Nein"]
        for i,text in enumerate(texts):
            call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
            edits.append(dict(index=i,source=text,target=text,role="Guard" if i else "Guide",
                         voice=i,direction="whisper" if i==3 else "auto",effect="none",source_locale="de"))
        saved=call("save_edits",id=key,revision=6,locale="de",backend="cpu",edits=edits)
        calls=[]
        def render(*args):
            calls.append(args[2])
            return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,
                        window_ms=850 if args[2]==texts[3] else 1000,
                        **(dict(tempo=1.08,attempts=2) if args[2]==texts[1] else {})),200
        monkeypatch.setattr(quick,"render_preview",render)
        monkeypatch.setattr(quick,"recognize_recording",lambda *a:calls[-1])
        for indices in ([],[0,1],[1,1],[True],[1,2,3,4],[6]):
            with pytest.raises(ValueError,match="invalid_selection"):
                call("pilot_batch",id=key,revision=7,indices=indices)
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":700})
            page.set_default_timeout(12000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            panel.get_by_text("Open unfinished batch",exact=True).click()
            pilot=panel.locator(".role-pilot")
            pilot.locator("summary").press("Enter")
            pilot.locator("select").select_option("Guard")
            assert pilot.locator("li").all_text_contents()==["1.wav","3.wav","4.wav"]
            pilot.get_by_role("button",name="Render selected samples").click()
            results=panel.locator(".pilot-results")
            pw.expect(results.locator("button")).to_have_count(3,timeout=15000)
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).click()
            pw.expect(results.locator("button")).to_have_count(3)
            assert results.locator("button").all_text_contents()==["1.wav","3.wav","4.wav"]
            pw.expect(results).to_contain_text("Speech window 850 ms · DE 1000 ms (+150 ms)")
            pw.expect(results).to_contain_text("Takes considered 2")
            pw.expect(results).to_contain_text("Speed increase +8%")
            pw.expect(results.get_by_text("Speed increase",exact=False)).to_have_count(1)
            results.get_by_text("3.wav",exact=True).press("Enter")
            pw.expect(panel.locator("summary:focus")).to_contain_text("3.wav")
            assert calls==[texts[i] for i in [1,3,4]]
            line=panel.locator("details").filter(has=page.locator(":scope > summary").filter(has_text="1.wav ·"))
            if not line.evaluate("node=>node.open"):
                line.locator(":scope > summary").press("Enter")
            menu=line.locator(".saved-direction")
            pw.expect(menu.locator("summary")).to_have_text("Saved direction for Guard in this folder")
            role=line.get_by_label("Role",exact=True)
            role.fill("Guide")
            pw.expect(menu).to_be_hidden()
            role.fill("Guard")
            menu.locator("summary").press("Enter")
            pw.expect(menu).to_contain_text("3.wav")
            menu.get_by_role("button",name="Whisper · B · DE").press("Enter")
            pw.expect(line.locator(".listening-path")).to_contain_text("3.wav")
            menu.get_by_role("button",name="Use as draft · Whisper").press("Enter")
            direction=line.get_by_role("combobox",name="Direction",exact=True)
            pw.expect(direction).to_have_value("whisper")
            pw.expect(menu).to_be_hidden()
            assert call("open",id=key)["rows"][1]["direction"]=="auto"
            line.get_by_role("button",name="Discard changes to this line").press("Enter")
            pw.expect(direction).to_have_value("auto")
            assert calls==[texts[i] for i in [1,3,4]]
            doc=call("open",id=key)
            assert all(doc["rows"][i]==saved["rows"][i] for i in [0,2,5])
            assert "export" not in server.quick_batch.snapshot()
            assert [i for i,row in enumerate(doc["rows"]) if row.get("take")]==[1,3,4]
            with monkeypatch.context() as missing:
                missing.setattr(quick,"render_preview",lambda *a:({"error":"model_not_ready"},409))
                call("pilot_batch",id=key,revision=doc["revision"],indices=[2,5],locale="de")
                server.quick_batch.worker.join(10)
                paused=call("open",id=key)
                assert server.quick_batch.snapshot()["state"]=="paused"
                assert paused["resume_line"]==2 and paused["rows"][5]==saved["rows"][5]
                assert paused["last_pilot"]==[2,5]
                page.reload()
                panel.get_by_text("Open unfinished batch",exact=True).click()
                pw.expect(results).to_contain_text("Set up Drama 3")
                assert results.locator("button").all_text_contents()==["2.wav","5.wav"]
            call("run_batch",id=key,revision=paused["revision"],locale="de")
            server.quick_batch.worker.join(10)
            assert server.quick_batch.snapshot()["state"]=="finished"
            assert calls==[texts[i] for i in [1,3,4,0,2,5]]
            # Use decoded source lengths from the normal transcription pass.
            key=call("create",count=7,locale="de")["id"]
            for i in range(7):
                call("add",id=key,revision=i,path=f"gate/{i}.wav",audio=clip())
            call("transcribe_batch",id=key,revision=7,locale="de",backend="cpu")
            server.quick_batch.worker.join(10)
            saved=call("open",id=key)
            assert all(r["source_ms"]==1000 for r in saved["rows"])
            long="Der Eingang bleibt bis zum nächsten Morgen geschlossen."
            lines=["Komm zurück","Bleib stehen",long,long,long,long,long+" 12"]
            edits=[dict(index=i,source=r["source"],target=lines[i],role="Guard" if i!=3 else "Guide",
                        voice=0 if i!=4 else i,direction="whisper" if i==5 else "auto",
                        effect="none",source_locale="de") for i,r in enumerate(saved["rows"])]
            saved=call("save_edits",id=key,revision=saved["revision"],locale="de",backend="cpu",edits=edits)
            from said.core.wav_mark import mark_wav
            buf=io.BytesIO()
            with wave.open(buf,"wb") as stream:
                stream.setparams((1,2,44100,0,"NONE","NONE"))
                stream.writeframes((b"\x00\x10"*21+b"\x00\xf0"*21)*1050)
            sample=mark_wav(buf.getvalue(),dict(workflow="take"))
            def measured(*args):
                calls.append(args[2])
                if args[2]!=lines[1] or args[-1]["source_locale"]!="en":
                    return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000,attempts=1),200
                return dict(audio=base64.b64encode(sample).decode(),reached_limit=False,
                            samples=44100,rate=44100,attempts=1),200
            monkeypatch.setattr(quick,"render_preview",measured)
            call("pilot_batch",id=key,revision=saved["revision"],indices=[0,1],locale="de",backend="cpu")
            server.quick_batch.worker.join(10)
            assert server.quick_batch.snapshot()["state"]=="sampled"
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).click()
            report=panel.locator(".batch-report")
            pw.expect(report).to_contain_text("1 · Possibly too long based on role samples")
            if not report.evaluate("e=>e.open"):
                report.locator("summary").first.click()
            report.get_by_role("button",name="gate/2.wav",exact=True).click()
            pw.expect(panel.locator("summary:focus")).to_contain_text("gate/2.wav")

            # No manual voice edits. The renderer picks the first self-voiced
            # sample in this exact folder, even with matching role names elsewhere.
            key=call("create",count=4,locale="en",folder_roles=True,folder_voice=True)["id"]
            names=["A/Guard/1.wav","A/Guard/2.wav","A/Guard/3.wav","B/Guard/4.wav"]
            import importlib.util
            spectrum=importlib.util.find_spec("numpy") is not None
            for i,name in enumerate(names):
                audio=base64.b64encode(band_clip(450,3100)).decode() if i==1 and spectrum else clip()
                call("add",id=key,revision=i,path=name,audio=audio)
            script=iter(lines[:4])
            monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Ready" if a[-1]=="en" else calls[-1])
            monkeypatch.setattr(server.disc,"_prepare_line",lambda audio,source,target,locale,previous:(source,next(script)))
            call("translate_batch",id=key,revision=4,locale="en",backend="cpu",noncommercial=True)
            server.quick_batch.worker.join(10)
            saved=call("open",id=key)
            assert all("voice" not in r and r.get("target") for r in saved["rows"])
            call("pilot_batch",id=key,revision=saved["revision"],indices=[0,1],locale="en",backend="cpu")
            server.quick_batch.worker.join(10)
            assert server.quick_batch.snapshot()["state"]=="sampled"
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).first.click()
            pw.expect(report).to_contain_text("1 · Possibly too long based on role samples")
            if not report.evaluate("e=>e.open"):
                report.locator("summary").first.click()
            report.get_by_role("button",name=names[2],exact=True).click()
            focused=panel.locator("summary:focus")
            pw.expect(focused).to_contain_text(names[2])
            voice=focused.locator("..").locator("select").filter(has=page.locator("option",has_text=names[0]))
            pw.expect(voice).to_have_value("0")
            assert "voice" not in call("open",id=key)["rows"][2]
            assert "null" not in report.inner_text()
            focused.locator("..").locator("textarea").last.fill("Zu.")
            save=panel.get_by_role("button",name="Save edits without rendering")
            save.press("Enter")
            pw.expect(save).to_be_hidden()
            changed=call("open",id=key)["rows"]
            assert changed[2]["target"]=="Zu." and changed[2]["voice"]==0
            assert "voice" not in changed[3] and changed[3]["target"]==long
            pw.expect(report).not_to_contain_text("Possibly too long based on role samples")
            before_calls=list(calls)
            if spectrum:
                pw.expect(report).to_contain_text("1 · Check radio or phone sound")
                report.get_by_role("button",name=names[1],exact=True).press("Enter")
                pw.expect(panel.locator(".channel-hint")).to_contain_text("Limited frequency range")
                panel.get_by_role("button",name="Keep without radio or phone effect").press("Enter")
                pw.expect(report).not_to_contain_text("Check radio or phone sound")
                choice=call("open",id=key)["rows"][1]
                assert choice["dry_choice"]==choice["source_hash"] and choice["take_hash"]==changed[1]["take_hash"]
                page.reload()
                panel.get_by_text("Open unfinished batch",exact=True).first.click()
                results.get_by_text(names[1],exact=True).press("Enter")
                panel.get_by_role("button",name="Show channel hint again").press("Enter")
                pw.expect(report).to_contain_text("1 · Check radio or phone sound")
            else:
                results.get_by_text(names[1],exact=True).press("Enter")
            panel.locator("summary:focus").locator("..").get_by_role("combobox",name="Effect",exact=True).select_option("radio")
            apply=panel.get_by_role("button",name="Apply effect without regenerating speech")
            apply.press("Enter")
            pw.expect(apply).to_have_count(0,timeout=15000)
            row=call("open",id=key)["rows"][1]
            assert row["effect"]=="radio" and row["clean_hash"]==changed[1]["take_hash"]
            pw.expect(report).not_to_contain_text("Check radio or phone sound")
            assert row["take_hash"]!=row["clean_hash"] and calls==before_calls
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).first.click()
            results.get_by_text(names[1],exact=True).press("Enter")
            selector=panel.locator("summary:focus").locator("..").get_by_role("combobox",name="Effect",exact=True)
            pw.expect(selector).to_have_value("radio")
            selector.select_option("none")
            apply.press("Enter")
            pw.expect(apply).to_have_count(0,timeout=15000)
            restored=call("open",id=key)["rows"][1]
            assert restored["take_hash"]==changed[1]["take_hash"] and calls==before_calls
            if spectrum:
                pw.expect(report).to_contain_text("1 · Check radio or phone sound")

            # Start through the UI. Only the third clip has the same preceding cue.
            setup.lock=threading.Lock()
            setup.benchmark_target=lambda:("fixture","b"*64,"q3")
            key=call("create",count=3,locale="de")["id"]
            for i in range(3):
                call("add",id=key,revision=i,path=f"repeat/{i}.wav",audio=clip())
            edits=[dict(index=i,source="Hallo",target="Hallo",role="Guard",voice=i,direction="auto",
                        effect="none",source_locale="batch") for i in range(3)]
            call("save_edits",id=key,revision=3,locale="de",backend="cpu",edits=edits)
            def reusable(*args):
                result,code=measured(*args)
                return dict(result,model_sha256="b"*64),code
            monkeypatch.setattr(quick,"render_preview",reusable)
            fullscreen=threading.Event()
            fullscreen.set()
            monkeypatch.setattr(quick,"fullscreen_active",fullscreen.is_set)
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).first.click()
            reuse=panel.get_by_label("Reuse identical takes with matching context in this batch")
            reuse.locator("xpath=ancestor::details[1]").locator("summary").press("Enter")
            pw.expect(reuse).not_to_be_checked()
            reuse.check()
            pause=panel.get_by_label("Pause between clips during full-screen games or presentations (Windows)")
            pw.expect(pause).not_to_be_checked()
            pause.check()
            panel.get_by_text("Start batch",exact=True).press("Enter")
            try:
                pw.expect(panel).to_contain_text("Full-screen pause",timeout=15000)
                assert calls==before_calls
            finally:
                fullscreen.clear()
            pw.expect(report).to_contain_text("1 · Reused take",timeout=15000)
            assert calls==before_calls+["Hallo","Hallo"]
            assert call("open",id=key)["rows"][2]["reused_from"]==1

            # A presentation can keep Windows busy indefinitely. Recover after a reload.
            fullscreen.set()
            key=call("create",count=1,locale="de")["id"]
            call("add",id=key,revision=0,path="again.wav",audio=clip())
            call("save_edits",id=key,revision=1,locale="de",backend="cpu",edits=edits[:1])
            job=call("run_batch",id=key,revision=2,locale="de",backend="cpu",fullscreen_pause=True,remember_options=True)
            try:
                assert call("open",id=key)["batch_preferences"]=={"fullscreen_pause":True}
                monkeypatch.setattr(quick,"fullscreen_active",lambda:None)
                page.reload()
                resume=page.get_by_role("button",name="Continue this batch without full-screen pauses")
                pw.expect(resume).to_be_visible(timeout=15000)
                assert calls==before_calls+["Hallo","Hallo"]
                resume.click()
                pw.expect(resume).to_be_hidden(timeout=15000)
                server.quick_batch.worker.join(15)
                assert server.quick_batch.snapshot()["state"]=="finished"
                assert calls==before_calls+["Hallo"]*3 and fullscreen.is_set()
                assert "batch_preferences" not in call("open",id=key)
            finally:
                fullscreen.clear()
                call("stop_batch",id=key,run=job["run"])
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


@pytest.mark.parametrize("single",[False,True])
def test_auto_failure_keeps_browser_draft(tmp_path,monkeypatch,single):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def call(op,**data):
            return quick.action(server,dict(action=op,**data))
        key=call("create",count=2)["id"]
        for i in range(2):
            call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
        monkeypatch.setattr(quick,"render_preview",lambda *a:(
            dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
        def recognize(*args):
            if args[-1]=="auto":
                raise ValueError("speech_setup")
            return "Hallo"
        monkeypatch.setattr(quick,"recognize_recording",recognize)
        saved=call("process",index=0,id=key,revision=2,locale="en",backend="cpu",
                   source="Hello 15",target="Hallo 50 nicht")
        if not single:
            saved=call("save_edits",id=key,revision=saved["revision"],locale="en",backend="cpu",
                       edits=[dict(index=1,source="Alpha 1-1",target="Alpha 1",role="",voice=1,
                                   effect="none",direction="auto",source_locale="batch")])
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390 if single else 1280,"height":700})
            page.set_default_timeout(12000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            panel.get_by_text("Open unfinished batch",exact=True).click()
            line=panel.locator("details").filter(has=page.locator("summary").filter(has_text="0.wav"))
            import json
            report=panel.locator(".batch-report")
            report.locator(":scope > summary").press("Enter")
            if single:
                glossary=panel.locator(".project-terms")
                glossary.locator("summary").press("Enter")
                glossary.locator("select").select_option("en")
                glossary.locator("input").first.fill("Hello")
                glossary.locator("input").last.fill("Willkommen")
                glossary.get_by_role("button",name="Add term").click()
                pw.expect(glossary).to_contain_text("Hello → Willkommen")
                page.reload()
                panel.get_by_text("Open unfinished batch",exact=True).click()
                report.locator(":scope > summary").press("Enter")
                pw.expect(report).to_contain_text("1 · Check terminology")
                report.locator("li").filter(has_text="Check terminology").get_by_role("button",name="0.wav").click()
                pw.expect(line.locator(".negation-check")).to_contain_text("Hello → Willkommen")
                with page.expect_download() as downloaded:
                    report.get_by_text("Save report as JSON",exact=True).click()
                payload=downloaded.value.path().read_text(encoding="utf-8")
                assert json.loads(payload)["term_reviews"]==1 and "Willkommen" not in payload
                glossary.locator("summary").press("Enter")
                other=call("create",count=1)["id"]
                call("add",id=other,revision=0,path="earlier.wav",audio=clip())
                terms=[dict(language="en",source=s,target=t) for s,t in
                       [("Hello","Hallo"),("North","Norden"),("South","Süden")]]
                call("import_terms",id=other,revision=1,terms_revision=0,terms=terms)
                glossary.get_by_role("button",name="Copy from another batch").click()
                imports=glossary.locator(".term-import")
                imports.locator("select").select_option(other)
                boxes=imports.get_by_role("checkbox")
                pw.expect(boxes).to_have_count(3)
                pw.expect(boxes.first).to_be_disabled()
                boxes.nth(1).check()
                imports.get_by_role("button",name="Copy selected terms").click()
                pw.expect(glossary).to_contain_text("North → Norden")
                pw.expect(glossary).not_to_contain_text("Süden")
                copied=call("read_terms",id=key)["terms"]
                assert [t["target"] for t in copied]==["Willkommen","Norden"]
                assert call("read_terms",id=other)["terms"]==terms
                glossary.get_by_role("button",name="Remove entry").first.click()
                pw.expect(report).not_to_contain_text("Check terminology")
                saved=call("open",id=key)
                assert saved["terms"]==terms[1:2] and saved["terms_revision"]==3
            digits=report.locator("li").filter(has_text="Check digits")
            count=1 if single else 2
            pw.expect(digits).to_contain_text(f"{count} · Check digits")
            with page.expect_download() as downloaded:
                report.get_by_text("Save report as JSON",exact=True).click()
            data=json.loads(downloaded.value.path().read_bytes())
            assert data["digit_changes"]==count and sum(data["by_status"].values())==2
            assert data["negation_translations"]==data["negation_recordings"]==1
            assert data["clips"][0]["negation_translation"] and data["clips"][0]["negation_recording"]
            assert "nicht" not in json.dumps(data)
            pw.expect(report).to_contain_text("1 · Check negation in original and translation")
            pw.expect(report).to_contain_text("1 · Check negation in script and recognized speech")
            assert [c["digit_change"] for c in data["clips"]]==[True,not single]
            assert "Hello 15" not in json.dumps(data) and "Hallo 50" not in json.dumps(data)
            if single:
                digits.get_by_role("button",name="0.wav").press("Enter")
            else:
                digits.get_by_role("combobox").select_option("0")
            pw.expect(line.locator(":scope > summary")).to_be_focused()
            wording=line.locator(".negation-check")
            pw.expect(wording).to_be_visible()
            language=line.get_by_label("Source language for this line")
            language.select_option("auto")
            pw.expect(wording).to_be_hidden()
            target=line.locator("textarea").last
            source=line.locator("textarea").first
            hint=line.locator(".digit-change")
            source.fill("Alpha 1-1, wait 15 seconds")
            target.fill("Alpha 1-1, warte 50 Sekunden")
            pw.expect(hint).to_contain_text("Check digits · 1 · 1 · 15 → 1 · 1 · 50")
            target.fill("Alpha 1-1, warte １５ Sekunden")
            pw.expect(hint).to_be_hidden()
            source.fill("Alpha 1, wait 15 seconds")
            pw.expect(hint).to_be_visible()
            target.fill("Fünfzehn Sekunden")
            pw.expect(hint).to_contain_text("1 · 15 → ∅")
            source.fill("Hello")
            pw.expect(hint).to_be_hidden()
            target.fill("Guten Tag")
            edited=panel.get_by_role("button",name="Render edited lines",exact=True)
            render=line.get_by_role("button",name="Render this line",exact=True) if single else edited
            render.press("Enter")
            error=line.locator(".render-error")
            pw.expect(error).to_contain_text("Set up transcription")
            heading=line.locator(":scope > summary")
            pw.expect(heading).to_be_focused()
            pw.expect(error).to_be_in_viewport()
            heading.press("Enter")
            pw.expect(target).to_be_hidden()
            heading.press("Enter")
            pw.expect(target).to_have_value("Guten Tag")
            pw.expect(language).to_have_value("auto")
            pw.expect(render).to_be_enabled()
            assert call("open",id=key)==saved
            target.fill("Guten Tag!")
            pw.expect(error).to_have_count(0)
            target.fill("Guten Tag")
            monkeypatch.setattr(quick,"recognize_recording",
                lambda *args:("Hello","en") if args[-1]=="auto" else "Guten Tag")
            with monkeypatch.context() as missing:
                missing.setattr(quick,"render_preview",lambda *a:({"error":"model_not_ready"},409))
                render.click()
                pw.expect(error).to_have_count(1)
                pw.expect(error).to_contain_text("Set up Drama 3")
                pw.expect(heading).to_be_focused()
                pw.expect(render).to_be_enabled()
                pw.expect(target).to_have_value("Guten Tag")
                assert call("open",id=key)==saved
            render.click()
            pw.expect(edited).to_be_hidden()
            pw.expect(error).to_have_count(0)
            if single:
                pw.expect(digits).to_have_count(0)
            else:
                pw.expect(digits).to_contain_text("1 · Check digits")
                pw.expect(digits).to_contain_text("1.wav")
            after=call("open",id=key)
            pw.expect(report).not_to_contain_text("Check negation")
            assert after["rows"][0]["target"]=="Guten Tag"
            assert after["rows"][0]["previous_file"]==saved["rows"][0]["take_file"]
            assert after["rows"][1]==saved["rows"][1]
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


@pytest.mark.parametrize("queued_count,scope",[(1,"queued"),(2,"queued"),(2,"role"),(3,"queued")])
def test_saved_translation_choices(tmp_path,monkeypatch,queued_count,scope):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def call(op,**data):
            return quick.action(server,dict(action=op,**data))
        samples=[("room/a.wav","en","Die Bank."),("room/b.wav","en","Das Ufer."),
                 ("room/c.wav","en","Die Bank."),("room/d.wav","fr","Andere Sprache"),
                 ("outside/e.wav","en","Anderer Ordner"),("room/f.wav","en",""),
                 ("room/g.wav","en","Zurückgestellt"),("room/h.wav","en",""),
                 ("room/i.wav","en",""),("room/j.wav","fr",""),("room/k.wav","en",""),
                 ("outside/l.wav","en",""),("room/m.wav","en","")]
        key=call("create",count=len(samples))["id"]
        edits=[]
        roles=["Teller","Sailor","Guide","Guide","Guide","Sailor","Sailor",
               "Sailor","Sailor","Sailor","Guide","Sailor","Sailor"]
        for i,(path,locale,target) in enumerate(samples):
            call("add",id=key,revision=i,path=path,audio=clip())
            edits.append(dict(index=i,source="Bank." if i!=12 else "Bank!",target=target,source_locale=locale,
                              voice=i,effect="radio" if i==7 else "none",
                              direction={1:"whisper",2:"joy",6:"fear",7:"whisper",11:"fear"}.get(i,"auto"),role=roles[i]))
        doc=call("save_edits",id=key,revision=len(samples),edits=edits,locale="auto",backend="cpu")
        before=call("set_hold",id=key,revision=doc["revision"],index=6,held=True)
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":844})
            page.set_default_timeout(12000)
            requests=[]
            page.on("request",lambda req:requests.append(req.post_data_json["action"])
                    if req.url.endswith("/api/quick-audio") and req.method=="POST" else None)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            panel.get_by_text("Open unfinished batch",exact=True).click()
            group=panel.get_by_label("Pending lines by language including corrections")
            group.select_option("en")
            affected=panel.get_by_label("Review before holding")
            pw.expect(affected.locator("option")).to_have_count(3)
            pw.expect(affected).to_contain_text("room/d.wav")
            pw.expect(affected).to_contain_text("room/j.wav")
            if queued_count==1:
                panel.get_by_role("button",name="Hold selection").press("Enter")
                undo=panel.get_by_role("button",name="Undo language selection")
                pw.expect(undo).to_be_visible()
                held=call("open",id=key)["rows"]
                assert [i for i,r in enumerate(held) if r.get("held")]==[3,6,9]
                import json
                report=panel.locator(".batch-report")
                report.locator(":scope > summary").press("Enter")
                pw.expect(report.locator(".pending-languages")).to_contain_text("English × 10")
                with page.expect_download() as downloaded:
                    report.get_by_text("Save report as JSON",exact=True).click()
                snapshot=json.loads(downloaded.value.path().read_bytes())
                assert snapshot["pending_languages"]=={"en":10}
                assert snapshot["detected_languages"]=={}
                assert [i for i,c in enumerate(snapshot["clips"]) if c["pending_language"] is None]==[3,6,9]
                assert "Bank." not in json.dumps(snapshot)
                report.locator(":scope > summary").press("Enter")
                undo.click()
                pw.expect(group).to_be_visible()
                restored=call("open",id=key)
                assert restored["rows"]==before["rows"]
                before=restored
            else:
                group.select_option("")
            line=panel.locator("details").filter(has=page.locator("summary").filter(has_text="room/f.wav"))
            line.locator(":scope > summary").press("Enter")
            source,target=line.locator("textarea").first,line.locator("textarea").last
            pw.expect(source).to_have_value("Bank.")
            examples=line.locator(".saved-direction")
            examples.locator("summary").press("Enter")
            # Only the nearest whisper. Other roles, folders and held lines are excluded.
            pw.expect(examples.locator("button")).to_have_count(2)
            pw.expect(examples).to_contain_text("room/h.wav")
            target.fill("Das Ufer.")
            examples.locator("summary").press("Enter")
            pw.expect(examples).to_contain_text("room/b.wav")
            pw.expect(examples).not_to_contain_text("room/h.wav")
            target.fill("")
            matches=line.locator(".saved-translations")
            pw.expect(matches.locator("summary")).to_contain_text("Saved translations · 2")
            language=line.get_by_label("Source language for this line")
            preview=line.get_by_role("button",name="Preview translation",exact=True)
            choose=line.get_by_role("button",name="Choose source language",exact=True)
            status=line.locator(".clip-language-status")
            pw.expect(status).to_contain_text("English → German")
            language.select_option("auto")
            pw.expect(status).to_contain_text("Auto")
            pw.expect(status).not_to_contain_text("English")
            pw.expect(matches).to_be_hidden()
            pw.expect(preview).to_be_disabled()
            choose.press("Enter")
            pw.expect(language).to_be_focused()
            language.select_option("fr")
            pw.expect(status).to_contain_text("French → German")
            pw.expect(preview).to_be_enabled()
            pw.expect(choose).to_be_hidden()
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(1)
            pw.expect(matches).to_contain_text("Andere Sprache")
            language.select_option("en")
            pw.expect(matches.locator("summary")).to_contain_text("Saved translations · 2")
            assert "preview_translation" not in requests
            # The previous file is in a different folder and g is held.
            next_clip=line.locator(".neighbour-audio")
            pw.expect(next_clip).to_have_count(1)
            pw.expect(next_clip).to_contain_text("room/h.wav")
            pw.expect(next_clip.locator("button")).to_have_count(1)
            requests.clear()
            pw.expect(matches.locator("button")).to_have_count(0)
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(2)
            pw.expect(matches).to_contain_text("room/a.wav")
            pw.expect(matches).to_contain_text("room/b.wav")
            pw.expect(matches.locator("button").first).to_contain_text("Das Ufer.")
            pw.expect(matches.locator("small").first).to_contain_text("Sailor")
            role=line.get_by_role("textbox",name="Role",exact=True)
            role.fill("Guide")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button").first).to_contain_text("Die Bank.")
            pw.expect(matches.locator("small").first).to_contain_text("Guide")
            pw.expect(matches.locator("small").first).to_contain_text("room/c.wav")
            pw.expect(matches.locator("button")).to_have_count(2)
            pw.expect(target).to_have_value("")
            role.fill("")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("small").first).to_contain_text("room/a.wav")
            pw.expect(matches.locator("small").first).to_contain_text("Teller")
            pw.expect(matches.locator("button")).to_have_count(2)
            role.fill("Sailor")
            sibling=panel.locator("details").filter(has=page.locator("summary").filter(has_text="room/b.wav"))
            sibling.locator(":scope > summary").press("Enter")
            sibling_source=sibling.locator("textarea").first
            sibling_target=sibling.locator("textarea").last
            pw.expect(sibling.locator(".neighbour-audio")).to_have_count(2)
            previous=sibling.get_by_role("button",name="Previous in batch · A · Original",exact=True)
            if scope=="role":
                sibling.locator("audio").evaluate("""player=>{
                    player.play=()=>new Promise((resolve,reject)=>{player.failStart=reject;});
                }""")
            previous.press("Enter")
            pw.expect(sibling.locator(".listening-path")).to_contain_text("room/a.wav")
            pw.expect(previous).to_be_focused()
            if scope=="role":
                pw.expect(sibling_target).to_be_enabled()
                sibling.locator("audio").evaluate("""player=>{
                    player.failStart(new Error("delayed failure"));
                    delete player.play;
                }""")
                pw.expect(previous).to_have_attribute("aria-pressed","false")
                pw.expect(sibling.locator(".listening-path")).not_to_contain_text("room/a.wav")
            assert requests==["listen"]
            requests.clear()
            sibling_target.fill("Am Ufer.")
            sibling_language=sibling.get_by_label("Source language for this line")
            sibling_language.select_option("fr")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(1)
            pw.expect(matches).not_to_contain_text("Am Ufer.")
            sibling_language.select_option("en")
            pw.expect(matches.locator("summary")).to_contain_text("Use as draft · 2")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button").first).to_contain_text("Am Ufer.")
            pw.expect(matches.locator("small").first).to_contain_text("Unsaved")
            pw.expect(matches).not_to_contain_text("Das Ufer.")
            matches.locator("button").first.press("Enter")
            pw.expect(target).to_have_value("Am Ufer.")
            target.fill("")
            sibling_target.fill("Das Ufer.")
            sibling_source.fill("Left.")
            source.fill("Left.")
            pw.expect(matches).to_be_hidden()
            sibling_target.fill("Links.")
            pw.expect(matches).to_be_visible()
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(1)
            pw.expect(matches.locator("button")).to_contain_text("Links.")
            sibling_target.fill("")
            pw.expect(matches).to_be_hidden()
            sibling.get_by_role("button",name="Discard changes to this line",exact=True).click()
            pw.expect(sibling_source).to_have_value("Bank.")
            pw.expect(sibling_target).to_have_value("Das Ufer.")
            assert not requests and call("open",id=key)==before
            source.fill("bank.")
            pw.expect(matches).to_be_hidden()
            source.fill("Bank.")
            language=line.get_by_label("Source language for this line")
            language.select_option("fr")
            pw.expect(matches.locator("summary")).to_contain_text("Saved translations · 1")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(1)
            pw.expect(matches.locator("button")).to_contain_text("Andere Sprache")
            language.select_option("de")
            pw.expect(matches).to_be_hidden()
            language.select_option("en")
            matches.locator("summary").press("Enter")
            pw.expect(matches.locator("button")).to_have_count(2)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            matches.locator("button").filter(has_text="Das Ufer.").press("Enter")
            pw.expect(target).to_have_value("Das Ufer.")
            pw.expect(target).to_be_focused()
            assert not requests and call("open",id=key)==before
            panel.get_by_role("button",name="Save edits without rendering").press("Enter")
            pw.expect(panel.get_by_role("button",name="Save edits without rendering")).to_be_hidden()
            saved=call("open",id=key)
            assert saved["rows"][5]["target"]=="Das Ufer."
            assert saved["rows"][:5]==before["rows"][:5] and saved["rows"][6:]==before["rows"][6:]
            assert requests==["save_edits"]
            repeat=line.locator(".repeat-translation")
            pw.expect(repeat.locator("summary")).to_contain_text("Sailor (2)")
            repeat.locator("summary").press("Enter")
            pw.expect(repeat.locator("input")).to_have_count(2)
            repeat.get_by_label("room/i.wav").uncheck()
            repeat.get_by_label("room/h.wav").uncheck()
            pw.expect(repeat.locator("button")).to_be_disabled()
            repeat.get_by_label("room/h.wav").check()
            pw.expect(repeat.locator("button")).to_contain_text(" · 1")
            page.locator("#language").select_option("de")
            pw.expect(repeat.locator("button")).to_contain_text("Änderungen ohne Rendern speichern · 1")
            pw.expect(repeat.get_by_label("room/i.wav")).not_to_be_checked()
            page.locator("#language").select_option("en")
            assert requests==["save_edits"]
            repeat.locator("button").press("Enter")
            pw.expect(repeat.locator("summary")).to_contain_text("Sailor (1)")
            updated=call("open",id=key)
            assert requests==["save_edits","save_edits"]
            assert updated["revision"]==saved["revision"]+1
            for i,row in enumerate(updated["rows"]):
                if i==7:
                    assert row["target"]=="Das Ufer." and row["effect"]=="radio" and row["direction"]=="whisper"
                else:
                    assert row==saved["rows"][i]
            repeat.locator("summary").press("Enter")
            newer=call("set_hold",id=key,revision=updated["revision"],index=8,held=True)
            repeat.locator("button").press("Enter")
            pw.expect(panel.locator("output")).to_contain_text("Reopen the batch")
            assert call("open",id=key)==newer
            # Reopen with queued voices and unrelated unfinished translations.
            for pos in range(1,queued_count+1):
                quick.queue_voice(newer["rows"][pos],0)
            if scope=="role":
                newer["rows"][2]["role"]="Sailor"
                quick.queue_voice(newer["rows"][3],0)  # Guide must stay queued.
            quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",newer)
            monkeypatch.setattr(quick,"render_preview",lambda *a:(dict(error="model_not_ready"),409))
            monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Das Ufer.")
            if scope=="role":
                call("process",id=key,index=1,revision=newer["revision"],locale="auto",backend="cpu",
                     single_line=True,voice_scope=scope)
            else:
                page.reload()
                panel.get_by_text("Open unfinished batch",exact=True).click()
                queued=panel.get_by_role("button",name=f"Render queued voice changes only ({queued_count})")
                pw.expect(queued).to_be_visible()
                requests.clear()
                queued.press("Enter")
                pw.expect(panel.locator("summary:focus")).to_contain_text("room/b.wav")
                pw.expect(queued).to_be_hidden()
                assert requests==["process"]
            paused=call("open",id=key)
            assert paused["rows"][1]["issue"]=="model_not_ready"
            assert paused.get("resume_line")==1 and paused.get("resume_voices")==scope
            assert paused["rows"][2:]==newer["rows"][2:]
            release=threading.Event()
            interrupt=queued_count==3 or scope=="role"
            if not interrupt:
                release.set()
            def resume_render(*args):
                assert release.wait(20)
                return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
            monkeypatch.setattr(quick,"render_preview",resume_render)
            page.reload()
            panel.get_by_text("Open unfinished batch",exact=True).click()
            listed=call("list")["voice_changes"][key]
            assert listed==dict(count=queued_count,role="Sailor" if scope=="role" else None)
            title="Resume this line" if queued_count==1 else f"Resume voice changes ({queued_count})"
            resume=panel.get_by_role("button",name=title,exact=True)
            pw.expect(resume).to_be_visible()
            requests.clear()
            resume.press("Enter")
            if interrupt:
                stop=page.get_by_role("button",name="Stop after line",exact=True)
                try:
                    pw.expect(stop).to_be_visible()
                    stop.press("Enter")
                finally:
                    release.set()
            pw.expect(panel.locator("summary:focus")).to_contain_text("room/b.wav")
            if interrupt:
                assert requests==["process"]
                pw.expect(panel.locator("output")).to_contain_text("Batch stopped")
                stopped=call("open",id=key)
                assert stopped["rows"][1]["take"] and stopped["rows"][2:]==newer["rows"][2:]
                if scope=="role":
                    assert stopped["pending_voice_role"]=="Sailor"
                    for held in (True,False):
                        stopped=call("set_hold",id=key,index=12,held=held,revision=stopped["revision"])
                        assert stopped["pending_voice_role"]=="Sailor"
                    page.reload()
                    pw.expect(panel.locator("span:visible").filter(has_text="Resume voice changes (1) · Sailor").first).to_be_visible()
                    panel.get_by_text("Open unfinished batch",exact=True).click()
                    continue_role=panel.get_by_role("button",name="Resume voice changes (1) · Sailor")
                    pw.expect(continue_role).to_be_focused()
                    requests.clear()
                    continue_role.press("Enter")
                else:
                    panel.get_by_role("button",name="Render queued voice changes only (2)").press("Enter")
                pw.expect(panel.locator("summary:focus")).to_contain_text("room/c.wav")
            assert requests==["process"]*(1 if scope=="role" else queued_count)
            finished=call("open",id=key)
            assert "resume_line" not in finished and "resume_voices" not in finished
            assert "pending_voice_role" not in finished
            assert all(row["take"] for row in finished["rows"][1:queued_count+1])
            assert finished["rows"][0]==newer["rows"][0]
            assert finished["rows"][queued_count+1:]==newer["rows"][queued_count+1:]
            remaining=call("list")["voice_changes"].get(key)
            if scope=="role":
                assert remaining==dict(count=1,role=None)
                pw.expect(panel.get_by_role("button",name="Render queued voice changes only (1)")).to_be_visible()
            else:
                assert remaining is None
        finally:
            browser.close()
            server.shutdown()
            worker.join(8)


def test_preflight_translation_is_batch_scoped(tmp_path,monkeypatch):
    import os
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles","ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=SimpleNamespace(needs_input=True,read_only=False)
    translations=[]
    def translate(raw,source,target,locale,previous=None):
        translations.append((source,locale,previous))
        return source,"Hallo"
    monkeypatch.setattr(quick,"recognize_recording",lambda d,a,l:("Hello","en") if l=="auto" else "Hallo")
    monkeypatch.setattr(quick,"guided_reference",lambda disc,audio,source,*args:quick.reference(audio,source))
    monkeypatch.setattr(quick,"render_preview",lambda *a:(
        dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        monkeypatch.setattr(server.disc,"_prepare_line",translate)
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":844})
            page.set_default_timeout(15000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            files=panel.locator('input[type="file"]').first
            consent=panel.locator(".quick-consent input")
            def select(*names):
                files.set_input_files([dict(name=n,mimeType="audio/wav",buffer=base64.b64decode(clip())) for n in names])
                pw.expect(panel.locator("output")).to_contain_text(names[-1])
                pw.expect(consent).not_to_be_checked()
            pw.expect(panel).to_be_visible()
            pw.expect(consent).to_be_hidden()
            select("first.wav")
            consent.check()
            select("second.wav")
            consent.check()
            start=panel.get_by_text("Start batch",exact=True)
            start.click()
            pw.expect(panel.locator("code").first).to_contain_text("Exports",timeout=20000)
            assert translations==[("Hello","en",None),("Hello","en",("Hello","Hallo"))]
            key=server.quick_batch.snapshot()["id"]
            doc=quick.action(server,dict(action="open",id=key))
            assert [r["path"] for r in doc["rows"]]==["first.wav","second.wav"]
            assert "noncommercial" not in doc and all(r["take"] for r in doc["rows"])
            page.reload()
            panel.locator("details").first.locator("summary").click()
            panel.locator("details").first.locator("select").last.select_option(key)
            pw.expect(consent).to_be_visible()
            pw.expect(consent).not_to_be_checked()
            consent.check()
            select("third.wav")
            start.click()
            pw.expect(panel.get_by_text("Translate for noncommercial use and resume",exact=True)).to_be_visible(timeout=15000)
            assert len(translations)==2
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


def test_resume_single_line_after_consent_and_reload(tmp_path,monkeypatch):
    import os
    from said.core import model_setup
    from said.ui.server import make_server
    pw = pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=model_setup.ModelSetup(tmp_path/"model-setup.json")
    calls=[]
    def recognize(disc,audio,language):
        calls.append(language)
        if language=="auto":
            return "Hello","en"
        if calls.count("de")==1:
            raise ValueError("speech_setup")
        return "Hallo"
    def render(*args):
        calls.append("render")
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    monkeypatch.setattr(quick,"render_preview",render)
    monkeypatch.setattr(quick,"guided_reference",lambda disc,audio,source,*args:quick.reference(audio,source))
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        def translate(*args):
            calls.append("mt")
            if calls.count("mt")==1:
                raise ValueError("translation")
            return "Hello","Hallo"
        monkeypatch.setattr(server.disc,"_prepare_line",translate)
        key=quick.action(server,dict(action="create",count=2))["id"]
        for i,name in enumerate(("other.wav","selected.wav")):
            doc=quick.action(server,dict(action="add",id=key,revision=i,path=name,audio=clip()))
        untouched=doc["rows"][0]
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":844})
            page.set_default_timeout(12000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            def reopen():
                panel.get_by_text("Open unfinished batch",exact=True).click()
            reopen()
            panel.locator("summary").filter(has_text="selected.wav").last.click()
            panel.get_by_text("Render this line",exact=True).click()
            accept=panel.get_by_text("Translate for noncommercial use and resume",exact=True)
            pw.expect(accept).to_be_visible(timeout=12000)
            assert calls==["auto"]
            page.reload()
            reopen()
            accept.click()
            resume=panel.get_by_text("Resume this line",exact=True)
            pw.expect(resume).to_be_visible(timeout=12000)
            assert calls==["auto","mt"]
            resume.click()
            pw.expect(panel.locator("summary").filter(has_text="selected.wav").last).to_contain_text("CPU")
            pw.expect(panel.get_by_text("Faster Whisper",exact=False).last).to_be_visible(timeout=12000)
            assert calls==["auto","mt","mt","render","de"]
            page.reload()
            reopen()
            resume.click()
            pw.expect(resume).to_be_hidden(timeout=12000)
            doc=quick.action(server,dict(action="open",id=key))
            assert calls==["auto","mt","mt","render","de","de"]
            assert doc["rows"][0]==untouched and doc["rows"][1]["take"]
            assert not doc["rows"][1].get("check_pending") and "resume_line" not in doc
            assert not list((tmp_path/"QuickAudio"/key/"Exports").glob("*"))
            panel.get_by_text("Start batch",exact=True).click()
            pw.expect(accept).to_be_visible(timeout=12000)
            assert calls[-1]=="auto" and calls.count("mt")==2
            # Suggestions use the edited source without changing the saved take.
            original_doc=quick.action(server,dict(action="open",id=key))
            line=panel.locator("details").filter(has=page.locator("summary").filter(has_text="selected.wav"))
            if not line.evaluate("node=>node.open"):
                line.locator("summary").click()
            def suggest(audio,source,target,locale,previous):
                assert (audio,target,locale)==(None,"","en")
                assert source in ("Good evening","Not a good evening")
                return source,"Guten Abend"
            monkeypatch.setattr(server.disc,"_prepare_line",suggest)
            # The browser dispatches toggle after the click, then SAID builds the editor.
            fields=line.locator("textarea")
            pw.expect(fields).to_have_count(2)
            source,target=fields.all()
            source.fill("Good evening")
            line.get_by_text("Preview translation",exact=True).click()
            request=line.get_by_text("Generate noncommercial preview",exact=True)
            request.click()
            use=line.get_by_text("Use as draft",exact=True)
            pw.expect(use).to_be_visible(timeout=12000)
            pw.expect(target).to_have_value("Hallo")
            source.fill("Not a good evening")
            pw.expect(use).to_have_count(0)
            request.click()
            suggestion=line.locator(".translation-suggestion")
            pw.expect(suggestion).to_contain_text("Check negation in original and translation")
            pw.expect(target).to_have_value("Hallo")
            source.fill("Different")
            pw.expect(use).to_have_count(0)
            pw.expect(suggestion).not_to_contain_text("Check negation")
            source.fill("Good evening")
            request.click()
            pw.expect(use).to_be_visible(timeout=12000)
            line.get_by_label("Use saved context").uncheck()
            pw.expect(use).to_have_count(0)
            with page.expect_response(lambda r:r.url.endswith("/api/quick-audio") and
                                      r.request.post_data_json["action"]=="preview_translation") as reply:
                request.click()
            assert reply.value.request.post_data_json["context"] is False
            use.click()
            pw.expect(target).to_have_value("Guten Abend")
            assert quick.action(server,dict(action="open",id=key))==original_doc
            line.get_by_text("Discard changes to this line",exact=True).click()
            pw.expect(line.locator("textarea").last).to_have_value("Hallo")
            assert quick.action(server,dict(action="open",id=key))==original_doc
            from said.ui import print_workspace
            def model_translate(texts,**kwargs):
                text,=texts
                return {text:{"Hello.":"Hallo.","At the river. ||| Hello.":"Am Fluss. ||| Hallo.",
                              "The bank.":"Die Bank.","At the river. ||| The bank.":"Am Fluss. ||| Das Ufer.",
                              "The bank. ||| "+original_doc["rows"][1]["source"]:"Das Ufer. ||| Hallo",
                              "Das Ufer.":"The bank."}[text]}
            monkeypatch.setattr(server.disc,"_prepare_line",DiscSession._prepare_line.__get__(server.disc))
            monkeypatch.setattr(print_workspace,"_local_translation",
                                lambda owner,data,compute:compute(SimpleNamespace(translate=model_translate)))
            original_doc["rows"][0].update(source="At the river.",target="Am Fluss.",language="en")
            quick.write_receipt(tmp_path/"QuickAudio"/key/"project.json",original_doc)
            page.reload()
            reopen()
            line.locator("summary").click()
            source.fill("The bank.")
            line.get_by_text("Preview translation",exact=True).click()
            request.click()
            pw.expect(line.get_by_text("With context",exact=True)).to_be_visible()
            pw.expect(line.get_by_text("Without context",exact=True)).to_be_visible()
            pw.expect(use).to_have_count(2)
            use.last.press("Enter")
            pw.expect(target).to_have_value("Die Bank.")
            line.get_by_text("Preview translation",exact=True).click()
            request.click()
            use.press("Enter")
            pw.expect(target).to_have_value("Das Ufer.")
            source.fill("Hello.")
            line.get_by_text("Preview translation",exact=True).click()
            request.click()
            pw.expect(line.get_by_text("Without context",exact=True)).to_be_visible()
            pw.expect(line.get_by_text("With context",exact=True)).to_have_count(0)
            pw.expect(use).to_have_count(1)
            earlier=panel.locator("details").filter(has=page.locator("summary").filter(has_text="other.wav"))
            earlier.locator("summary").click()
            earlier.locator("textarea").last.fill("Beim Fluss.")
            adjacent=line.locator(".neighbour-audio")
            pw.expect(adjacent).to_contain_text("Am Fluss.")
            pw.expect(adjacent).to_contain_text("Beim Fluss.")
            draft_jump=adjacent.get_by_role("button",name="Unsaved · other.wav")
            earlier.locator("summary").press("Enter")
            draft_jump.press("Enter")
            pw.expect(earlier.locator("summary")).to_be_focused()
            pw.expect(use).to_have_count(0)
            draft_option=line.get_by_label("Use previous line draft")
            draft_option.check()
            request.click()
            pw.expect(line.locator(".translation-suggestion")).to_contain_text("At the river. → Beim Fluss.")
            earlier.locator("textarea").last.fill("Am Fluss.")
            pw.expect(draft_option).to_be_hidden()
            pw.expect(draft_jump).to_have_count(0)
            pw.expect(adjacent).not_to_contain_text("Beim Fluss.")
            pw.expect(use).to_have_count(0)
            line.get_by_text("Discard changes to this line",exact=True).click()
            earlier.locator("textarea").first.fill("The bank.")
            earlier.get_by_text("Preview translation",exact=True).click()
            follow=earlier.get_by_label("Compare using the next saved line")
            follow.check()
            earlier.get_by_text("Generate noncommercial preview",exact=True).click()
            variant=earlier.get_by_role("group",name="With next line",exact=True)
            pw.expect(variant).to_contain_text("Das Ufer.")
            pw.expect(earlier.locator("textarea").last).to_have_value("Am Fluss.")
            line.locator("textarea").last.fill("Hi")
            pw.expect(follow).to_be_hidden()
            pw.expect(variant).to_have_count(0)
            assert quick.action(server,dict(action="open",id=key))==original_doc
        finally:
            browser.close()
            server.shutdown()
            worker.join()


def test_setup_resumes_only_after_asr_save(tmp_path,monkeypatch):
    import os
    from said.core import model_setup
    from said.ui.server import make_server
    pw = pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)") if key in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    setup=model_setup.ModelSetup(tmp_path/"model-setup.json")
    packages=set()
    monkeypatch.setattr(model_setup,"find_spec",lambda package:package in packages or None)
    setup.hardware=model_setup.hardware_advice(SimpleNamespace(ram_mib=24*1024,gpu_mib=None,gpu_name=None,
                                                              system="test",physical_cores=2))
    placeholder=tmp_path/"asr"
    placeholder.mkdir()
    for name in model_setup.FASTER_WHISPER_FILES:
        (placeholder/name).write_bytes(b'{"model_type":"whisper"}' if name=="config.json" else b"fixture")
    calls=[]
    def recognize(disc,audio,language):
        calls.append(language)
        if setup.settings["asr"]["existing"]!=str(placeholder):
            raise ValueError("speech_setup")
        return ("Hallo","de") if language=="auto" else "Hallo"
    monkeypatch.setattr(quick,"recognize_recording",recognize)
    def render(*args):
        if not setup.saved_digest:
            return dict(error="model_not_ready"),409
        return dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200
    monkeypatch.setattr(quick,"render_preview",render)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="en-US",viewport={"width":390,"height":844})
            page.set_default_timeout(10000)
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            # Playwright can inject files into a disabled fieldset during startup.
            pw.expect(panel.locator('input[type="file"]').first).to_be_enabled()
            panel.locator('input[type="file"]').first.set_input_files(
                dict(name="line.wav",mimeType="audio/wav",buffer=base64.b64decode(clip())))
            panel.get_by_text("Start batch",exact=True).click()
            panel.get_by_text("Set up and resume after saving",exact=True).click()
            card=page.locator('[data-quick-model="asr"]')
            pw.expect(card).to_be_visible()
            assert calls==["auto"]
            drama=page.locator('[data-quick-model="drama3"]')
            pw.expect(drama.locator("select")).to_have_value("q2")
            pw.expect(drama.locator(".model-advice")).to_contain_text("Drama 3 Q2")
            pw.expect(drama.locator(".model-advice")).to_contain_text("25%")
            pw.expect(page.get_by_label("Reverb TTS")).to_be_hidden()
            pw.expect(card).to_contain_text("missing Python packages")
            assert not setup.downloads.rows and setup.drama_install["state"]=="idle"
            entry=card.locator("input").first
            pw.expect(entry).to_be_focused()
            pw.expect(entry).to_be_in_viewport()
            save=page.locator(".model-setup button[type=submit].primary").first
            with page.expect_response(lambda r:r.url.endswith("/api/model-setup") and r.request.method=="POST") as response:
                save.click()
            assert response.value.ok
            pw.expect(save).to_be_enabled()
            pw.expect(card).to_be_visible()
            assert calls==["auto"]
            entry.fill(str(placeholder))
            import json
            from said.ui.locales import interface_locales
            for tag in (*interface_locales(),"de"):
                page.locator("#language").select_option(tag)
                labels=json.loads((Path(quick.__file__).parent/"i18n"/tag/"strings.json").read_bytes())
                pw.expect(card).to_contain_text(labels["modelSetup.quickMissing"])
                pw.expect(drama.locator(".model-advice")).to_contain_text(labels["modelSetup.quickFit"])
                pw.expect(drama).to_contain_text(labels["modelSetup.quickBuild"])
                pw.expect(entry).to_have_value(str(placeholder))
            pw.expect(card).to_contain_text("fehlen Python-Pakete")
            pw.expect(drama.locator(".model-advice")).to_contain_text("25 % Reserve")
            pw.expect(entry).to_have_value(str(placeholder))
            page.locator("#language").select_option("en")
            pw.expect(card).to_contain_text("missing Python packages")
            with page.expect_response(lambda r:r.url.endswith("/api/model-setup") and r.request.method=="POST") as response:
                save.click()
            assert response.value.ok
            pw.expect(save).to_be_enabled()
            pw.expect(card).to_contain_text("missing Python packages")
            assert calls==["auto"] and not setup.downloads.rows
            packages.update(("faster_whisper","ctranslate2"))
            save.click()
            panel.get_by_text("Set up and resume after saving",exact=True).click()
            model=tmp_path/"voice.gguf"
            field=drama.locator("input").first
            pw.expect(field).to_be_focused()
            model.write_bytes(b"invalid!")
            field.fill(str(model))
            save.click()
            pw.expect(drama).to_contain_text("Check incomplete")
            assert not setup.saved_digest and not setup.settings["drama3"]["existing"]
            model.write_bytes(b"GGUF0000")
            # A folder button updates its field without a DOM input event.
            release=threading.Event()
            fingerprint=model_setup.PinnedDownload.fingerprint_gguf
            def delayed(path):
                assert release.wait(10)
                return fingerprint(path)
            monkeypatch.setattr(model_setup.PinnedDownload,"fingerprint_gguf",staticmethod(delayed))
            before=setup.revision
            for change in ("folder","file","reopen"):
                release.clear()
                try:
                    save.click()
                    pw.expect(save).to_be_disabled()
                    if change=="folder":
                        drama.locator(".default-folder").click()
                    elif change=="file":
                        field.fill(str(tmp_path/"other.gguf"))
                    else:
                        panel.get_by_role("button",name="Set up models",exact=True).click()
                        pw.expect(drama).to_be_hidden()
                        panel.get_by_text("Set up and resume after saving",exact=True).click()
                finally:
                    release.set()
                pw.expect(save).to_be_enabled()
                pw.expect(drama).to_contain_text("Checked for this session")
                assert setup.revision==before and not setup.saved_digest
                if change=="file":
                    pw.expect(field).to_have_value(str(tmp_path/"other.gguf"))
                    field.fill(str(model))
            save.click()
            pw.expect(panel.locator("code")).to_contain_text("Exports",timeout=12000)
            assert calls==["auto","auto","de"]
            assert len(list((tmp_path/"QuickAudio").glob("*/Input/*")))==1
        finally:
            try:
                browser.close()
            finally:
                server.shutdown()
                worker.join()


def test_long_translation_keeps_source_and_continues_batch(tmp_path,monkeypatch):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    texts=iter(["First","Second"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:(next(texts),"en"))
    monkeypatch.setattr(server.disc,"_prepare_line",
                        lambda audio,s,*a:(s,"x"*(401 if s=="First" else 400)))
    call("translate_batch",id=key,revision=2,noncommercial=True)
    server.quick_batch.worker.join(10)
    assert server.quick_batch.snapshot()["state"]=="translated"
    first,second=call("open",id=key)["rows"]
    assert first["source"]=="First" and not first.get("target")
    assert first["issue"]=="translation_length"
    assert second["target"]=="x"*400


def test_long_translation_keyboard_recovery(tmp_path,monkeypatch):
    from said.ui.server import make_server
    import os
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ):
        pytest.skip("Edge unavailable")
    setup=SimpleNamespace(needs_input=True,read_only=False)
    texts=iter(["First","Second"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:(next(texts),"en"))
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        server.disc=DiscSession(None,tmp_path)
        server.disc.picker=True
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            context=browser.new_context(locale="de-DE",viewport={"width":390,"height":844})
            page=context.new_page()
            page.goto(server.url+"/?boot="+server.boot)
            panel=page.locator(".quick-audio")
            with page.expect_file_chooser() as picker:
                panel.get_by_role("button",name="Dateien",exact=True).click()
            picker.value.set_files([
                dict(name=name,mimeType="audio/wav",buffer=base64.b64decode(clip()))
                for name in ("a.wav","b.wav")])
            pw.expect(panel.locator("output")).to_contain_text("b.wav")
            monkeypatch.setattr(server.disc,"_prepare_line",
                                lambda audio,s,*a:(s,"x"*401 if s=="First" else "Zweite"))
            translate=panel.get_by_role("button",name="Nur übersetzen",exact=True)
            if not translate.is_visible():
                panel.get_by_text("Details und gespeicherte Stapel",exact=True).press("Enter")
            translate.press("Enter",timeout=5000)
            panel.get_by_role("button",name="Nichtkommerziell übersetzen und fortsetzen").press("Enter",timeout=10000)
            notice=panel.locator("summary").filter(has_text="Übersetzung zu lang")
            pw.expect(notice).to_contain_text("400",timeout=10000)
            notice.press("Enter")
            target=panel.get_by_label("Deutsch",exact=True).filter(visible=True).first
            target.fill("Erste",timeout=5000)
            panel.get_by_role("button",name="Änderungen ohne Rendern speichern").press("Enter",timeout=5000)
            pw.expect(panel.locator("output")).to_contain_text("Geänderte Zeilen gespeichert · 1")
            pw.expect(notice).to_have_count(0)
            pw.expect(panel.locator("summary").filter(has_text="a.wav · ").first).to_be_focused()
            key=quick.action(server,dict(action="list"))["ids"][0]
            rows=quick.action(server,dict(action="open",id=key))["rows"]
            assert [r["target"] for r in rows]==["Erste","Zweite"]
        finally:
            browser.close()
            server.shutdown()
            worker.join(10)


@pytest.mark.parametrize("tokens", [["word"]*191, ["eng_Latn"]])
def test_rejected_passage_only_stops_one_line(tmp_path,monkeypatch,tokens):
    from said.text import print_translation as mt
    from said.ui import print_workspace
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),retiring=threading.Event(),
                           quick_batch=quick.QuickBatch(),model_setup=object())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=2)["id"]
    for i in range(2):
        call("add",id=key,revision=i,path=f"{i}.wav",audio=clip())
    texts=iter(["Problem","Second"])
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:(next(texts),"en"))
    monkeypatch.setattr(print_workspace,"_translation_path",lambda:tmp_path)
    monkeypatch.setattr(mt,"WEIGHTS",{})
    model=mt.CpuTranslator.__new__(mt.CpuTranslator)
    model.tokenizer=SimpleNamespace(
        encode=lambda text,**kw:SimpleNamespace(tokens=tokens if text=="Problem" else ["word"]*190),
        token_to_id=lambda token:1,decode=lambda ids,**kw:"Zweite")
    model.model=SimpleNamespace(translate_batch=lambda *a,**kw:[
        SimpleNamespace(hypotheses=[["deu_Latn","word"]])])
    monkeypatch.setattr(mt,"CpuTranslator",lambda path:model)
    def run(revision):
        call("translate_batch",id=key,revision=revision,noncommercial=True)
        server.quick_batch.worker.join(10)
        return server.quick_batch.snapshot()["state"]
    assert run(2)=="translated"
    doc=call("open",id=key)
    first,second=doc["rows"]
    assert first["source"]=="Problem" and first["issue"]=="translation_input"
    assert not first.get("target") and second["target"]=="Zweite"
    assert server.disc._prepare_line(None,"Problem","","en",keep_rejected=True)==("Problem","")
    monkeypatch.setattr(print_workspace,"_translation_path",lambda:None)
    assert run(doc["revision"])=="paused"
    assert call("open",id=key)["rows"][0]["issue"]=="translation"


def test_path_conflicts_report_all_indices_before_creation(tmp_path):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path))
    handler=SimpleNamespace(server=server,json=lambda body,status:(body,status))
    names=["NUL.wav","Straße.wav","Strasse.wav","valid.wav","../bad.wav"]
    selection=[dict(path=name,source_hash="a"*64) for name in names]
    body,status=quick.handle(handler,dict(action="create",count=len(names),selection=selection))
    assert status==409
    assert body==dict(error="invalid_path",invalid=[0,4],duplicates=[1,2])
    assert not quick.action(server,dict(action="list"))["ids"]
    counts=dict(empty=0,oversized=0,duplicate=2,unsupported=0,invalid_path=2)
    doc=quick.action(server,dict(action="create",count=1,selection=selection[3:4],excluded=counts))
    assert doc["intake"]["presented"]==5
    assert all(name not in str(doc) for name in names if name!="valid.wav")


@pytest.mark.parametrize("sample",["silent","diagnosed","missing_text"])
def test_bad_role_sample_preserves_finished_take(tmp_path,monkeypatch,sample):
    server=SimpleNamespace(disc=DiscSession(None,tmp_path),model_setup=object(),retiring=threading.Event())
    def call(op,**data):
        return quick.action(server,dict(action=op,**data))
    key=call("create",count=2,folder_roles=True)["id"]
    silent=base64.b64encode(base64.b64decode(clip())[:44]+bytes(32000)).decode()
    for i,audio in enumerate((clip() if sample=="missing_text" else silent,clip())):
        call("add",id=key,revision=i,path=f"Guard/{i}.wav",audio=audio)
    monkeypatch.setattr(quick,"recognize_recording",lambda *a:"Hallo")
    monkeypatch.setattr(quick,"render_preview",lambda *a,**kw:(
        dict(audio=clip(),reached_limit=False,samples=16000,rate=16000),200))
    options=dict(locale="en",backend="cpu",source="Hello",target="Hallo")
    before=call("process",index=1,id=key,revision=2,**options)
    handler=SimpleNamespace(server=server,json=lambda body,status:(body,status))
    request=dict(action="process",index=1,id=key,revision=3,voice=0,single_line=True,**options)
    assert quick.handle(handler,request)==(dict(error="voice_review",sample_index=0,missing_text=True),409)
    with pytest.raises(ValueError,match="voice_review"):
        call("process",index=1,id=key,revision=3,voice=0,single_line=True,**options)
    assert call("open",id=key)==before
    edit=dict(source="Hello",target="Hallo",role="Guard",voice=0,direction="auto",effect="none",source_locale="batch")
    if sample=="missing_text":
        saved=call("save_edits",id=key,revision=3,locale="en",backend="cpu",
                   edits=[dict(index=1,**edit),dict(index=0,**edit)])
        assert saved["rows"][0]["source"]=="Hello" and saved["rows"][1]["voice"]==0
        return
    if sample=="diagnosed":
        call("process",index=0,id=key,revision=3,**options)
    else:
        call("save_edits",id=key,revision=3,locale="en",backend="cpu",
             edits=[dict(index=0,**edit)])
    before=call("open",id=key)
    assert before["rows"][1]["take"] and before["rows"][0]["source"]=="Hello"
    assert quick.handle(handler,dict(request,revision=4))==(
        dict(error="voice_review",sample_index=0,missing_text=False),409)
    with pytest.raises(ValueError,match="voice_review"):
        call("role_voice",id=key,index=0,revision=4,role="Guard")
    assert call("open",id=key)==before
    with pytest.raises(ValueError,match="voice_review"):
        call("save_edits",id=key,revision=4,locale="en",backend="cpu",
             edits=[dict(index=0,**dict(edit,role="New")),dict(index=1,**edit)])
    assert call("open",id=key)==before
    with pytest.raises(ValueError,match="voice_review"):
        call("process",index=1,id=key,revision=4,voice=0,**options)
    assert call("open",id=key)==before
