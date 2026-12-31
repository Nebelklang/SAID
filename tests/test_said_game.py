"""Structural templates are safe declarations, not installed-build evidence."""
import copy
import json
import io
import wave
import struct
import zlib
import zipfile

import pytest

from said.game import profiles


def test_local_translation_download_uses_renderer_pins(tmp_path, monkeypatch):
    from said.core.texture_models import texture_presets
    from said.core.model_readiness import texture_folder
    from said.text.print_translation import MODEL_KEY, REVISION, WEIGHTS
    from said.ui import print_workspace
    pin, = (item for item in texture_presets() if item["id"] == MODEL_KEY)
    assert texture_folder(pin).endswith(REVISION[:12])
    assert len(pin["files"]) == len(WEIGHTS)
    assert {f["filename"]:(f["size"],f["sha256"]) for f in pin["files"]} == WEIGHTS
    for f in pin["files"]:
        assert f["url"] == f"https://huggingface.co/{pin['repository']}/resolve/{REVISION}/{f['filename']}"
    monkeypatch.setenv("SAID_PRINT_NLLB",str(tmp_path))
    (tmp_path/"model.bin").write_bytes(b"partial")
    assert print_workspace._translation_path() is None


def test_game_folder_filter_reaches_files_beyond_first_page(tmp_path,monkeypatch):
    from said.ui import disc_session, project_external
    for i in range(513):
        (tmp_path/f"line{i:03}.srt").write_bytes(b"1\n00:00:00,000 --> 00:00:02,000\nHello\n")
    session = disc_session.DiscSession(None,tmp_path/"output")
    session.picker = True
    monkeypatch.setattr(disc_session,"choose",lambda _:str(tmp_path))
    revision = session.action({"pick":"game"})["revision"]
    session.action({"groups":["text"],"revision":revision})
    imports = project_external.ExternalImports()
    def scan(offset=0,query=""):
        return imports.action(dict(action="game_captions",revision=revision,offset=offset,query=query),
                              disc_session=session)
    first, last = scan(), scan(512)
    assert first["total"]==last["total"]==513
    assert len(first["items"])==512 and last["items"][0]["name"]=="line512.srt"
    assert scan(query="LINE512")["total"]==1
    assert not scan(query="missing")["items"]
    with pytest.raises(ValueError):
        scan(-512)


def test_game_caption_import_is_bound_to_verified_text(tmp_path, monkeypatch):
    from said.ui import disc_session, project_external
    game = tmp_path / "Game"
    game.mkdir()
    original = b"1\n00:00:00,625 --> 00:00:02,000\nHello\n\n2\n00:00:01,925 --> 00:00:03,101\nHere!\n"
    for name in ("scene.en.srt", "scene.de.srt"):
        (game / name).write_bytes(original)
    (game / "scene.en.wav").write_bytes(b"not audio")
    (game / "aaa.json").write_bytes(b"{}")
    (game / "save.dfvc.json").write_bytes(b"{}")
    (game / "menus.csv").write_bytes(b"id,source,notes\na,Hello," + b"x"*67000 + b"\nb,Again," + b"x"*67000)
    (game / "dialog.gxt").write_bytes(b"binary")
    session = disc_session.DiscSession(None, tmp_path / "output")
    session.picker = True
    monkeypatch.setattr(disc_session, "choose", lambda _: str(game))
    revision = session.action({"pick":"game"})["revision"]
    imports = project_external.ExternalImports()
    request = {"action":"game_captions", "revision":revision}
    with pytest.raises(ValueError):
        imports.action(request, disc_session=session)
    text_request = dict(request, action="game_text")
    with pytest.raises(ValueError):
        imports.action(text_request, disc_session=session)
    result = session.action({"groups":["text"], "revision":revision})
    assert result["captions"] == result["game_text"] == 2
    table = imports.action(text_request, disc_session=session)
    assert [row["name"] for row in table["items"]] == ["menus.csv", "aaa.json"]
    assert imports.action(dict(action="preview", scan=table["scan"], source=table["items"][0]["id"],
                               media="", reference=""))["count"] == 2
    with pytest.raises(ValueError):
        imports.action({**request,"revision":"stale"}, disc_session=session)
    scan = imports.action(request, disc_session=session)
    assert [row["name"] for row in scan["items"]] == ["scene.de.srt", "scene.en.srt"]
    preview = imports.action(dict(action="preview", scan=scan["scan"], source=scan["items"][1]["id"],
                                  media="", reference=""))
    assert preview["count"] == 2
    (game / "scene.en.srt").write_bytes(original.replace(b"Here!", b"Gone!"))
    with pytest.raises(ValueError):
        imports.prepare(preview["ticket"])
    with pytest.raises(ValueError):
        imports.action(request, disc_session=session)


