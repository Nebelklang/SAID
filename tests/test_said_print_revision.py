"""A lettering trial must leave the saved page intact, even on failure."""
import io
import json
import pytest


def test_preview_only_replaces_one_region(tmp_path,monkeypatch):
    Image = pytest.importorskip("PIL.Image")
    from said.ui import print_workspace as ui
    from said.ui.project_create import BrowserProjects
    projects = BrowserProjects(tmp_path,{},None)
    def action(op, **data):
        return ui.action(projects,{"action":op,**data},binary=True)
    file = io.BytesIO()
    Image.new("RGB",(300,200),"white").save(file,format="PNG")
    doc = ui.action(projects,{"action":"import","name":"test.png","medium":"manga"},raw_input=file.getvalue())
    row = dict(x=10,y=10,w=250,h=50,ink="#000000",paper="#ffffff",flow="ltr",source="Wind",
               target="WOOOSH",tracking=12,turns=[1,2,3,4,5,6])
    regions = [row,dict(row,y=90)]
    key = doc["id"]
    saved = action("save",id=key,version=doc["version"],cursor=0,bible="",direction="rtl",edits={"0":regions})
    ref = dict(id=key,page=0,version=saved["version"])
    trial = dict(index=0,target="WUSCH",drop=["turns"])
    seen = []
    def observe(raw,edits,**kw):
        seen.extend(edits)
        return raw
    monkeypatch.setattr(ui.studio,"render",observe)
    action("preview",**ref,trial=trial)
    assert seen[1]==row | {"y":90}
    assert seen[0]=={k:v for k,v in dict(row,target="WUSCH").items() if k!="turns"}
    for change in ({"drop":[]},{"drop":["font"]},{"index":-1},{"target":" "}):
        with pytest.raises(ValueError):
            action("preview",**ref,trial=trial | change)
    with pytest.raises(ui.Conflict):
        action("preview",**(ref | {"version":1}),trial=trial)
    restored = action("open",id=key)
    assert restored["version"]==ref["version"]
    assert restored["edits"]["0"]==regions

    traced = dict(x=10,y=10,w=250,h=50,ink="#000000",paper="#ffffff",flow="ltr",
                  source="WOOOSH",target="WUSCH",background="solid",trace="contour-2")
    regions = [traced, regions[1]]
    saved = action("save",id=key,version=restored["version"],cursor=0,bible="",direction="rtl",
                   edits={"0":regions})
    ref["version"] = saved["version"]
    seen.clear()
    trial = dict(index=0,target="WUSCH-WUSCH",drop=["trace"])
    action("preview",**ref,trial=trial)
    assert seen[0]["target"] == "WUSCH-WUSCH" and "trace" not in seen[0]
    assert seen[1] == regions[1]
    with pytest.raises(ValueError):
        action("preview",**ref,trial=trial | {"drop":["inset"]})
    assert action("open",id=key)["edits"]["0"] == regions


