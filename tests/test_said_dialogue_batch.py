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