@pytest.mark.parametrize("menus", [False, True])
def test_game_folder_browser(tmp_path, monkeypatch, menus):
    """Run on Windows with Edge and Playwright. Only the OS chooser is replaced."""
    import os
    import threading
    from pathlib import Path
    if os.name != "nt":
        pytest.skip("Windows game picker")
    pw = pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if key in os.environ):
        pytest.skip("Edge unavailable")
    from said.ui import disc_session
    from said.ui.project_create import BrowserProjects
    from said.ui.server import make_server
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SAID_DATA_DIR", str(data))
    game = tmp_path / "Game"
    game.mkdir()
    source = game / "dialogue.srt"
    original = b"1\n00:00:00,000 --> 00:00:02,000\nHello\n"
    if menus:
        source = game / "menus.en.csv"
        original = b"id,source\nintro,Hello\n"
        (game / "unrelated.srt").write_bytes(b"invalid")
    source.write_bytes(original)
    from types import SimpleNamespace
    answers = iter((str(game), ""))
    monkeypatch.setattr(disc_session, "_choose_game", lambda: next(answers))
    setup = SimpleNamespace(needs_input=False,read_only=False) if menus else None
    with make_server({}, 0, model_setup=setup) as server, pw.sync_playwright() as driver:
        server.browser_projects = BrowserProjects(data, server.workspaces, server.games)
        server.disc = server.browser_projects.disc = disc_session.DiscSession(None, data / "imports")
        browser = driver.chromium.launch(channel="msedge", headless=True,args=["--disable-gpu","--mute-audio"])
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            context = browser.new_context(locale="de-DE",viewport={"width":390, "height":844})
            page = context.new_page()
            page.goto(server.url + "/?boot=" + server.boot+("#/library" if menus else "#/projects"))
            if menus:
                audio=page.locator(".quick-audio")
                pw.expect(audio).to_be_enabled(timeout=15000)
                audio.evaluate("""panel=>{
                    const files=Array.from({length:1200},(_,i)=>new File(["x"],"pack"+i+".pak"));
                    const event=new Event("drop",{bubbles:true,cancelable:true});
                    Object.defineProperty(event,"dataTransfer",{value:{items:[],files}});
                    panel.dispatchEvent(event);
                }""")
                pw.expect(audio.locator("output")).to_contain_text("0 von 1200")
                assert len(audio.locator("output").inner_text())<180
                skipped=audio.locator("details:visible").filter(has_text="Nicht importiert")
                pw.expect(skipped.locator("li")).to_have_count(0)
                skipped.locator("summary").press("Enter")
                pw.expect(skipped.locator("li").last).to_have_text("pack1199.pak")
                skipped.locator("summary").press("Enter")
                inspect=audio.get_by_role("button",name="Spielordner prüfen")
                pw.expect(inspect).to_be_visible()
                inspect.press("Enter")
                pw.expect(page.locator(".disc-import .disc-source button")).to_be_focused()
                assert page.url.endswith("#/projects")
            else:
                page.locator(".start-types button[value=game]").click(timeout=8000)
            quick = page.locator(".game-quick")
            for key in ("dub", "sync", "captions", "text"):
                choice = quick.locator(f"button[value={key}]")
                choice.click(timeout=4000)
                pw.expect(choice).to_have_attribute("aria-pressed", "true")
                if key in ("text","captions"):
                    pw.expect(page.locator(".start-models")).to_be_hidden()
                    pw.expect(page.locator(".local-take-open").first).to_be_hidden()
            page.locator("button[value=film]").first.click()
            pw.expect(quick).to_be_hidden()
            page.locator("button[value=game]").first.click()
            pw.expect(quick.locator("button[value=text]")).to_have_attribute("aria-pressed", "true")
            quick.locator("button[value=menus]" if menus else "button[value=captions]").click()
            pw.expect(quick).to_contain_text("kein Sprachmodell" if menus else "Vorhandene Untertitel")
            manual = page.get_by_text("Mit eigenem Text starten", exact=True)
            manual.click(timeout=4000)
            page.locator("textarea:visible").last.fill("Eigener Entwurf")
            manual.click(timeout=4000)
            panel = page.locator(".disc-import")
            pick = panel.locator(".disc-source button")
            pick.click()
            # Import runs asynchronously after the folder selection is acknowledged.
            with page.expect_response("**/api/project-external") as preview:
                panel.get_by_role("button", name="Auswahl im Ordner nutzen").click(timeout=5000)
                pw.expect(panel).to_contain_text("Ordner direkt genutzt")
            assert preview.value.ok
            external = page.locator(".external-import")
            pw.expect(external).to_contain_text("Hello")
            pw.expect(page.locator(".start-steps")).to_contain_text("Vorschau prüfen")
            page.set_viewport_size({"width":1280, "height":900})
            with page.expect_response("**/api/disc") as response:
                pick.click()
            assert response.value.json()["cancelled"]
            pw.expect(panel.get_by_role("checkbox", name="Mit neuem Projekt verknüpfen")).to_be_checked()
            panel.locator(".folder-text" if menus else ".folder-captions").click()
            external = page.locator(".external-import")
            pw.expect(external).to_contain_text("Hello")
            opposite = quick.locator("button[value=captions]" if menus else "button[value=menus]")
            opposite.click()
            external.locator(".external-apply").click(timeout=5000)
            conflict = page.locator(".source-mismatch")
            pw.expect(conflict).to_be_visible()
            pw.expect(panel.get_by_role("checkbox", name="Mit neuem Projekt verknüpfen")).to_be_checked()
            conflict.get_by_role("button").first.click()
            external.locator(".external-apply").click(timeout=5000)
            pw.expect(panel.get_by_role("checkbox", name="Mit neuem Projekt verknüpfen")).not_to_be_checked()
            pw.expect(external).to_contain_text(source.name)
            assert "Eigener Entwurf" in page.locator("textarea").evaluate_all("els=>els.map(e=>e.value)")
            from said.ui import print_workspace
            from types import SimpleNamespace
            entered, resume = threading.Event(), threading.Event()

            def delayed_translation(projects, data, compute):
                entered.set()
                if not resume.wait(12):
                    raise TimeoutError
                answer = "- Hallo! - Wer ist da?" if menus else "Hallo"
                return compute(SimpleNamespace(translate=lambda values, **kw: {v:answer for v in values}))

            monkeypatch.setattr(print_workspace, "_translation_path", lambda: "fixture")
            monkeypatch.setattr(print_workspace, "_local_translation", delayed_translation)
            for name, value in (("source","en"), ("target","de"), ("work","Example")):
                page.locator(f"[name={name}]").first.fill(value, timeout=5000)
            opposite.click()
            submit = page.locator("form:has([name=medium]) button[type=submit]").last
            submit.click(timeout=5000)
            pw.expect(conflict).to_be_visible()
            pw.expect(external).to_contain_text(source.name)
            conflict.get_by_role("button").first.click()
            submit.click(timeout=5000)
            editor = page.locator(".text-editor")
            editor.locator(":scope > summary").click(timeout=6000)
            batch = editor.locator(".subtitle-drafts")
            batch.locator("summary").click(timeout=5000)
            line = editor.locator("article").first
            line.locator("textarea").fill("Meine Sicherung")
            with page.expect_download() as downloaded:
                editor.locator(".save-drafts").click()
            data = json.loads(downloaded.value.path().read_bytes())
            other = context.new_page()
            other.goto(page.url)
            restored = other.locator(".text-editor")
            restored.locator(":scope > summary").click(timeout=6000)
            details = restored.locator(".draft-recovery")
            details.locator("summary").click()
            def upload(value):
                details.locator("input").set_input_files(dict(name="backup.json",mimeType="application/json",
                                                               buffer=json.dumps(value).encode()))
            upload(dict(data,source="other"))
            pw.expect(details).to_contain_text("anderes Projekt")
            upload([data])
            accept = details.get_by_text("Als Entwürfe laden",exact=True)
            pw.expect(accept).to_be_visible()
            field = restored.locator("article textarea").first
            field.fill("Nicht überschreiben")
            accept.press("Enter")
            pw.expect(details).to_contain_text("Stand geändert")
            pw.expect(field).to_have_value("Nicht überschreiben")
            field.fill("")
            upload(data)
            accept.press("Enter")
            pw.expect(field).to_have_value("Meine Sicherung")
            pw.expect(field).to_be_focused()
            other.evaluate("""()=>{
              const key=Object.keys(sessionStorage).find(k=>k.startsWith('said-dialogue-v2:'));
              const saved=JSON.parse(sessionStorage.getItem(key));
              saved.edits[0][1].source='Earlier wording';
              sessionStorage.setItem(key,JSON.stringify(saved));
            }""")
            def allow_reload(dialog):
                dialog.accept()
            other.on("dialog",allow_reload)
            other.reload()
            other.remove_listener("dialog",allow_reload)
            restored.locator(":scope > summary").click(timeout=6000)
            conflict = restored.locator(".draft-source-conflict")
            pw.expect(conflict).to_contain_text("Meine Sicherung")
            pw.expect(field).not_to_be_editable()
            other.once("dialog",lambda d:d.dismiss())
            conflict.get_by_role("button").click()
            pw.expect(conflict).to_contain_text("Earlier wording")
            other.once("dialog",lambda d:d.accept())
            conflict.get_by_role("button").click()
            pw.expect(field).to_be_editable()
            other.close()
            line.locator("textarea").fill("")
            try:
                batch.get_by_text("Fehlende Spieltexte übersetzen" if menus else "Fehlende Untertitel übersetzen", exact=True).click(timeout=5000)
                assert entered.wait(5)
                line.locator("textarea").fill("Mein Text")
                line.get_by_text("Entwurf zurücksetzen", exact=True).click()
            finally:
                resume.set()
            proposal = line.get_by_text("Vorschlag einsetzen")
            proposal.wait_for(timeout=5000)
            if menus:
                monkeypatch.setattr(print_workspace, "_translation_path", lambda: None)
                editor.locator("input[type=search]").first.press("Enter")
                pw.expect(editor.locator(".translation-setup")).to_be_visible()
                pw.expect(batch).to_be_hidden()
                pw.expect(proposal).to_be_visible()
                monkeypatch.setattr(print_workspace, "_translation_path", lambda: "fixture")
                editor.locator(".translation-setup button").click()
                pw.expect(batch).to_be_visible()
            pw.expect(line.locator(".draft-warning")).to_have_count(int(menus))
            page.once("dialog", lambda dialog: dialog.dismiss())
            proposal.click(timeout=5000)
            line.locator(".undo-draft").click(timeout=3000)
            pw.expect(line.locator("textarea")).to_have_value("Mein Text")
            line.get_by_text("Entwurf zurücksetzen", exact=True).click()
            page.once("dialog", lambda dialog: dialog.accept())
            proposal.click(timeout=5000)
            pw.expect(line.locator("textarea")).to_have_value("- Hallo! - Wer ist da?" if menus else "Hallo")
            if menus:
                other = context.new_page()
                other.set_default_timeout(6000)
                other.goto(page.url)
                tab = other.locator(".text-editor")
                tab.locator(":scope > summary").click()
                remote = tab.locator("article").first
                remote.locator("textarea").fill("Andere Fassung")
                line.locator("button.primary").click()
                line.get_by_text("Übersetzung speichern").wait_for(timeout=5000)
                remote.locator("button.primary").click()
                remote.get_by_text("Übersetzung speichern").click()
                remote.get_by_text("Im Projekt gespeichert.").wait_for()
                line.get_by_text("Übersetzung speichern").click(timeout=5000)
                line.get_by_text("Aktuelle Fassung vergleichen").click(timeout=5000)
                conflict = line.locator(".draft-conflict")
                pw.expect(conflict).to_contain_text("Andere Fassung")
                line.locator("textarea").fill("Korrigiert")
                pw.expect(line.locator("button.primary")).to_be_disabled()
                page.reload()
                editor.locator(":scope > summary").click(timeout=5000)
                pw.expect(conflict).to_be_visible()
                conflict.get_by_text("Gespeicherte Fassung verwenden").click()
                pw.expect(line.locator("textarea")).to_have_value("Andere Fassung")
                line.locator(".undo-draft").click()
                pw.expect(conflict).to_be_visible()
                pw.expect(line.locator("textarea")).to_have_value("Korrigiert")
                conflict.get_by_text("Mit meinem Entwurf weiterarbeiten").click()
                line.locator("button.primary").click()
                line.get_by_text("Änderung speichern").click(timeout=5000)
                line.get_by_text("Im Projekt gespeichert.").wait_for(timeout=5000)
                other.reload()
                tab.locator(":scope > summary").click()
                pw.expect(remote.locator("textarea")).to_have_value("Korrigiert")
            assert source.read_bytes() == original
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)


