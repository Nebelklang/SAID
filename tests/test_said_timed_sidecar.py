import json
import pytest
from said.text.timed_sidecar import render
from said.dialogue.subtitles import parse_cues
from said.ui import audiobook


def test_translator_cache_rechecks_replaced_model(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest
    from said.ui import print_workspace as ui
    from said.text import print_translation as mt

    root = tmp_path.resolve()
    name = "config.json"
    config = root / name
    config.write_bytes(b"ok")
    calls = []
    def load(path):
        calls.append(path)
        if config.read_bytes() != b"ok":
            raise mt.ModelFileError(name)
        return len(calls)

    monkeypatch.delenv("SAID_PRINT_NLLB", raising=False)
    monkeypatch.setattr(ui, "_translation_path", lambda: str(root))
    monkeypatch.setattr(mt, "WEIGHTS", {name:(2,"")})
    monkeypatch.setattr(mt, "CpuTranslator", load)
    projects = SimpleNamespace()
    def translate():
        return ui._local_translation(projects, {"noncommercial":True}, lambda model: model)
    assert translate() == translate() == 1
    replacement = root / "new"
    replacement.write_bytes(b"no")
    replacement.replace(config)
    with pytest.raises(ui.TranslationUnavailable) as failure:
        translate()
    assert failure.value.details == {"reason":"translation_file", "file":name}
    assert projects._print_translator == (None,None)
    config.write_bytes(b"ok")
    assert translate() == 3
    with pytest.raises(ui.TranslationUnavailable) as invalid:
        ui._local_translation(projects, {"noncommercial":True}, lambda _: int("invalid"))
    assert invalid.value.reason == "translation_unavailable"


def test_subtitle_issue_survives_reload_and_success_wins(tmp_path, monkeypatch):
    from said.ui import text_editor as editor
    from said.text import print_translation as mt

    monkeypatch.setattr(editor.job, "config", lambda root: {
        "source": {"sha256": "a" * 64}, "source_locale": "en", "target_locale": "de"})
    rows = [{"id": "cue", "source": "Good morning"}]
    root = tmp_path.resolve()
    def read():
        issues = {}
        return editor._suggestions(root, rows, issues=issues), issues

    editor._suggestions(root, rows, failures={"cue": "incomplete"})
    assert read() == ({}, {"cue": "incomplete"})
    with monkeypatch.context() as change:
        change.setattr(mt, "REVISION", "other")
        assert read() == ({}, {})
    with monkeypatch.context() as change:
        change.setattr(editor, "_DRAFT_CHECK", 2)
        assert read() == ({}, {})
    rows[0]["source"] = "Good evening"
    assert read() == ({}, {})
    rows[0]["source"] = "Good morning"
    editor._suggestions(root, rows, {"cue": "Guten Morgen"})
    editor._suggestions(root, rows, failures={"cue": "empty"})
    assert read() == ({"cue": "Guten Morgen"}, {})


def test_partial_subtitle_batch_preserves_alignment_and_strict_print_mode():
    from types import SimpleNamespace
    from said.text.print_translation import CpuTranslator

    cpu = CpuTranslator.__new__(CpuTranslator)
    cpu.tokenizer = SimpleNamespace(
        encode=lambda text, **kw: SimpleNamespace(tokens=text.split()),
        token_to_id=lambda token: token,
        decode=lambda ids, **kw: " ".join(ids),
    )
    calls = []

    def translate(encoded, **kwargs):
        calls.append(encoded)
        return [SimpleNamespace(hypotheses=[["deu_Latn", line[1]] if line[1] != "bad" else []])
                for line in encoded]

    cpu.model = SimpleNamespace(translate_batch=translate)
    long_line = " ".join(["go"] * 191)
    rejected = {}
    assert cpu.translate([long_line, "</s>"], rejected=rejected) == {}
    assert not calls
    assert cpu.translate(["one", long_line, "bad", "two", "one"], rejected=rejected) == {
        "one": "one", "two": "two"}
    assert rejected == {long_line: "too_long", "</s>": "reserved_tokens", "bad": "incomplete"}
    assert len(calls) == 1 and len(calls[0]) == 3
    with pytest.raises(ValueError, match="Invalid source tokens"):
        cpu.translate(["one", long_line])
    with pytest.raises(ValueError, match="Incomplete translation"):
        cpu.translate(["bad"])


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_sidecar_preserves_text_time_and_overlap(fmt):
    text = "Please get the lights, and I will open the door for you."
    rows = [{"start_ms":125, "end_ms":3100, "text":text},
            {"start_ms":3000, "end_ms":4050, "text":"A & B <C>"},
            {"start_ms":7200123, "end_ms":7202210, "text":"右へ進んでください。"}]
    data, checks = render(json.dumps(rows).encode(), fmt)
    result = parse_cues(data, "webvtt" if fmt=="vtt" else fmt)
    assert checks == {"wide":0, "fast":1, "overlap":1}
    assert result[0]["text"].count("\n") == 1
    for original, row in zip(rows,result,strict=True):
        assert original["text"] == row["text"].replace("\n"," ")
        assert (original["start_ms"],original["end_ms"]) == (row["start_ms"],row["end_ms"])


@pytest.mark.parametrize("start,end", [(12,12),(-1,15),(False,200),(2,1)])
def test_bad_intervals(start,end):
    with pytest.raises(ValueError):
        render(json.dumps([dict(start_ms=start,end_ms=end,text="Hi")]).encode(),"srt")


def test_silent_guard_does_not_authorize_seek(monkeypatch, tmp_path):
    from said.dialogue import readers
    silent = bytes(2*audiobook.RATE)
    def decode(args, limit, timeout):
        assert "-ss" not in args
        return silent + b"\x01\x00"
    monkeypatch.setattr(readers,"_bounded_output",decode)
    assert audiobook._decode(tmp_path/"example.mkv",1,"ffmpeg",240*audiobook.RATE,
                             audiobook._digest(silent)) == b"\x01\x00"


@pytest.mark.parametrize("medium", ["film", "episode", "game"])
def test_timed_video_script(tmp_path, monkeypatch, medium):
    from said.ui.project_create import BrowserProjects
    from said.ui.progress import media_subtitles
    from said.dialogue import readers
    from said.text import job
    path = tmp_path / "example.mp4"
    path.write_bytes(b"fixture")
    tracks = [{"type":"video","index":0,"format":None,"duration_ms":9000},
              {"type":"subtitle","index":1,"format":"srt","codec":"subrip"},
              {"type":"audio","index":2,"format":None}]
    monkeypatch.setattr(readers,"media_tracks",lambda *a,**kw:(tracks,[]))
    projects = BrowserProjects(tmp_path,{},None)
    projects.bind_media(path)
    selection = dict(medium=medium,game="",work="Example",edition="",season="",episode="",evidence="")
    plan = dict(goals=["voice","dub"],franchise="",series="")
    def create(**kw):
        return projects.create(dict(selection=selection,plan=plan,source="en",target="de",
            additional_targets=["fr","ja"],track=dict(revision=projects.media["revision"],**kw)))
    cue = dict(start_ms=1200,end_ms=4300,speaker="Ada",text="Here!")
    for bad in (dict(start_ms=True),dict(end_ms=9500),dict(end_ms=1100),dict(text=" "),dict(text="x"*401)):
        with pytest.raises(ValueError):
            create(index=0,script=[dict(cue,**bad)])
    assert not projects.workspaces
    create(index=0,script=[cue,dict(cue,start_ms=800,text="Where?")])
    assert sorted(job.config(w.root)["target_locale"] for w in projects.workspaces.values())==["de","fr","ja"]
    for ws in BrowserProjects(tmp_path,{},None).workspaces.values():
        raw, warnings = media_subtitles(ws,"srt")
        assert warnings["overlap"]==1 and raw.index(b"Where?")<raw.index(b"Here!")
        assert b"Ada" not in raw
    monkeypatch.setattr(readers,"embedded_cues",lambda *a,**kw:[dict(start_ms=0,end_ms=700,text="Intro")])
    result = create(index=1,script=[cue])
    ws = projects.workspaces[result["workspace"]]
    raw,_ = media_subtitles(ws,"vtt")
    assert b"Intro" in raw and b"Here!" in raw
    with pytest.raises(ValueError):
        create(index=2,script=[cue])
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        create(index=0,script=[cue])


@pytest.mark.parametrize("width,medium",[(390,"episode"),(1280,"film")])
def test_video_script_browser(tmp_path,monkeypatch,width,medium):
    import os
    import threading
    from pathlib import Path
    if os.name!="nt" or not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
                              for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if k in os.environ):
        pytest.skip("Edge unavailable")
    pw = pytest.importorskip("playwright.sync_api")
    from said.ui import disc_session
    from said.ui.server import make_server
    from said.ui.project_create import BrowserProjects
    from said.dialogue import readers
    from said.text import job
    path = tmp_path/"example.mp4"
    path.write_bytes(b"fixture")
    monkeypatch.setattr(disc_session,"choose",lambda kind:str(path))
    monkeypatch.setattr(readers,"media_tracks",lambda *a,**kw:([dict(index=0,type="video",format=None,duration_ms=6000)],[]))
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    with make_server({},0) as server,pw.sync_playwright() as driver:
        projects=server.browser_projects=BrowserProjects(tmp_path,server.workspaces,server.games)
        server.disc=projects.disc=disc_session.DiscSession(None,tmp_path/"imports")
        browser=driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="de-DE",viewport={"width":width,"height":900})
            page.set_default_timeout(10000)
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(server.url+"/?boot="+server.boot+"#/projects")
            choose=page.locator(".start-types button[value="+medium+"]")
            voice=page.locator(".video-quick [value=voice]")
            choose.click()
            voice.click()
            page.locator(".media-pick").click()
            panel=page.locator(".video-script")
            fields=panel.locator("input")
            for n,value in enumerate(["0:01","4,3","Lea","Where are you?"]):
                fields.nth(n).fill(value)
            page.locator(".video-quick [value=both]").click()
            pw.expect(fields.nth(3)).to_have_value("Where are you?")
            page.reload()
            choose.click()
            voice.click()
            pw.expect(fields.nth(3)).to_have_value("Where are you?")
            for name,value in [("work","Example"),("source","en"),("target","de"),("additional_targets","fr, ja")]:
                page.locator("[name="+name+"]").first.fill(value)
            submit=page.locator("form:has([name=medium]) button[type=submit]").last
            fields.nth(1).fill("12")
            submit.click()
            pw.expect(fields.nth(1)).to_be_focused()
            assert not projects.workspaces
            fields.nth(1).fill("4,3")
            submit.click()
            editor=page.locator(".text-editor")
            editor.locator(":scope > summary").click()
            line=editor.locator("article").first
            pw.expect(line.locator(".cue-interval")).to_contain_text("Lea · 0:01.000")
            line.locator("textarea").fill("Wo bist du?")
            line.locator("button.primary").first.click()
            line.get_by_text("Übersetzung speichern").click()
            line.get_by_text("Im Projekt gespeichert.").wait_for()
            page.reload()
            editor.wait_for()
            if not line.is_visible():
                editor.locator(":scope > summary").click()
            pw.expect(line.locator("textarea")).to_have_value("Wo bist du?")
            assert sorted(job.config(w.root)["target_locale"] for w in projects.workspaces.values())==["de","fr","ja"]
            assert not errors
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)


def test_inventory_excludes_cover_without_renumbering_tracks(tmp_path, monkeypatch):
    from said.dialogue import readers
    def probe(args, *rest):
        assert "stream_disposition=attached_pic" in args[args.index("-show_entries")+1]
        return json.dumps({"streams":[
            {"index":0,"codec_type":"video","disposition":{"attached_pic":1}},
            {"index":1,"codec_type":"audio"},
            {"index":2,"codec_type":"video","disposition":{"attached_pic":0}},
        ]}).encode()
    monkeypatch.setattr(readers,"_bounded_output",probe)
    tracks = readers.media_tracks(tmp_path/"example.mp4")
    assert [(r["index"],r["type"]) for r in tracks] == [(1,"audio"),(2,"video")]