@pytest.mark.parametrize("scenario", ["trial", "reload", "epub", "quota"])
def test_trial_survives_region_change_and_warns_on_export(tmp_path, monkeypatch, scenario):
    import os
    import threading
    from pathlib import Path
    if os.name != "nt":
        pytest.skip("Edge regression test")
    pw = pytest.importorskip("playwright.sync_api")
    Image = pytest.importorskip("PIL.Image")
    if not any((Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe").is_file()
               for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if key in os.environ):
        pytest.skip("Edge unavailable")
    from said.ui import print_workspace as ui
    from said.ui.project_create import BrowserProjects
    from said.ui.server import make_server
    monkeypatch.setenv("SAID_DATA_DIR", str(tmp_path))
    with make_server({}, 0) as server, pw.sync_playwright() as driver:
        projects = server.browser_projects = BrowserProjects(tmp_path, server.workspaces, server.games)
        file = io.BytesIO()
        Image.new("RGB", (300, 200), "white").save(file, format="PNG")
        key = ui.action(projects, {"action":"import", "name":"demo.png", "medium":"manga"},
                        raw_input=file.getvalue())["id"]
        if scenario == "epub":
            import zipfile
            book = io.BytesIO()
            with zipfile.ZipFile(book,"w") as archive:
                archive.writestr("mimetype","application/epub+zip")
                archive.writestr("META-INF/container.xml",'<container><rootfile full-path="main.opf"/></container>')
                archive.writestr("main.opf",'<package><manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>'
                                 '<item id="p" href="art.png" media-type="image/png"/></manifest><spine><itemref idref="a"/></spine></package>')
                archive.writestr("a.xhtml",'<html><body><p>Wind</p><img src="art.png"/></body></html>')
                archive.writestr("art.png",file.getvalue())
            parent = ui.action(projects,dict(action="import",name="demo.epub",medium="book"),raw_input=book.getvalue())
            key = ui.action(projects,dict(action="illustration",id=parent["id"],version=parent["version"],path="art.png"))["id"]
        row = dict(x=10,y=10,w=250,h=50,ink="#000000",paper="#ffffff",flow="ltr",source="Wind",target="WOOOSH")
        regions = [row, dict(row,y=90)]
        doc = ui.action(projects, dict(action="open",id=key))
        ui.action(projects, dict(action="save",id=key,version=doc["version"],cursor=0,
                                  bible="",direction="rtl",edits={"0":regions}))
        browser = driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page = browser.new_page(locale="de-DE",viewport={"width":390,"height":850})
            page.set_default_timeout(7000)
            page.goto(server.url + "/?boot=" + server.boot)
            page.evaluate("id=>location.hash='#/print/'+id",key)
            studio = page.locator(".print-studio")
            if scenario == "reload":
                editor = studio.get_by_label("Zieltext", exact=True)
                studio.get_by_role("heading",name="demo.png",exact=True).wait_for()
                studio.get_by_label("Lokale Datei").set_input_files(
                    {"name":"story.txt","mimeType":"text/plain","buffer":b"Hello"})
                studio.get_by_role("button",name="Importieren",exact=True).click()
                studio.get_by_role("heading",name="story.txt",exact=True).wait_for()
                editor.fill("Erster Entwurf")
                address = page.url.split("#")[-1]
                assert address.startswith("/print/") and address != "/print/" + key
                studio.get_by_role("link",name="Zur Bibliothek").click()
                pw.expect(studio).to_have_count(0)
                page.go_back()
                pw.expect(editor).to_have_value("Erster Entwurf")
                editor.fill("Neuere Fassung")
                pw.expect(studio.locator(".print-status")).to_contain_text("Gespeichert")
                page.reload()
                pw.expect(editor).to_have_value("Neuere Fassung")
                studio.get_by_label("Entwurf", exact=True).select_option(key)
                studio.get_by_role("button",name="Öffnen",exact=True).click()
                studio.get_by_role("heading",name="demo.png",exact=True).wait_for()
                assert page.url.endswith("#/print/" + key)
                region = studio.get_by_role("combobox",name="Bereich",exact=True)
                region.select_option("1")
                page.reload()
                studio.get_by_role("heading",name="demo.png",exact=True).wait_for()
                pw.expect(region).to_have_value("1")
                latest = ui.action(projects, dict(action="open",id=key))
                ui.action(projects, dict(action="save",id=key,version=latest["version"],cursor=0,
                                         bible="",direction="rtl",edits={"0":regions[::-1]}))
                page.reload()
                pw.expect(region).to_have_value("0")
                return
            pick = studio.get_by_role("combobox",name="Bereich",exact=True)
            trial = studio.locator(".print-revise")
            trial.locator("summary").click()
            trial.locator("textarea").fill("WUSCH")
            if scenario == "quota":
                page.evaluate("""() => {
                  const set = Storage.prototype.setItem;
                  Storage.prototype.setItem = function(k,v) {
                    if (k.startsWith('said-print-trials-v1:')) throw new DOMException('Full','QuotaExceededError');
                    return set.call(this,k,v);
                  };
                }""")
                trial.locator("textarea").fill("KRACH")
                pending = studio.locator(".pending-trials")
                pw.expect(pending).to_contain_text("KRACH")
                pw.expect(pending).to_contain_text("Proben sichern")
                pw.expect(pending.get_by_role("alert")).to_be_visible()
                with page.expect_download() as downloaded:
                    studio.get_by_text("Proben sichern",exact=True).click()
                assert json.loads(downloaded.value.path().read_bytes())["entries"][0]["text"]=="KRACH"
                page.once("dialog",lambda d:d.accept())
                page.reload()
                pw.expect(pending).to_contain_text("WUSCH")
                pw.expect(pending).to_contain_text("ältere Sicherung")
                pw.expect(trial.locator("textarea")).not_to_have_value("WUSCH")
                return
            if scenario == "epub":
                alerts = []
                downloads = []
                page.on("download",lambda d:downloads.append(d))
                def cancel(label):
                    page.once("dialog",lambda d:(alerts.append(d.message),d.dismiss()))
                    studio.get_by_role("button",name=label,exact=True).click()
                    assert alerts and "Proben" in alerts.pop()
                studio.get_by_role("button", name="Vorschau", exact=True).click()
                studio.get_by_label("Vorschauebene", exact=True).select_option("lettering")
                cancel("Ebene als PNG")
                cancel("Ins Buch übernehmen")
                assert not ui.action(projects,dict(action="open",id=parent["id"])).get("replacements")
                studio.get_by_role("button",name="Zurück zum Buch",exact=True).click()
                studio.get_by_role("heading",name="demo.epub",exact=True).wait_for()
                cancel("EPUB exportieren")
                page.once("dialog",lambda d:d.accept())
                page.reload()
                cancel("EPUB exportieren")
                assert not downloads
                page.once("dialog",lambda d:d.accept())
                with page.expect_download() as downloaded:
                    studio.get_by_role("button",name="EPUB exportieren",exact=True).click()
                with zipfile.ZipFile(downloaded.value.path()) as result:
                    assert result.read("art.png")==file.getvalue()
                studio.get_by_text("Buchbilder bearbeiten (1)",exact=True).click()
                studio.get_by_role("button",name="Bildentwurf öffnen",exact=True).click()
                pw.expect(trial.locator("textarea")).to_have_value("WUSCH")
                return
            title = studio.get_by_label("Neue Titelzeile",exact=True)
            protect = studio.get_by_label("Originalwort schützen",exact=True)
            title_bar = studio.get_by_text("Buchstaben oder Wörter ändern",exact=True)
            title_bar.click()
            title.fill("NEUER TITEL")
            protect.select_option("Wind")
            pick.select_option("1")
            trial.locator("summary").click()
            trial.locator("textarea").fill("ZISCH")
            pick.select_option("0")
            pw.expect(trial.locator("textarea")).to_have_value("WUSCH")
            with page.expect_download() as downloaded:
                studio.get_by_text("Proben sichern",exact=True).click()
            backup = downloaded.value.path().read_bytes()
            assert len(backup)<4096 and len(json.loads(backup)["entries"])==3
            page.once("dialog",lambda d:d.accept())
            page.reload()
            title_bar.click()
            pw.expect(title).to_have_value("NEUER TITEL")
            pw.expect(protect).to_have_value("Wind")
            studio.locator(".pending-trials .print-bar").filter(has_text="NEUER TITEL").get_by_text("Probe verwerfen").click()
            if not trial.locator("textarea").is_visible():
                trial.locator("summary").click()
            pw.expect(trial.locator("textarea")).to_have_value("WUSCH")
            notices = []
            page.once("dialog",lambda d:(notices.append(d.message),d.dismiss()))
            studio.get_by_role("button",name="Exportieren",exact=True).click()
            assert len(notices)==1 and "Proben" in notices[0]
            trial.get_by_text("Verwerfen",exact=True).click()
            studio.locator(".pending-trials button").first.click()
            pw.expect(trial.locator("textarea")).to_have_value("ZISCH")
            trial.get_by_text("Verwerfen",exact=True).click()
            pw.expect(studio.locator(".pending-trials")).to_be_hidden()
            current = ui.action(projects, dict(action="open",id=key))
            assert current["edits"]["0"] == regions
            def restore(data):
                with page.expect_file_chooser() as picker:
                    studio.get_by_text("Proben laden",exact=True).click()
                picker.value.set_files(dict(name="draft.json",mimeType="application/json",buffer=data))
            restore(json.dumps(dict(json.loads(backup),id="other")).encode())
            pw.expect(studio.locator(".print-status")).to_contain_text("dieses Projekts")
            pw.expect(studio.locator(".pending-trials")).to_be_hidden()
            restore(backup)
            discard = studio.get_by_text("Probe verwerfen",exact=True)
            pw.expect(discard).to_have_count(3)
            restore(backup)
            pw.expect(studio.locator(".print-status")).to_contain_text("offenen Proben")
            pw.expect(discard).to_have_count(3)
            for _ in range(3):
                discard.first.click()
            assert ui.action(projects,dict(action="open",id=key))["edits"]["0"] == regions
            pick.select_option("0")
            trial.locator("summary").click()
            trial.locator("textarea").fill("Probe A")
            newer = [dict(row,target="Anderer Text"),regions[1]]
            ui.action(projects, dict(action="save",id=key,version=current["version"],cursor=0,
                                      bible="",direction="rtl",edits={"0":newer}))
            studio.get_by_role("button",name="Öffnen",exact=True).click()
            pending = studio.locator(".pending-trials")
            pw.expect(pending).to_contain_text("Bereich geändert")
            pw.expect(pending).to_contain_text("Probe A")
            pw.expect(trial.locator("textarea")).to_have_value("Anderer Text")
            pending.get_by_text("Probe verwerfen").click()
            pw.expect(pending).to_be_hidden()
            studio.get_by_text("Eigenen Effekttext ausprobieren",exact=True).click()
            first = studio.get_by_label("Eigener Effekttext",exact=True)
            tail = studio.get_by_label("Eigener zweiter Teil",exact=True)
            partner = studio.get_by_label("Zweiter Bereich für eigenen Text",exact=True)
            first.fill("KLICK")
            partner.select_option("1")
            tail.fill("KLACK")
            pick.select_option("1")
            pick.select_option("0")
            pw.expect(first).to_have_value("KLICK")
            pw.expect(tail).to_have_value("KLACK")
            pw.expect(partner).to_have_value("1")
            pending.get_by_text("Probe verwerfen").click()
            pw.expect(pending).to_be_hidden()
        finally:
            browser.close()
            server.shutdown()
            worker.join(timeout=5)


def test_distant_effects_are_cropped_in_input_order(tmp_path, monkeypatch):
    from base64 import b64decode
    Image = pytest.importorskip("PIL.Image")
    from said.ui import print_workspace as ui
    from said.ui.project_create import BrowserProjects
    projects = BrowserProjects(tmp_path, {}, None)
    file = io.BytesIO()
    image = Image.new("RGB", (1920,1080), "white")
    image.paste("red",(1500,900,1650,960))
    image.paste("blue",(10,10,160,70))
    image.save(file,format="PNG")
    doc = ui.action(projects, {"action":"import","name":"example.png","medium":"manga"},
                    raw_input=file.getvalue())
    row = dict(x=10,y=10,w=150,h=60,ink="#000000",paper="#ffffff",flow="ltr",source="",target="")
    regions = [row,dict(row,x=1500,y=900)]
    key = doc["id"]
    saved = ui.action(projects,dict(action="save",id=key,version=doc["version"],cursor=0,
                                    bible="",direction="rtl",edits={"0":regions}))
    proof = ui.action(projects,dict(action="compare_effects",id=key,version=saved["version"],
                                    index=1,second=0,custom=["KLICK","KLACK"]))
    assert proof["compact"] and proof["choices"][0]["targets"] == ["KLICK","KLACK"]
    with Image.open(io.BytesIO(b64decode(proof["original"]))) as crop:
        assert crop.width*crop.height<=250000
        assert crop.getpixel((0,0))[:3] == (255,0,0)
        assert crop.getpixel((crop.width-1,crop.height-1))[:3] == (0,0,255)
    assert ui.action(projects,dict(action="open",id=key))["edits"]["0"] == regions


def test_local_source_style(monkeypatch):
    Image = pytest.importorskip("PIL.Image")
    Draw = pytest.importorskip("PIL.ImageDraw")
    pytest.importorskip("cv2")
    from said.game import print_bubbles as bubbles
    from said.game.print_lettering import source_style

    page = Image.new("RGB", (240, 100), "white")
    pen = Draw.Draw(page)
    for x in range(10, 104, 12):
        pen.line((x, 12, x, 86), fill="black", width=3)
        pen.line((120+x, 12, 120+x, 86), fill="black", width=1 if x < 50 else 3)
    raw = io.BytesIO()
    page.save(raw, "PNG")
    monkeypatch.setattr(bubbles, "vertical_bubbles", lambda *args: [])
    rows = [bubbles._group(x, 0, 120, 100, "かな", .91) for x in (0,120)]
    result = dict(groups=rows, singles=[], suggestions=[])
    bubbles.specialize(raw.getvalue(), result, None, "manga", "ltr")
    assert [r["font"] for r in rows] == ["comic", "serif"]
    assert source_style(page, "#ffffff", "Sans") == "auto"
    assert source_style(page, "#112233", "かな") == "auto"
    assert source_style(page.crop((0,0,8,8)), "#ffffff", "かな") == "auto"


def test_changed_span_preserves_anchors_and_punctuation():
    from said.game.print_changes import _replacement_span

    assert _replacement_span("POOF!", "PAF!") == (1, 3, "A")
    assert _replacement_span("PAF!", "POOF!") == (1, 2, "OO")
    for target in ("PAF", "PUFF!", "BOOM!", "PF!", "PAFFFFF!"):
        assert _replacement_span("POOF!", target) is None


def test_ink_placement_preserves_mask_and_improves_overlap():
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    pytest.importorskip("cv2")
    from said.game.print_lettering import _cover_removed

    patch = Image.new("RGB", (120, 80), "white")
    alpha = Image.new("L", (40, 20), 255)
    removed = np.zeros((80,120), bool)
    removed[30:50, 45:85] = True
    protected = np.zeros_like(removed)
    protected[:,84:] = True
    layers, dx, dy = _cover_removed(
        [("Ink", "#000000", alpha)], protected, removed, 0, 0, patch
    )
    ink = np.asarray(layers[0][2]) > 0
    h, w = ink.shape
    x, y = (120-w)//2 + dx, (80-h)//2 + dy
    assert not (protected[y:y+h, x:x+w] & ink).any()
    assert (removed[y:y+h, x:x+w] & ink).sum() > 35*20


@pytest.mark.parametrize("direction,expected", [("rtl", ["right","left"]), ("ltr", ["left","right"])])
def test_context_across_pages(direction, expected):
    from said.text.print_translation import suggest, review_batch
    def line(text, x=10, speaker="A", target=""):
        return dict(x=x, y=15, w=60, h=20, flow="ltr", source=text, target=target, speaker=speaker)
    doc = dict(cursor=1, pages=["a","b","c","d"], lines=[], direction=direction,
               edits={"0":[line("Where?",target="Wo?")],
                      "1":[line("left"),line("right",150),dict(line("Where?"),y=80)],
                      "2":[line("Where?",speaker="B",target="Wohin?")],
                      "3":[line("outside")]})
    first = suggest(doc,None,"en",index=2)
    assert first["role_wording"] == "Wo?"
    assert [r["source"] for r in first["reading_context"]] == ["Where?",*expected,"Where?","Where?"]
    assert doc["edits"]["1"][2]["target"] == ""
    doc["edits"]["2"][0]["speaker"] = "A"
    assert "role_wording" not in suggest(doc,None,"en",index=2)
    doc["pending"] = {"2": True}
    doc["edits"]["1"][2]["speaker"] = ""
    result = suggest(doc,None,"en",index=2)
    assert "role_wording" not in result
    assert {r["page"] for r in result["reading_context"]} == {1,2}
    assert review_batch(doc,None,"en")["proposals"][2]["reading_context"] == result["reading_context"]
