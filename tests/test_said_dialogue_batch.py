"""Background processing and portable media inventory regression tests."""
import threading
import time
from types import SimpleNamespace
import zipfile

import pytest

from said.ui.dialogue_batch import DialogueBatch


def test_missing_first_release_never_installs_or_changes_keys(monkeypatch):
    from said.ui import updates
    monkeypatch.delenv("SAID_UPDATE_PUBLIC_KEY",raising=False)
    for payload in (b"[]",b'[null, {}, {"tag_name":123}, {"tag_name":"v99.0.0","draft":true}]'):
        monkeypatch.setattr(updates, "fetch", lambda url, limit: payload)
        assert updates.check() is None
        assert not updates.enabled()


@pytest.mark.parametrize("event",["restart","stop","changed"])
def test_resume_at_line_boundary(tmp_path,event):
    from said.ui import disc_session
    import wave
    root=tmp_path/"Game"/"Voices"/"Pilot"
    root.mkdir(parents=True)
    for i in range(2):
        with wave.open(str(root/f"{i}.wav"),"wb") as stream:
            stream.setparams((1,2,16000,0,"NONE","NONE"))
            stream.writeframes(bytes(32000))
        (root/f"{i}.txt").write_text("Hallo")
    def server(path):
        disc=disc_session.DiscSession(path,tmp_path/"output")
        disc.picker=True
        return SimpleNamespace(disc=disc,model_setup=SimpleNamespace(read_only=False),
                               retiring=threading.Event())
    first=server(root.parent.parent)
    batch=DialogueBatch()
    batch.attach(first,tmp_path)
    old=first.disc.action
    def action(data):
        result=old(data)
        if "line" in data:
            if event=="stop":
                batch.stop.set()
            else:
                first.retiring.set()
        return result
    first.disc.action=action
    batch.action(first,dict(dialogue_batch="prepare",revision=first.disc.current.revision,locale="de"))
    batch.worker.join(10)
    assert batch.status["done"]==1
    if event=="changed":
        (root/"0.txt").write_text("Anders")
    second=server(None)
    resumed=DialogueBatch()
    resumed.attach(second,tmp_path)
    if event!="restart":
        assert resumed.worker is None
        return
    resumed.worker.join(10)
    assert resumed.status["state"]=="done"
    rows=second.disc.action(dict(revision=second.disc.current.revision,voices=0))["rows"]
    assert [r["version"] for r in rows]==[1,1]


@pytest.mark.parametrize("selected,expected,state",[
    ("auto",["vulkan","cpu","cpu"],"done"),("vulkan",["vulkan"],"failed"),
    ("cpu",["cpu","cpu"],"done"),
    ("auto",["vulkan","vulkan","cpu"],"midway"),
    ("auto",["vulkan"],"stop")])
def test_game_batch_device_policy(monkeypatch,selected,expected,state):
    from said.ui import dialogue_batch, text_editor
    rows=[dict(id=i,source="Hello",target="Hallo") for i in range(2)]
    def action(data):
        if "voice" in data:
            return dict(wav="YQ==")
        return dict(total=2,rows=rows)
    server=SimpleNamespace(retiring=threading.Event(),last_speech_backend="vulkan",
        model_setup=object(),disc=SimpleNamespace(picker=True,
            current=SimpleNamespace(folder=True,revision="test"),action=action))
    calls=[]
    def render(server,setup,text,device,current,ref,key):
        assert current()
        calls.append(device)
        if device=="vulkan" and (state!="midway" or key=="1"):
            if state=="stop":
                batch.stop.set()
            return dict(error="vulkan_unavailable"),409
        return dict(reached_limit=False,rate=16000,samples=16000,window_ms=1000),200
    monkeypatch.setattr(text_editor,"render_preview",render)
    monkeypatch.setattr(dialogue_batch,"guided_reference",lambda *a:{})
    batch=DialogueBatch()
    batch.action(server,dict(revision="test",dialogue_batch="render",locale="en",backend=selected))
    batch.worker.join(10)
    assert calls==expected
    if state=="stop":
        assert batch.status["state"]=="stopped"
        return
    assert bool(batch.status.get("cpu_fallback"))==(selected=="auto")
    if state in ("done","midway"):
        assert batch.status["state"]=="done"
        assert batch.status["done"]==2 and batch.status["last_device"]=="cpu"
    else:
        assert batch.status["state"]=="failed"
        assert batch.status["error"]=="vulkan_unavailable" and batch.status["done"]==0


