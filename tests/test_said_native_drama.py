"""Offline regression tests for SAID's local Drama 3 path."""
import hashlib
import json
from pathlib import Path
import subprocess
import wave

import pytest

from said.native import meaning_anchors, prosody_transfer, runtime, sources
from said.core import model_readiness as ready


def test_take_reopens_with_reference_during_processing_failure(tmp_path,monkeypatch):
    import os
    import threading
    from said.ui.project_create import BrowserProjects
    from said.ui.server import make_server
    from said.ui.sound_studio import SoundStudio
    if os.name!="nt" or not any((Path(os.environ[key])/"Microsoft/Edge/Application/msedge.exe").is_file()
                               for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if key in os.environ):
        pytest.skip("Edge unavailable")
    pw = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    wav = tmp_path/"take.wav"
    with wave.open(str(wav),"wb") as stream:
        stream.setparams((1,2,44100,0,"NONE","NONE"))
        stream.writeframes(bytes(44100))
    with make_server({},0) as server, pw.sync_playwright() as driver:
        server.browser_projects = BrowserProjects(tmp_path,server.workspaces,server.games)
        server.sound_studio = SoundStudio(tmp_path)
        browser = driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            context = browser.new_context(locale="de-DE")
            def create():
                page = context.new_page()
                page.set_default_timeout(6000)
                page.goto(server.url+("/?boot="+server.boot if server.boot else "/")+"#/projects")
                page.locator("button[value=game]").first.click()
                page.locator(".local-take-open").first.click()
                return page,page.locator("dialog.local-take-editor")
            def saved():
                with page.expect_download() as ev:
                    dlg.get_by_text("Schnitt speichern",exact=True).click()
                return json.loads(ev.value.path().read_bytes()[68:])
            page,dlg = create()
            dlg.get_by_label("Vertonung · WAV",exact=True).set_input_files(wav)
            dlg.get_by_text("Take öffnen",exact=True).click()
            data = saved()
            data.update(format="said.take.3",voice=dict(active=True,automatic=False,match=True,
                reference=data["inputs"][1],model="lava",room=True,texture=False,adaptive=False))
            raw = json.dumps(data).encode()
            cut = tmp_path/"test.saidtake"
            cut.write_bytes(len(raw).to_bytes(4,"little")+hashlib.sha256(raw).hexdigest().encode()+raw)
            page.close()
            page,dlg = create()
            page.route("**/api/sound-studio",lambda r:r.fulfill(status=503,json={"error":"failed"})
                       if "voice_status" in (r.request.post_data or "") else r.continue_())
            rec = dlg.locator(".take-reopen")
            rec.locator("summary").click()
            rec.locator("input").first.set_input_files([wav,cut])
            rec.get_by_text("Schnitt öffnen",exact=True).click()
            pw.expect(dlg).to_contain_text("Schnitt geladen")
            assert saved()["voice"]==data["voice"]
            dlg.get_by_text("Ganzen Take speichern",exact=True).click()
            pw.expect(dlg).to_contain_text("Stimmverarbeitung zuerst abschließen")
            context.close()
        finally:
            try:
                browser.close()
            finally:
                server.shutdown()
                worker.join(5)


