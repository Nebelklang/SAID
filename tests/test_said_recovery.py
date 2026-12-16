"""Recovery contracts exercised with small isolated, synthetic projects."""
import hashlib
import io
import shutil
import zipfile

import pytest

from said.ui import updates, project_snapshots
from said.ui.project_create import BrowserProjects
from said.ui.project_locations import Locations


def package(files, payload):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        manifest = "".join(hashlib.sha256(data).hexdigest()+"  "+name+"\n" for name,data in files.items())
        archive.writestr("MANIFEST.sha256",manifest)
        for name,data in payload.items():
            archive.writestr(name,data)
    return stream.getvalue()


BASE = {"setup_said.py":b"", "src/said/__init__.py":b"",
        "pyproject.toml":b'[project]\nversion="1.2.3"',"old/test":b"original"}


def test_incremental_move_by_content(tmp_path):
    old,new = tmp_path/"old",tmp_path/"new"
    updates.unpack(package(BASE,BASE),old,"1.2.3")
    files = BASE.copy()
    files["new/location"] = files.pop("old/test")
    updates.unpack(package(files,{}),new,"1.2.3",old)
    assert not (new/"old").exists()
    (new/"new/location").write_bytes(b"edited")
    assert (old/"old/test").read_bytes()==b"original"
    with pytest.raises(ValueError):
        updates.verify(new)
    (old/"old/test").write_bytes(b"changed")
    with pytest.raises(ValueError):
        updates.unpack(package(files,{}),tmp_path/"retry","1.2.3",old)


@pytest.mark.parametrize("extra",["../other","setup_said.py","OLD/test","unlisted"])
def test_inventory_rejects_bad_archive(tmp_path,extra):
    with pytest.raises(ValueError):
        updates.unpack(package(BASE,{**BASE,extra:b"wrong"}),tmp_path/"bad","1.2.3")


def test_project_rename_preserves_id_and_history(tmp_path):
    p = BrowserProjects(tmp_path,{},None)
    selection = dict(medium="film",game="",work="Example",edition="",season="",episode="",evidence="")
    result = p.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again"}'))
    key = result["workspace"]
    folder = p.workspaces[key].root.parent
    p.locations.checkpoint()
    pin = project_snapshots.history(folder)[0]["pin"]
    moved = folder.rename(folder.parent/"Moved")
    assert BrowserProjects(tmp_path,{},None).workspaces[key].root.parent==moved
    assert project_snapshots.read_snapshot(moved,pin)["start.json"]
    p.locations.checkpoint()
    assert len(project_snapshots.history(moved))==1
    shutil.copytree(moved,moved.parent/"Copy")
    assert Locations.identity(moved) is None


def test_reconnect_only_missing_volume(tmp_path):
    loc = Locations(tmp_path/"projects")
    key = loc.pick(str(tmp_path))["selected"]
    root = loc.roots[key]
    copied = tmp_path/"duplicate"
    shutil.copytree(root,copied)
    with pytest.raises(ValueError):
        loc.pick(str(copied))
    moved = root.rename(tmp_path/"Moved")
    loc.offline.add(key)
    assert loc.pick(str(moved))["restart"]
    assert key not in loc.offline
    assert Locations(loc.base).checked(key)==moved


def test_full_disk_does_not_close_ui():
    from types import SimpleNamespace
    from said.ui.lifecycle import Lifecycle
    def fail():
        raise OSError("no space")
    server = SimpleNamespace(browser_projects=SimpleNamespace(locations=SimpleNamespace(checkpoint=fail)))
    owner = Lifecycle(server,None)
    assert owner.enter()
    with pytest.raises(OSError):
        owner.switch("rollback")
    owner.leave()
    assert owner.enter()
    owner.leave()


def test_original_must_match_by_content(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from said.ui import disc_session
    from said.dialogue import readers
    path = tmp_path/"moved.wav"
    pin = hashlib.sha256(b"original").hexdigest()
    ws = SimpleNamespace(read_only=False,media={"container_sha256":pin})
    p = BrowserProjects(tmp_path,{"key":ws},None)
    monkeypatch.setattr(disc_session,"choose",lambda kind:str(path))
    monkeypatch.setattr(readers,"media_tracks",lambda *a,**kw:([],[]))
    path.write_bytes(b"modified")
    data = {"action":"relink","workspace":"key"}
    with pytest.raises(ValueError):
        p.choose_media(data)
    assert p.media is None
    path.write_bytes(b"original")
    assert p.choose_media(data)["media"]["name"]=="moved.wav"