def test_game_preview_device_and_late_reply(tmp_path,monkeypatch):
    import base64, io, os, wave
    from pathlib import Path
    from said.native import runtime
    from said.ui.server import make_server
    pw=pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    out=io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(b"\x01\x10"*16000)
    audio=base64.b64encode(out.getvalue()).decode()
    calls=[]
    entered,release=threading.Event(),threading.Event()
    def native(setup,text,*,backend,reference):
        runtime._reference_pcm(reference)
        calls.append((backend,reference["source_locale"]))
        if len(calls)==1:
            entered.set()
            assert release.wait(30)
        if backend=="vulkan":
            raise ValueError("vulkan_unavailable")
        return dict(audio=audio,samples=16000,rate=16000,window_ms=1000,reached_limit=False)
    monkeypatch.setattr(runtime,"render_selected",native)
    setup=SimpleNamespace(needs_input=True,read_only=False)
    with make_server({},0,model_setup=setup) as server,pw.sync_playwright() as driver:
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="de-DE")
            page.goto(server.url+"/?boot="+server.boot)
            page.evaluate("""async wav=>{
              const {gameDialogues}=await import('/game-dialogues.js');
              const {token}=await (await fetch('/api/session')).json();
              const request=async (url,data)=>{
                if(url==='/api/disc'){
                  if(data.dialogue_batch)return {state:'idle'};
                  if(data.voice)return {wav};
                  return {total:1,rows:[{id:1,name:'line.wav',source:'Text',target:'Hallo'}]};
                }
                const r=await fetch(url,{method:'POST',headers:{'X-SAID-Token':token,
                  'Content-Type':'application/json'},body:JSON.stringify(data)});
                const body=await r.json();
                if(!r.ok)throw Object.assign(Error(body.error),{body});
                return body;
              };
              document.body.append(gameDialogues(request,'test',(de,en)=>de));
            }""",audio)
            panel=page.locator(".game-dialogues").last
            locale=panel.get_by_label("Originalsprache",exact=True)
            device=panel.get_by_label("Gerät",exact=True)
            save=panel.get_by_text("WAV speichern",exact=True)
            render=panel.get_by_text("Vertonen",exact=True)
            pw.expect(device).to_have_value("auto")
            locale.select_option("ja")
            with page.expect_response("**/api/drama-preview") as response:
                render.press("Enter")
                assert entered.wait(10)
                locale.select_option("fr")
                release.set()
            assert response.value.status==200
            pw.expect(save).to_be_hidden()
            server.last_speech_backend="vulkan"
            render.press("Enter")
            pw.expect(save).to_be_visible()
            pw.expect(panel).to_contain_text("Automatisch auf CPU gewechselt")
            device.select_option("vulkan")
            pw.expect(save).to_be_hidden()
            with page.expect_response("**/api/drama-preview") as response:
                render.press("Enter")
            assert response.value.status==409
            pw.expect(panel).to_contain_text("Vulkan nicht verfügbar. CPU auswählen.")
            pw.expect(save).to_be_hidden()
            assert calls==[("cpu","ja"),("vulkan","fr"),("cpu","fr"),("vulkan","fr")]
        finally:
            release.set()
            browser.close()
            server.shutdown()
            worker.join(8)


def test_background_stop_and_revision():
    entered, finish = threading.Event(), threading.Event()
    changes = []
    def action(data):
        if data.get("voices") == "release":
            return {}
        if "line" in data:
            entered.set()
            assert finish.wait(5)
            changes.append(data["line"])
            return {"target":"Hallo"}
        return {"rows":[{"id":1},{"id":2}],"total":2}
    server = SimpleNamespace(retiring=threading.Event(),disc=SimpleNamespace(
        picker=True,current=SimpleNamespace(folder=True,revision="test"),action=action))
    batch = DialogueBatch()
    def request(op, revision="test"):
        return batch.action(server,dict(revision=revision,dialogue_batch=op,locale="en"))
    assert request("prepare")["state"] == "running"
    assert entered.wait(5)
    try:
        with pytest.raises(ValueError,match="disc_busy"):
            request("render")
        with pytest.raises(ValueError,match="disc_changed"):
            request("stop","stale")
        assert request("stop")["state"] == "running"
    finally:
        finish.set()
    deadline = time.monotonic()+5
    while request("status")["state"]=="running" and time.monotonic()<deadline:
        time.sleep(.01)
    assert request("status")["state"] == "stopped"
    assert changes == [1]


@pytest.mark.parametrize("ext",["aif","aifc","m4a","opus"])
def test_inventory_does_not_claim_decode(tmp_path, ext):
    from said.game.zip_assets import scan, read_audio
    with zipfile.ZipFile(tmp_path/"game.pk3","w") as archive:
        archive.writestr("lines/one."+ext,b"opaque")
    rows,_,errors = scan(tmp_path,["game.pk3"],{"audio"})
    assert not errors and len(rows)==1
    assert read_audio(tmp_path,rows[0],1024)[0]==b"opaque"