def test_saved_local_gguf_rechecked_and_replaced(tmp_path, monkeypatch):
    from said.core.model_setup import ModelSetup
    path = tmp_path / "setup.json"
    first, other = tmp_path / "a.gguf", tmp_path / "b.gguf"
    first.write_bytes(b"GGUF0000")
    other.write_bytes(b"GGUF1111")
    monkeypatch.setattr(ModelSetup, "describe", lambda self: {})
    monkeypatch.setattr(runtime, "render", lambda model, *args, **kw: model)
    setup = ModelSetup(path)
    setup.update(dict(revision=0, inspect="drama3", variant="local", existing=str(first),
                      parent=None, verify=True))
    worker = setup.installing
    if worker:
        worker.join(5)
    assert runtime.render_selected(setup, "Hi") == first
    def save(instance, file):
        models = {k:dict(v) for k,v in instance.settings.items()}
        models["drama3"]["existing"] = str(file)
        instance.update(dict(revision=instance.revision, install=None, models=models))
    save(setup, first)
    for changed in (False, True):
        if changed:
            first.write_bytes(b"GGUF2222")
        reopened = ModelSetup(path)
        reopened.start()
        reopened.restore_check.join(5)
        if changed:
            assert reopened.drama_install["state"] == "check_mismatch"
            with pytest.raises(ValueError,match="model_not_ready"):
                runtime.render_selected(reopened, "Hi")
        else:
            assert runtime.render_selected(reopened, "Hi") == first
    save(reopened, other)
    assert reopened.benchmark_target() is None
    assert json.loads(path.read_text())["drama_sha256"] is None
    separate = ModelSetup(tmp_path / "separate.json")
    separate.update(dict(revision=0, inspect="drama3", variant="local", existing=str(first),
                         parent=None, verify=True))
    worker = separate.installing
    if worker:
        worker.join(5)
    assert separate.benchmark_target()[0] == first
    save(separate, other)
    assert separate.benchmark_target() is None


