"""A lettering trial must leave the saved page intact, even on failure."""
import io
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