def test_game_picker_accepts_folder_string_and_preserves_previous_selection(tmp_path, monkeypatch):
    from said.ui import disc_session
    folder = tmp_path / "Game"
    folder.mkdir()
    source = folder / "dialogue.srt"
    source.write_bytes(b"1\n00:00:00,000 --> 00:00:02,000\nHello\n")
    session = disc_session.DiscSession(None, tmp_path / "output")
    session.picker = True
    monkeypatch.setattr(disc_session, "choose", lambda kind: str(folder))
    result = session.action({"pick": "game"})
    assert result["source_kind"] == "folder" and result["files"] == 1
    with pytest.raises(ValueError, match="disc_changed"):
        session.action({"pick": "image"})
    monkeypatch.setattr(disc_session, "choose", lambda kind: "")
    assert session.action({"pick": "game"}) == {"cancelled": True}
    assert session.describe()["revision"] == result["revision"]
    assert source.read_bytes().endswith(b"Hello\n")


def bsa_fixture(version, audio):
    compress = zlib.compress if version != 105 else __import__("lz4.frame", fromlist=["compress"]).compress
    embedded = version >= 104
    default = version == 105
    flags = 3 | (4 if default else 0) | (256 if embedded else 0)
    names = b"line.fuz\0" * 2
    table = 36 + (48 if default else 32)
    start = table + 2 * 19 + len(names)
    header = struct.pack("<4s8I", b"BSA\0", version, 36, flags, 2, 2, 4, len(names), 0)
    folders, blocks, payload = bytearray(), bytearray(), bytearray()
    for i, data in enumerate(audio):
        folder = bytes([97+i])
        folders.extend(struct.pack("<QIIQ" if default else "<QII", i, 1,
                                   *([0] if default else []), table + len(blocks) + len(names)))
        path = folder + b"\\line.fuz"
        prefix = bytes([len(path)]) + path if embedded else b""
        packed = struct.pack("<I", len(data)) + compress(data) if default != bool(i) else data
        size = len(prefix + packed) | (i << 30)
        blocks.extend(b"\x02" + folder + b"\0" + struct.pack("<QII", i, size, start + len(payload)))
        payload.extend(prefix + packed)
    return header + folders + blocks + names + payload, start