def test_single_line_preview_checks_saved_words_before_and_after(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from threading import Event
    from said.ui import text_editor
    from said.ui.project_create import BrowserProjects
    from said.text import job
    projects = BrowserProjects(tmp_path,{},None)
    selection = dict(medium="film",game="",work="Example",edition="",season="",episode="",evidence="")
    result = projects.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again","other":"Wait"}'))
    ws = projects.workspaces[result["workspace"]]
    server = SimpleNamespace(model_setup=SimpleNamespace(read_only=False),device=False,
                             retiring=Event(),workspaces=projects.workspaces)
    handler = SimpleNamespace(server=server,json=lambda data,status=200:(data,status))
    assert not job.accept(ws.root,{"line":"Nochmal","other":"Warte"},author="webui")["rejected"]
    data = dict(action="speech_preview",id="line",text="Nochmal",backend="cpu",revision=job.export_revision(ws.root))
    calls = []
    def render(setup,text,*,backend):
        calls.append((text,backend))
        import base64, io
        source = io.BytesIO()
        with wave.open(source, "wb") as stream:
            stream.setparams((1,2,44100,0,"NONE","NONE"))
            stream.writeframes(bytes(8192))
        return dict(audio=base64.b64encode(source.getvalue()).decode(),backend=backend,
                    engine="drama3-lowmem",variant="q4",model_sha256="a"*64,rate=44100,frame_budget=172)
    monkeypatch.setattr(runtime,"render_selected",render)
    for wrong in (dict(text="Changed"),dict(id="other"),dict(revision="old")):
        assert text_editor.handle(handler,ws,{**data,**wrong})[1] == 409
    server.device = True
    assert text_editor.handle(handler,ws,data)[1] == 403
    server.device = False
    assert not calls
    reply, status = text_editor.handle(handler,ws,data)
    assert status == 200
    import base64
    from said.core.wav_mark import read_wav
    from said.voice_finish import origin
    raw = base64.b64decode(reply["audio"])
    assert origin(raw)==("ai",["fish-drama3-native"])
    assert hashlib.sha256(raw).hexdigest()==reply["audio_sha256"]
    settings = read_wav(raw)["settings"]
    assert settings["model_sha256"]=="a"*64
    assert "Nochmal" not in json.dumps(settings)
    assert calls == [("Nochmal","cpu")]
    assert data["revision"] == job.export_revision(ws.root)
    def delayed(*args,**kwargs):
        assert not job.accept(ws.root,{"line":"Noch einmal"},author="webui")["rejected"]
        return render(*args,**kwargs)
    monkeypatch.setattr(runtime,"render_selected",delayed)
    assert text_editor.handle(handler,ws,data) == ({"error":"stale"},409)
    assert len(calls) == 2


def test_line_budget_and_role_separation():
    plan = runtime.compile_line("Hands off, Alex!", 2, direction="quiet ending")
    assert plan == {"frames":43, "spoken":"Hands off, Alex!", "direction":"quiet ending"}
    for text in ("", "[speaker] example", "--model", "<role>", "a"*401):
        with pytest.raises(ValueError):
            runtime.compile_line(text, 2)


def test_alignment_and_unvoiced():
    def row(f0):
        return {"start_s":0.0, "duration_s":0.2, "f0_hz":f0, "clear":1}
    out = meaning_anchors.targets({"0":[1], "1":[0]}, [row(100), row(150)], [row(120), row(None)])
    assert out[0]["shift_st"] == pytest.approx(3.86, abs=.01)
    assert out[1]["shift_st"] == 0
    assert len(meaning_anchors.word_offsets(out)) == 1
    group = {"median_hz":100, "level_db":-20}
    same = {**group, "groups":[group]}
    assert prosody_transfer.plan(same, same)[0]["shift_st"] == 0


def test_source_and_patch_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SOURCE",tmp_path)
    (tmp_path/"line.cpp.patch").write_text("new\n", encoding="utf-8")
    sha = lambda data: hashlib.sha256(data).hexdigest()
    pin = [sha(b"one\nold\n"), sha(b"one\nnew\n"), [[1,2,4]]]
    assert sources.restore("line.cpp",b"one\r\nold\r\n",pin) == b"one\nnew\n"
    with pytest.raises(ValueError,match="upstream_file_changed"):
        sources.restore("line.cpp",b"wrong",pin)
    (tmp_path/"line.cpp.patch").write_bytes(b"bad\n")
    with pytest.raises(ValueError,match="native_patch_changed"):
        sources.restore("line.cpp",b"one\nold\n",pin)


def test_untrusted_archive(tmp_path, monkeypatch):
    archive = tmp_path/"source"
    archive.write_bytes(b"invalid")
    monkeypatch.setenv("SAID_DRAMA_SOURCE_ARCHIVE",str(archive))
    with pytest.raises(ValueError,match="upstream_hash_mismatch"):
        sources.archive(tmp_path)


@pytest.mark.parametrize("variant",tuple(ready.DRAMA_VARIANTS))
def test_variant_bound_to_bytes(tmp_path, monkeypatch, variant):
    data = b"GGUF" + variant.encode()
    model = tmp_path / "renamed.gguf"
    model.write_bytes(data)
    artifact = ready.Artifact("demo.gguf",len(data),hashlib.sha256(data).hexdigest(),"")
    monkeypatch.setattr(runtime,"DRAMA_VARIANTS",{variant:artifact})
    monkeypatch.setattr(ready,"DRAMA_VARIANTS",{variant:artifact})
    provider = ready.AlphaModelReadiness(tmp_path,None,None,installed_model=model)
    provider.prepare_standard()
    assert provider.checked_model() == model
    assert runtime.identify(model) == (variant,artifact)
    model.write_bytes(b"?"*len(data))
    with pytest.raises(ValueError,match="drama_model_pin_mismatch"):
        runtime.identify(model)


def test_preview_checks_output_and_uses_selected_model(tmp_path, monkeypatch):
    model = tmp_path/"test.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(runtime,"identify",lambda f: ("q3",ready.DRAMA_VARIANTS["q3"]))
    monkeypatch.setattr(runtime,"ensure_runtime",lambda root,backend: root/"engine")
    def run(cmd, **kwargs):
        assert cmd[cmd.index("--model")+1] == str(model)
        assert cmd[cmd.index("--max-tokens")+1] == "43"
        if "--voice-ref" in cmd:
            assert cmd[cmd.index("--text-chunk-size")+1] == "128"
            assert cmd[cmd.index("--text-chunk-mode")+1] == "endline"
            assert cmd[cmd.index("--text")+1].endswith("[language: de] [audio tokens: 26]")
        else:
            assert "--text-chunk-mode" not in cmd
        with wave.open(cmd[cmd.index("--out")+1],"wb") as w:
            w.setparams((1,2,44100,0,"NONE",""))
            w.writeframes(b"\0\1"*2048)
        report = {"schema":"drama3_generation_v1","data":{"frames":1,"failed_chunks":0,"reached_limit":False}}
        return subprocess.CompletedProcess(cmd,0,b"custom_schema_output="+json.dumps(report).encode())
    monkeypatch.setattr(runtime.subprocess,"run",run)
    result = runtime.render(model,"Hello",seconds=2,root=tmp_path)
    assert result["samples"] == 2048 and result["variant"] == "q3" and result["review_required"]
    import base64
    reference = dict(scene=True,words="Hello",pcm=base64.b64encode(b"\1\0"*16000).decode())
    reference["target_locale"] = "de"
    monkeypatch.setattr(runtime,"scene_direction",lambda ref,line:(line,{"window_ms":1000,"delivery":"unmeasured"}))
    assert runtime.render(model,"Hallo",seconds=2,root=tmp_path,reference=reference)["frames"] == 1
    assert not list(tmp_path.glob("voice-*"))


@pytest.mark.parametrize("variant", ("q4-speech", "q5", "q6", "q8", "f16"))
def test_integrated_codec_uses_the_selected_gguf(tmp_path, monkeypatch, variant):
    monkeypatch.setenv("SAID_DRAMA_SPEECH_ENGINE", "speech.cpp")
    if variant == "q4-speech":
        monkeypatch.setenv("SAID_DRAMA_Q4_SPEECH_ENGINE", "speech.cpp")
    from said.native import speech_codec
    model = tmp_path / "selected.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(runtime,"identify",lambda f: (variant,ready.DRAMA_VARIANTS[variant]))
    monkeypatch.setattr(runtime,"ensure_runtime",lambda *a: pytest.fail("wrong engine"))
    monkeypatch.setattr(speech_codec,"runtime",lambda root,backend,work: work/"speech")
    def run(cmd, **kwargs):
        assert cmd[1:3] == ["tts", str(model)]
        assert cmd[cmd.index("--voice")+1] == "none"
        assert float(cmd[cmd.index("--max-seconds")+1]) == pytest.approx(43*2048/44100)
        with wave.open(cmd[cmd.index("-o")+1],"wb") as w:
            w.setparams((1,2,44100,0,"NONE",""))
            w.writeframes(b"\0\1"*2048)
        return subprocess.CompletedProcess(cmd,3,b"")
    monkeypatch.setattr(runtime.subprocess,"run",run)
    result = runtime.render(model,"Hello",seconds=2,root=tmp_path)
    assert result["samples"] == 2048 and result["variant"] == variant and result["reached_limit"]
    assert result["engine"] == "speech.cpp" and result["review_required"]
    assert not list(tmp_path.glob("voice-*"))


def test_no_implicit_gpu_backend_replacement(tmp_path):
    from said.native import speech_codec
    with pytest.raises(ValueError,match="unsupported_speech_backend"):
        speech_codec.runtime(tmp_path,"cuda",tmp_path)


@pytest.mark.parametrize("state", ["check_stale", "check_mismatch", "installing", "check_failed"])
def test_invalid_selection_blocks_previous_model(tmp_path, state):
    from said.core.model_setup import ModelSetup
    setup = ModelSetup(tmp_path / "setup.json")
    setup.drama_install = {"state":state}
    class Previous:
        def checked_model(self):
            pytest.fail("stale selection fell back to the previous model")
    setup.provider = Previous()
    with pytest.raises(ValueError,match="model_not_ready"):
        runtime.render_selected(setup, "Hello")


def test_selected_model_cannot_switch_to_another_valid_variant(tmp_path, monkeypatch):
    model = tmp_path / "test.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(runtime,"identify",lambda f: ("q3",ready.DRAMA_VARIANTS["q3"]))
    with pytest.raises(ValueError,match="drama_model_pin_mismatch"):
        runtime.render(model, "Hello", root=tmp_path, expected_sha256=ready.DRAMA_VARIANTS["q2"].sha256)

def _local_file(path, speech=False):
    import struct
    def number(n):
        return struct.pack("<Q", n)
    def string(s):
        return number(len(s)) + s.encode()
    names = (["token_embd", "ad.codebook_embd", "codec.dec.out_conv.weight"] if speech else
             ["model_weights/model.language_model.embed_tokens.weight",
              "model_weights/audio_decoder.codebook_embeddings.weight",
              "codec_weights/decoder.model.0.conv.weight"])
    blob = b"GGUF" + struct.pack("<IQQ", 3, 3, 2)
    for k, v in [("general.architecture", "drama3" if speech else "audiocpp"),
                 ("audiocpp.model_spec.family", "fish_drama3")]:
        blob += string(k) + struct.pack("<I", 8) + string(v)
    for i, name in enumerate(names):
        blob += string(name) + struct.pack("<IQIQ", 1, 8, 0, i * 32)
    path.write_bytes(blob + bytes(-len(blob) % 32 + 96))


@pytest.mark.parametrize("speech", [True, False])
def test_local_layout_ignores_filename(tmp_path, speech, monkeypatch):
    path = tmp_path / ("native.gguf" if speech else "Drama-35B-A3B-v3-test.gguf")
    _local_file(path, speech)
    key, item = runtime.identify(path)
    assert key == ("local-speech.cpp" if speech else "local-drama3-lowmem")
    stamp = ready._identity(path)
    verified = (path, stamp, item.sha256)
    monkeypatch.setattr(runtime, "hash_file", lambda p: pytest.fail("duplicate hash"))
    assert runtime.identify(path, _verified=verified) == (key, item)
    blob = path.read_bytes()
    for bad in (blob[:-96], blob[:48], blob.replace(b"GGUF", b"FAKE"), blob[:24]+bytes([255])*8+blob[32:]):
        path.write_bytes(bad)
        with pytest.raises(ValueError, match="unknown_drama_model"):
            runtime.identify(path, _verified=verified)



def test_voice_reference_is_bounded_local_pcm(tmp_path):
    import base64
    pcm = b"\x01\x00" * 16000
    payload = dict(words="Hello", pcm=base64.b64encode(pcm).decode())
    assert runtime.reference_args(None, tmp_path) == []
    args = runtime.reference_args(payload, tmp_path)
    assert args == ["--voice-ref", str(tmp_path / "reference.wav"), "--reference-text", "Hello"]
    with wave.open(args[1]) as f:
        assert (f.getframerate(), f.getnchannels(), f.readframes(16000)) == (16000, 1, pcm)
    for change in ({"pcm":"!"}, {"words":"--bad"}, {"words":""}, {"path":"unsafe"},
                   {"pcm":"A"*220004}, {"pcm":"A"*48000}):
        with pytest.raises(ValueError, match="invalid_reference"):
            runtime.reference_args(payload | change, tmp_path)


def test_registered_game_art_does_not_follow_renamed_work(tmp_path, monkeypatch):
    from said.ui.workspaces import Workspace, bible
    start = dict(medium="game", work="Test", edition="First", game="demo")
    ws = Workspace(tmp_path, start=start, steam_app_id="123")
    monkeypatch.setenv("SAID_STEAM_LIBRARYCACHE", str(tmp_path))
    monkeypatch.setattr(bible, "_current", lambda root: None)
    assert ws.metadata()["steam_app_id"] == "123"
    monkeypatch.setattr(bible, "_current", lambda root: {"content":{"production":{"work":"Other"}}})
    assert "steam_app_id" not in ws.metadata()


def test_direction_keeps_unrelated_reference_plain():
    assert runtime.scene_direction({"scene":False}, "Stay here") == ("Stay here", {})


def test_direction_requires_active_ending(monkeypatch):
    import base64
    np = pytest.importorskip("numpy")
    pytest.importorskip("parselmouth")
    from said.native import prosody_transfer as pt
    data = {"active":np.ones(200,bool),"level":np.zeros(200),"st":np.zeros(200)}
    monkeypatch.setattr(pt,"tracks",lambda *a: data)
    ref = {"scene":True,"pcm":base64.b64encode(bytes(64000))}
    line = "Bleib bitte hier!"
    assert runtime.scene_direction(ref,line)[0] == line
    data["st"][140:] = np.nan
    result, plan = runtime.scene_direction(ref,line)
    assert result == "Bleib bitte <whisper>hier!</whisper>"
    assert plan["window_ms"] == 2000
    data["active"][145:] = False
    assert runtime.scene_direction(ref,line)[0] == line


def test_scene_selects_complete_take_before_short_fragment():
    row = dict(samples=44100, rate=44100, render_seconds=2, window_ms=1000, reached_limit=True)
    other = dict(row, samples=43000, reached_limit=False)
    result = runtime.select_scene([row,other])
    assert result["samples"] == 43000 and result["attempts"] == 2
    assert row["samples"] == 44100


def test_scene_transfer_uses_confirmed_phrase_only(monkeypatch):
    import base64
    np = pytest.importorskip("numpy")
    pytest.importorskip("parselmouth")
    from said.native import prosody_transfer as pt
    data = {"active":np.ones(200,bool),"level":np.zeros(200),"st":np.zeros(200)}
    data["st"][140:] = np.nan
    monkeypatch.setattr(pt,"tracks",lambda *a: data)
    ref = {"scene":True,"pcm":base64.b64encode(bytes(64000)), "words":"The night is cold",
           "anchor":["cold","sehr kalt"]}
    text = "Es ist sehr kalt!"
    spoken,plan = runtime.scene_direction(ref,text)
    assert plan["anchor_used"] and spoken == "Es ist <whisper>sehr kalt!</whisper>"
    assert runtime.scene_direction(ref, "Sehr kalt ist es hier")[1]["delivery"] == "ambiguous"


def test_scene_duration_keeps_dry_audio():
    import base64, io, math, struct
    pytest.importorskip("parselmouth")
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,44100,0,"NONE","NONE"))
        stream.writeframes(b"".join(struct.pack("<h",int(9000*math.sin(i/50))) for i in range(48510)))
    row = dict(audio=base64.b64encode(out.getvalue()).decode(), samples=48510, rate=44100,
               window_ms=1000, reached_limit=False, render_seconds=2)
    result = runtime.select_scene([row])
    assert result["dry_audio"] == row["audio"]
    with wave.open(io.BytesIO(base64.b64decode(result["audio"]))) as stream:
        assert stream.getnframes() == 44100
    assert "tempo" not in runtime.select_scene([dict(row, window_ms=500)])