@pytest.mark.parametrize("raw_count", [0, 1, 4097])
def test_bsa_missing_decoder_does_not_consume_visible_slots(tmp_path, monkeypatch, raw_count):
    from said.ui import engine_preview

    checks = []
    def directory(path):
        yield 0, "image.dds", 100, ("BSA", 10, False, 105)
        for i in range(4096 + raw_count):
            yield i+1, f"line{i}.wav", 100, ("BSA", 10, False, 105 if i < 4096 else 0)

    monkeypatch.setattr(engine_preview, "_bsa", directory)
    monkeypatch.setattr(engine_preview, "available", lambda name: checks.append(name) or False)
    result = engine_preview.tracks(tmp_path / "test.bsa", {".wav"})
    assert result["missing_lz4"] == 4096
    assert len(result["tracks"]) == min(raw_count, 4096)
    assert result["capped"] == (raw_count > 4096)
    assert checks == ["lz4"]


@pytest.mark.parametrize("version", [103, 104, 105])
def test_bsa_voice_selection(tmp_path, version):
    from said.ui import engine_preview, sound_studio
    if version == 105:
        pytest.importorskip("lz4.frame")
    path = tmp_path / "voice.bsa"
    audio = [b"first", b"second"]
    raw, start = bsa_fixture(version, audio)
    path.write_bytes(raw)
    _, meta = sound_studio.probe(path)
    rows = meta["tracks"]
    assert [r["title"] for r in rows] == ["a/line.fuz", "b/line.fuz"]
    assert [engine_preview.read(path, r) for r in rows] == audio
    if version >= 104:
        path.write_bytes(raw[:start] + b"\xff" + raw[start+1:])
        with pytest.raises(ValueError):
            engine_preview.read(path, rows[0])
        assert engine_preview.read(path, rows[1]) == audio[1]
    with pytest.raises(ValueError):
        engine_preview._inflate_sound(zlib.compress(b"abc") + b"extra", 3)



@pytest.mark.parametrize("version", [1, 7, 8])
def test_ba2_selected_voice_only(tmp_path, version):
    from said.ui import engine_preview, sound_studio
    path = tmp_path / "voices.ba2"
    entries = [(b"unused.dds", b"surface"), (b"a/line.fuz", b"first"), (b"b/line.fuz", b"second")]
    records, payload, names = bytearray(), bytearray(), bytearray()
    start = 24 + 36 * len(entries)
    for i, (name, data) in enumerate(entries):
        packed = zlib.compress(data) if i == 2 else b""
        records.extend(struct.pack("<I4sIIQIII", 0, name[-3:], 0, 0, start + len(payload),
                                   len(packed), len(data), 0xBAADF00D))
        payload.extend(packed or data)
        names.extend(struct.pack("<H", len(name)) + name)
    header = struct.pack("<4sI4sIQ", b"BTDX", version, b"GNRL", len(entries), start + len(payload))
    raw = header + records + payload + names
    path.write_bytes(raw)
    _, meta = sound_studio.probe(path)
    rows = meta["tracks"]
    assert [(r["index"], r["title"]) for r in rows] == [(1, "a/line.fuz"), (2, "b/line.fuz")]
    assert [engine_preview.read(path, r) for r in rows] == [b"first", b"second"]
    with pytest.raises(ValueError):
        engine_preview.read(path, dict(rows[1], size=2))
    for bad in (raw[:-1], raw.replace(b"GNRL", b"DX10"), raw[:24]):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            sound_studio.probe(path)


@pytest.mark.parametrize("ext", [".fuz", ".xwm"])
@pytest.mark.parametrize("packed", [False, True])
def test_voice_preview_preserves_source(tmp_path, ext, packed):
    from said.ui import media_preview, sound_studio
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(range(256)) * 125)
    lip = b"RIFFignored"
    prefix = b"FUZE" + (1).to_bytes(4, "little") + len(lip).to_bytes(4, "little") + lip
    raw = (prefix if ext == ".fuz" else b"") + data.getvalue()
    path = tmp_path / ("voice.zip" if packed else "voice" + ext)
    if packed:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("voice/line" + ext, raw)
    else:
        path.write_bytes(raw)
    before = path.read_bytes()
    _, meta = sound_studio.probe(path)
    row = meta["tracks"][0]
    assert row["preview_only"]
    mime, preview = media_preview.play(path, row, 250, False)
    assert mime == "audio/wav"
    with wave.open(io.BytesIO(preview)) as output:
        assert output.readframes(16000) == data.getvalue()[44+8000:]
    assert path.read_bytes() == before
    for bad in (b"", prefix, prefix + data.getvalue()[:-1]):
        with pytest.raises(ValueError):
            media_preview._voice_payload(bad, ".fuz")


@pytest.mark.parametrize("name", ["synthetic-demo", "unreal-locres-template"])
def test_shipped_profiles_validate(name):
    result = profiles.validate(profiles.load(name))
    assert result["ok"], result
    assert result["deployment_supported"] is False


@pytest.mark.parametrize("change", [
    lambda p: p.update(unrecognized=True),
    lambda p: p["title"].update(text_payload="copied content"),
    lambda p: p["build_identity"].update(required_relative_paths=["../escape"]),
    lambda p: p["build_identity"].update(required_relative_paths=["/absolute"]),
    lambda p: p["build_identity"].update(structure_hashes=[{"kind": "tree", "value": None, "note": "unknown"}]),
    lambda p: p["engine"]["sdk_adapters"].update(text="unshipped.adapter"),
    lambda p: p.update(public_release_allowed=False),
    lambda p: p.update(release_status="unreleased_private"),
])
def test_mutations_block_profile(change):
    profile = profiles.load("synthetic-demo")
    change(profile)
    assert not profiles.validate(profile)["ok"]


@pytest.mark.parametrize("category", ["audio_voice", "video_with_audio", "lip_face_data", "subtitles"])
def test_unshipped_processing_cannot_be_claimed(category):
    profile = profiles.load("synthetic-demo")
    profile["assets"][category]["supported"] = True
    assert not profiles.validate(profile)["ok"]


def test_measured_roundtrip_status_needs_evidence():
    profile = profiles.load("synthetic-demo")
    profile["roundtrip_status"]["text"]["R0_byte_identical"]["status"] = "verified"
    assert not profiles.validate(profile)["ok"]


def test_template_cannot_claim_verified_evidence():
    profile = profiles.load("unreal-locres-template")
    profile["assets"]["text"]["evidence"]["confidence"] = "verified_public_install"
    assert not profiles.validate(profile)["ok"]