def test_heavy_fit_never_automatic(tmp_path):
    import base64, io, math, struct
    pytest.importorskip("parselmouth")
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,44100,0,"NONE","NONE"))
        stream.writeframes(b"".join(struct.pack("<h",int(9000*math.sin(i/50))) for i in range(66150)))
    row = dict(audio=base64.b64encode(out.getvalue()).decode(), samples=66150, rate=44100,
               window_ms=1000, reached_limit=False, render_seconds=2)
    assert "tempo" not in runtime.select_scene([row])
    guided = runtime.select_scene([row], {"scene": True})
    assert "tempo" not in guided and guided["samples"] == 66150
    assert guided["audio"] == row["audio"]
    assert "tempo" not in runtime.select_scene([dict(row,reached_limit=True)], {"scene":True})


def test_whisper_selection_penalizes_voiced_ending():
    row = dict(rate=44100, samples=44100, window_ms=1000, reached_limit=False, render_seconds=2)
    result = runtime.select_scene([dict(row,ending_distance=.8),dict(row,samples=42000,ending_distance=.1)])
    assert result["samples"] == 42000


def test_delivery_breaks_close_ties_only_when_both_measured():
    row = dict(rate=44100, samples=44100, window_ms=1000, reached_limit=False, render_seconds=2)
    flat = dict(row, delivery_distance=dict(pitch_rms_st=5,level_rms_db=10))
    close = dict(row, samples=43700,delivery_distance=dict(pitch_rms_st=.1,level_rms_db=.1))
    assert runtime.select_scene([flat,close])["samples"] == 43700
    assert runtime.select_scene([row,close])["samples"] == 44100
    assert runtime.select_scene([flat,dict(close,reached_limit=True)])["samples"]==44100