@pytest.mark.parametrize("value", [None, [], "invalid", {}, {"build_identity": None}, {"assets": []}, {"engine": {"sdk_adapters": None}}])
def test_malformed_profiles_return_errors(value):
    assert not profiles.validate(value)["ok"]


@pytest.mark.parametrize("content", [
    "AES " + "key 0x" + "0123456789abcdef" * 2,
    "-----BEGIN " + "PRIVATE KEY----- ...",
    "-----BEGIN RSA " + "PRIVATE KEY----- ...",
    "s" + "k-" + "x" * 24,
    "g" + "hp_" + "x" * 24,
    "A" + "KIA" + "X" * 16,
    "api_" + "key='" + "x" * 24 + "'",
    "By" + "pass DRM checks before loading assets",
    "De" + "crypt the archive using the extracted key",
])
@pytest.mark.parametrize("location", ["summary", "mitigation", "title", "evidence", "list"])
def test_sensitive_content_in_allowed_strings_is_rejected(content, location):
    profile = profiles.load("synthetic-demo")
    if location in {"summary", "mitigation"}:
        profile["known_pitfalls"] = [{"id": "example", "severity": "low", "summary": "Check", "mitigation": "Review", "evidence": "Synthetic"}]
        profile["known_pitfalls"][0][location] = content
    elif location == "title":
        profile["title"]["display_name"] = content
    elif location == "evidence":
        profile["assets"]["text"]["evidence"]["source"] = content
    else:
        profile["build_identity"]["negative_guards"] = [content]
    result = profiles.validate(profile)
    assert not result["ok"]
    assert "profile: sensitive content is forbidden" in result["errors"]
    assert content not in str(result)


def test_fingerprints_and_document_only_encryption_notes_remain_valid():
    profile = profiles.load("synthetic-demo")
    profile["known_pitfalls"] = [{
        "id": "example", "severity": "low", "summary": "SHA256 " + "a" * 64,
        "mitigation": "Encrypted archives are unsupported; document encryption without bypass.", "evidence": "Synthetic"}]
    assert profiles.validate(profile)["ok"]


def test_key_with_format_hint_is_rejected_inside_structure_hash_note():
    profile = profiles.load("synthetic-demo")
    note = profile["build_identity"]["structure_hashes"][0]
    note["note"] = "Example AES key (hex): " + "0123456789abcdef" * 2
    result = profiles.validate(profile)
    assert result["errors"] == ["profile: sensitive content is forbidden"]
    assert not result["ok"]
    note["note"] = "Structure fingerprint (hex): " + "0123456789abcdef" * 4
    assert profiles.validate(profile)["ok"]