def test_verify_an_unseen_ending_and_reject_mismatch():
    class Model:
        def translate(self, texts, **kwargs):
            table = {"lighthouse":"Leuchtturm", "Leuchtturm":"lighthouse"}
            return {t:table.get(t,"?") for t in texts}
    verify=meaning_anchors.verified_ending
    assert verify("See the lighthouse!", "Siehst du den Leuchtturm?", Model(), "eng_Latn")==["lighthouse","Leuchtturm"]
    assert verify("See the lighthouse!", "Siehst du das Boot?", Model(), "eng_Latn") is None
    assert verify("Lighthouse, lighthouse!", "Da ist der Leuchtturm!", Model(), "eng_Latn") is None


def test_spoken_comparison_requires_both_meanings():
    source = "Worse than my abuela, and she has cataracts."
    draft = "Schlimmer als meine Oma und sie hat Katarakt."
    assert meaning_anchors.spoken_german(source,draft) == "Schlimmer als Oma mit grauem Star."
    for other in (source.replace("has","never had"), source.replace("she","he"),
                  source.replace("cataracts","high blood pressure")):
        assert meaning_anchors.spoken_german(other,draft) == draft


@pytest.mark.parametrize("direction",runtime.DIRECTIONS)
def test_delivery_keeps_original_speech_window(direction,monkeypatch):
    import base64
    import sys
    pytest.importorskip("numpy")
    # Timing is available even without optional pitch tracking.
    monkeypatch.setitem(sys.modules,"parselmouth",None)
    pcm = b"\x10\x04"*16000 + bytes(16000)
    ref = dict(scene=True,direction=direction,pcm=base64.b64encode(pcm),window_ms=1500)
    spoken,plan = runtime.scene_direction(ref,"Das Tor ist zu.")
    assert plan["slot_ms"]==1500 and plan["window_ms"]==1100
    assert plan["delivery"]==("unmeasured" if direction=="auto" else direction)
    assert "Das Tor ist zu." in spoken
    assert runtime.scene_direction(dict(ref,window_ms=900),"Test")[1]["window_ms"]==900
    short = dict(ref,pcm=base64.b64encode(pcm[:33600]),window_ms=1050)
    assert runtime.scene_direction(short,"Test")[1]["window_ms"]==1050