def test_single_game_not_steam_library(tmp_path, monkeypatch):
    from said.ui import disc_session

    steam = tmp_path / "Steam"
    common = steam / "steamapps" / "common"
    game = common / "Example Game"
    audio = game / "Content" / "Voices"
    audio.mkdir(parents=True)
    with wave.open(str(tmp_path / "line.wav"), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        stream.writeframes(bytes(320))
    sample = (tmp_path / "line.wav").read_bytes()
    for i in range(600):
        (audio / f"{i}.WAV").write_bytes(sample)
    session = disc_session.DiscSession(None, tmp_path / "output")
    session.picker = True
    (audio / "0.txt").write_text("Hello")
    (audio / "0.de.txt").write_text("Hallo")
    for folder in (game, common, common.parent, steam):
        monkeypatch.setattr(disc_session, "choose", lambda kind: str(folder))
        if folder == game:
            result = session.action({"pick": "game"})
            assert result["groups"][0]["id"] == "audio"
            assert result["groups"][0]["files"] == 600
            rev = result["revision"]
            page = session.action({"revision": rev, "voices": 0})
            assert page["total"] == 600 and len(page["rows"]) == 50
            first = page["rows"][0]
            assert (first["source"], first["target"]) == ("Hello", "Hallo")
            assert session.action({"revision": rev, "voice": first["id"]})["wav"]
            assert len(session.action({"revision": rev, "voices": 599})["rows"]) == 1
            change = dict(revision=rev, line=first["id"], source="Hello", target="Guten Tag",
                          version=0, prepare="")
            assert session.action(change)["version"] == 1
            reopened = disc_session.DiscSession(game, tmp_path / "output")
            reopened.picker = True
            rows = reopened.action({"revision": reopened.current.revision, "voices": 0})["rows"]
            assert rows[0]["target"] == "Guten Tag"
            import shutil
            moved = tmp_path / "Relocated"
            shutil.copytree(game, moved)
            def after_move():
                other = disc_session.DiscSession(moved, tmp_path / "output")
                other.picker = True
                return other.action({"revision":other.current.revision,"voices":0})["rows"][0]
            assert after_move()["target"] == "Guten Tag"
            recording = moved / "Content" / "Voices" / "0.WAV"
            recording.write_bytes(sample[:-1]+b"x")
            assert after_move()["target"] == "Hallo"
            with pytest.raises(ValueError, match="line_conflict"):
                session.action(change)
            for field, invalid in (("source", "a"*401), ("version", True), ("line", False), ("prepare", "bad")):
                with pytest.raises(ValueError, match="invalid_disc_groups"):
                    session.action({**change,field:invalid})
            assert session.action({**change,"version":1,"prepare":"en"})["target"] == "Guten Tag"
            assert session.action({"revision":rev,"voices":"release"}) == {"released":True}
            assert session._asr is None and session._print_translator == (None,None)
            with pytest.raises(ValueError):
                session.action({"revision":rev,"voices":"release"}, project=True)
            with pytest.raises(ValueError,match="disc_changed"):
                session.action({**change,"revision":"old","version":2})
            assert session.action({"revision":rev,"voices":0})["rows"][0]["version"] == 2
            for bad in ({"voices": -1}, {"voice": -1}, {"voices": True}, {"revision": "old", "voice": first["id"]}):
                with pytest.raises(ValueError):
                    session.action({"revision": rev, **bad})
        else:
            with pytest.raises(ValueError, match="steam_library"):
                session.action({"pick": "game"})
    selection = {"revision": result["revision"], "groups": ["audio"]}
    assert session.action(selection)["reused"]
    assert session.action(selection, project=True)["groups"] == ["audio"]
    assert len(list(audio.glob("*.WAV"))) == 600
    assert all(f.read_bytes() == sample for f in audio.glob("*.WAV"))
    assert (audio / "0.txt").read_text() == "Hello"
    assert (audio / "0.de.txt").read_text() == "Hallo"


@pytest.mark.parametrize("folder", ["Example Game", "../outside", r"..\outside", "missing", "C:outside", "CON"])
def test_steam_manifest(tmp_path, folder):
    from said.ui.disc_session import DiscSession

    apps = tmp_path / "steamapps"
    game = apps / "common" / "Example Game"
    game.mkdir(parents=True)
    (game / "voices.archive").write_bytes(b"fixture")
    manifest = apps / "appmanifest_123.acf"
    body = '"AppState"\n{\n"appid" "123"\n"installdir" "' + folder + '"\n"nested"\n{\n"installdir" "ignore"\n}\n}'
    manifest.write_text(body, encoding="utf-8-sig")
    session = DiscSession(None, tmp_path / "output")
    if folder == game.name:
        disc = session.open(manifest)
        assert disc.path == game and "archives" in disc.groups
    else:
        with pytest.raises(ValueError, match="steam_manifest"):
            session.open(manifest)
    for invalid in (body.replace('"123"', '"321"'), body[:-1], body[:-1] + '"installdir" "other"\n}'):
        manifest.write_text(invalid, encoding="utf8")
        with pytest.raises(ValueError, match="steam_manifest"):
            session.open(manifest)


def _restore_fixture(root):
    import struct
    target=root/"Remaster"
    donor=root/"Classic"
    def clip(base,name,frames,frequency):
        import math
        path=base/name
        path.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(path),"wb") as stream:
            stream.setparams((1,2,16000,0,"NONE","NONE"))
            stream.writeframes(b"".join(struct.pack("<h",round(10000*math.sin(2*math.pi*frequency*i/16000))) for i in range(frames)))
        return path
    for name in ("line","long","changed","missing"):
        clip(target,"Voices/English/Pilot/"+name+".wav",16000,300)
    clip(donor,"Pack/Voices/German/Pilot/line.wav",12000,550)
    clip(donor,"Pack/Voices/German/Pilot/long.wav",24000,600)
    clip(donor,"Pack/Voices/German/Pilot/changed.wav",13000,650)
    clip(donor,"Pack/Voices/German/Pilot/renamed.wav",13000,680)
    (target/"Voices/English/Pilot/changed.fr.txt").write_text("New line")
    (donor/"Pack/Voices/German/Pilot/changed.fr.txt").write_text("Old line")
    return target,donor


def test_restore_edition_does_not_cut_long_or_overwrite_sources(tmp_path,monkeypatch):
    from said.ui import disc_session
    import json
    from hashlib import sha256
    from pathlib import Path
    target,donor=_restore_fixture(tmp_path)
    output=tmp_path/"result"
    session=disc_session.DiscSession(target,output)
    session.picker=True
    monkeypatch.setattr(disc_session,"choose",lambda kind:str(donor))
    # The helper imports the chooser; bind its native dialog substitute too.
    from said.ui import edition_restore
    monkeypatch.setattr(edition_restore,"choose",lambda kind:str(donor))
    originals={p:sha256(p.read_bytes()).hexdigest() for root in (target,donor) for p in root.rglob("*") if p.is_file()}
    rev=session.current.revision
    result=session.action(dict(revision=rev,edition="pick"))
    assert result["total"]==4 and result["matched"]==2
    rows={Path(row["target"]).stem:row for row in result["rows"]}
    assert rows["changed"]["basis"]=="changed_text"
    assert rows["missing"]["basis"]=="missing"
    token=result["token"]
    def act(action,**data):
        return session.action(dict(revision=rev,edition=action,token=token,**data))
    assert act("listen",target=rows["line"]["id"])["wav"]
    result=act("find",query="renamed")
    assert len(result["rows"])==1
    old_token=token
    result=act("match",target=rows["missing"]["id"],donor=result["rows"][0]["id"],offset=0)
    with pytest.raises(ValueError,match="edition_changed"):
        act("export",targets="all",confirmed=True)
    token=result["token"]
    with pytest.raises(ValueError,match="edition_mapping"):
        act("export",targets="all",confirmed=False)
    result=act("export",targets="all",confirmed=True)
    assert (result["prepared"],result["review"],result["identical"])==(2,1,0)
    folder=output/"Edition-restorations"/result["folder"]
    with wave.open(str(folder/"Overlay/Voices/English/Pilot/line.wav"),"rb") as stream:
        raw=stream.readframes(stream.getnframes())
    with wave.open(str(donor/"Pack/Voices/German/Pilot/line.wav"),"rb") as stream:
        assert raw==stream.readframes(stream.getnframes())+bytes(8000)
    assert (folder/"Review/Voices/English/Pilot/long.wav").read_bytes()==(donor/"Pack/Voices/German/Pilot/long.wav").read_bytes()
    receipt=json.loads((folder/"edition.json").read_bytes())
    assert len(receipt["rows"])==3
    assert receipt["pending"]==[{"target":"Voices/English/Pilot/changed.wav","reason":"changed_text"}]
    assert (receipt["target_language"],receipt["donor_language"])==("en","de")
    assert {p:sha256(p.read_bytes()).hexdigest() for p in originals}==originals
    (donor/"Pack/Voices/German/Pilot/line.wav").write_bytes(b"changed")
    with pytest.raises(ValueError,match="disc_changed"):
        act("export",targets="all",confirmed=True)
    assert len(list((output/"Edition-restorations").iterdir()))==1