def test_speech_tail_preserves_whisper_and_short_pauses():
    pytest.importorskip("numpy")
    raw = b"\x10\x04"*16000 + bytes(8000) + b"\x30\0"*1600
    assert runtime.speech_end(raw+bytes(9600),16000) == len(raw)//2+1600
    assert runtime.speech_end(raw+bytes(1600),16000) == len(raw)//2+800
    assert runtime.speech_end(bytes(32000),16000) == 16000


def test_remove_only_quiet_excess_preserves_original():
    import base64, io
    pytest.importorskip("numpy")
    speech = b"\x34\x12"*8000
    source = speech+bytes(3200)+speech
    donor = speech+bytes(12800)+speech
    out = io.BytesIO()
    with wave.open(out,"wb") as w:
        w.setparams((1,2,16000,0,"NONE","NONE"))
        w.writeframes(donor)
    row = dict(rate=16000,samples=len(donor)//2,window_ms=1120,reached_limit=False,
               audio=base64.b64encode(out.getvalue()).decode())
    result=runtime._fit_quiet(row,{"pcm":base64.b64encode(source)})
    assert result["dry_audio"] == row["audio"]
    with wave.open(io.BytesIO(base64.b64decode(result["audio"]))) as w:
        assert w.readframes(w.getnframes()) == speech+bytes(3840)+speech