def test_restore_edition_browser(tmp_path, monkeypatch):
    """The normal game picker and HTTP workflow, without speech models."""
    import os
    import threading
    from hashlib import sha256
    from pathlib import Path
    if os.name != "nt":
        pytest.skip("Windows game picker")
    pw = pytest.importorskip("playwright.sync_api")
    if not any((Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if key in os.environ):
        pytest.skip("Edge unavailable")
    from said.ui import disc_session, edition_restore
    from said.ui.project_create import BrowserProjects
    from said.ui.server import make_server
    target, donor = _restore_fixture(tmp_path)
    import shutil
    english = donor / "Voices/English/Pilot"
    english.mkdir(parents=True)
    shutil.copyfile(target / "Voices/English/Pilot/line.wav", english / "line.wav")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SAID_DATA_DIR", str(data))
    monkeypatch.setattr(disc_session, "_choose_game", lambda: str(target))
    monkeypatch.setattr(edition_restore, "choose", lambda kind: str(donor))
    originals = {p: sha256(p.read_bytes()).hexdigest() for root in (target, donor)
                 for p in root.rglob("*") if p.is_file()}
    with make_server({}, 0) as server, pw.sync_playwright() as driver:
        server.browser_projects = BrowserProjects(data, server.workspaces, server.games)
        server.disc = server.browser_projects.disc = disc_session.DiscSession(None, data / "imports")
        browser = driver.chromium.launch(channel="msedge", headless=True,args=["--disable-gpu","--mute-audio"])
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            page = browser.new_page(locale="de-DE",viewport={"width":390, "height":844})
            page.goto(server.url + "/?boot=" + server.boot+"#/projects")
            page.locator(".start-types button[value=game]").click(timeout=10000)
            page.locator(".disc-import .disc-source button").click()
            panel = page.locator(".edition-restore")
            panel.locator("summary").first.click(timeout=10000)
            panel.get_by_role("button", name="Ältere Spielfassung auswählen").click()
            pw.expect(panel).to_contain_text("Wähle die Sprachordner für den Vergleich")
            panel.get_by_label("Sprache der alten Aufnahmen").select_option(value='"de"')
            pw.expect(panel).to_contain_text("2 / 4 Zuordnungen", timeout=10000)
            rows = panel.get_by_label("Dialog in der Zielfassung")
            rows.select_option(label="Voices/English/Pilot/line.wav")
            panel.get_by_role("button", name="Alte Stimme hören").click()
            player = panel.locator("audio")
            pw.expect(player).to_be_visible()
            page.wait_for_function("() => document.querySelector('.edition-restore audio').currentTime > 0")
            panel.get_by_role("button", name="Zielfassung hören").click()
            page.wait_for_function("() => document.querySelector('.edition-restore audio').duration === 1")
            rows.select_option(label="Voices/English/Pilot/missing.wav")
            panel.get_by_text("Aufnahme anders zuordnen", exact=True).click()
            panel.get_by_placeholder("Alte Aufnahme suchen").fill("renamed")
            panel.get_by_role("button", name="Suchen", exact=True).click()
            pw.expect(panel.get_by_label("Vorhandene Aufnahme")).to_contain_text("renamed.wav")
            panel.get_by_role("button", name="Aufnahme zuordnen").click()
            pw.expect(panel).to_contain_text("3 / 4 Zuordnungen")
            page.set_viewport_size({"width":1280, "height":900})
            page.on("dialog", lambda dialog: dialog.accept())
            panel.get_by_role("button", name="Alle zugeordneten Stimmen übernehmen").click()
            pw.expect(panel).to_contain_text("2 vorbereitet · 1 prüfen · 0 bereits identisch")
            pw.expect(panel.get_by_role("button", name="Ergebnisordner öffnen")).to_be_visible()
            assert len(list((data/"imports/Edition-restorations").glob("*/edition.json"))) == 1
            assert {p: sha256(p.read_bytes()).hexdigest() for p in originals} == originals
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=10)