def test_long_reference_only_for_scene(tmp_path):
    import base64
    payload = dict(words="Audio",pcm=base64.b64encode(b"\1\0"*160000).decode())
    with pytest.raises(ValueError):
        runtime.reference_args(payload,tmp_path)
    assert runtime.reference_args(dict(payload,scene=True),tmp_path)[0]=="--voice-ref"


def test_glossary_requires_unique_matching_endings():
    from said.native.meaning_anchors import ending_pair
    assert ending_pair("It's very cold.", "Es ist sehr kalt!") == ["very cold", "sehr kalt"]
    assert ending_pair("Very cold!", "Die Kälte") is None
    assert ending_pair("A heart attack", "Ein Herzinfarkt") == ["heart attack", "Herzinfarkt"]
    assert ending_pair("A heart attack", "Ein Herzinfarkt gestern") is None
    assert ending_pair("Very cold, very cold", "Sehr kalt!") is None


def test_game_batch_without_video(tmp_path, monkeypatch):
    import base64
    import io
    import os
    import threading
    import wave
    from pathlib import Path
    if os.name!="nt" or not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
                              for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if k in os.environ):
        pytest.skip("Edge unavailable")
    pw = pytest.importorskip("playwright.sync_api")
    from said.ui.server import make_server
    from said.ui.project_create import BrowserProjects
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(b"\x01\x00"*16000)
    wav = out.getvalue()
    calls = []
    def reply(route):
        data = route.request.post_data_json
        assert data["backend"]=="vulkan"
        assert data["reference"]["scene"]
        calls.append(data["text"])
        route.fulfill(json=dict(audio=base64.b64encode(wav).decode(),samples=16000,rate=16000,window_ms=1000))
    def session(route):
        response = route.fetch()
        route.fulfill(response=response,json={**response.json(),"model_setup":True})
    with make_server({},0) as server,pw.sync_playwright() as driver:
        server.browser_projects=BrowserProjects(tmp_path,server.workspaces,server.games)
        browser=driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="de-DE",viewport={"width":390,"height":844})
            page.set_default_timeout(6000)
            page.add_init_script("window.showDirectoryPicker=()=>navigator.storage.getDirectory()")
            page.route("**/api/session",session)
            page.route("**/api/drama-preview",reply)
            page.goto(server.url+"/?boot="+server.boot+"#/projects")
            page.locator(".start-types button[value=game]").click()
            panel=page.locator(".game-voice-batch")
            panel.locator(":scope > summary").click()
            assert not page.locator(".browser-start button[type=submit]").first.is_visible()
            panel.locator("input").first.set_input_files([dict(name=n,mimeType="audio/wav",buffer=wav)
                                                         for n in ("A.wav","B.wav")])
            for name in ("A.wav","B.wav"):
                data = "Datei\tOriginal\tZiel\nA.wav\tHello\tHallo\n"+name+"\tYes\tJa"
                panel.locator("input[type=file]").last.set_input_files(dict(name="x.tsv",mimeType="text/plain",buffer=data.encode()))
                panel.get_by_role("combobox",name="Ger\u00e4t",exact=True).select_option("vulkan")
                panel.get_by_role("button",name="Pr\u00fcfen und Ausgabeordner w\u00e4hlen",exact=True).click()
                if name=="A.wav":
                    pw.expect(panel.locator("[role=status]")).to_contain_text("Zeile 3")
                    assert not calls
            pw.expect(panel.locator("[role=status]")).to_contain_text("SAID-")
            assert calls==["Hallo","Ja"]
            assert page.evaluate("async()=>{let a=[];for await(let d of (await navigator.storage.getDirectory()).values())for await(let f of d.values())a.push(f.name);return a.sort()}")==["A.wav","B.wav"]
        finally:
            browser.close()
            server.shutdown()
            worker.join(8)

