"""Recovery contracts exercised with small isolated, synthetic projects."""
import hashlib
import io
import shutil
import zipfile

import pytest

from said.ui import updates, project_snapshots
from said.ui.project_create import BrowserProjects
from said.ui.project_locations import Locations


def test_first_start_menu(monkeypatch):
    import runpy
    from pathlib import Path
    choose = runpy.run_path(str(Path(__file__).resolve().parents[1] / "setup_said.py"))["choose_tools"]
    for de in (True, False):
        for answer, expected in (("1","text"),("2","speech"),("3","studio"),("","studio")):
            answers = iter(("wrong",answer))
            monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
            assert choose(de) == expected
        for saved in ("text", "speech", "studio"):
            prompts = []
            monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "")
            assert choose(de, saved) == saved
            assert ("Sprache" if de and saved == "speech" else saved.title()) in prompts[0]
            monkeypatch.setattr("builtins.input", lambda prompt: "2")
            assert choose(de, saved) == "speech"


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


def test_automatic_port_reuses_origin_and_respects_explicit_bind(tmp_path, monkeypatch):
    from said.ui import commands
    monkeypatch.setenv("SAID_DATA_DIR", str(tmp_path))
    with commands.session({}, None) as first:
        preferred = first.server_port
    with commands.session({}, None) as again:
        assert again.server_port == preferred
    with commands.make_server({}, preferred):
        with pytest.raises(OSError):
            with commands.session({}, preferred):
                pytest.fail("Explicit port silently changed")
        with commands.session({}, None) as alternate:
            other = alternate.server_port
            assert other != preferred
    with commands.session({}, None) as restarted:
        assert restarted.server_port == other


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


def test_catalog_recovers_missing_start_and_older_versions(tmp_path):
    root = tmp_path / "projects"
    folder = root / ("Example--" + "1"*32)
    folder.mkdir(parents=True)
    for i in range(52):
        (folder / "start.json").write_text(str(i))
        pin = project_snapshots.snapshot(folder)["pin"]
        if not i:
            first = pin
    (folder / "start.json").unlink()
    items = []
    for offset in (0,25,50):
        page = project_snapshots.project_catalog(root,offset)
        assert page["more"] == (offset<50)
        items.extend(page["items"])
    assert len({item["pin"] for item in items})==52
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(ValueError):
        project_snapshots.recover(root / ("2"*32),first,dest,from_catalog=True)
    project_snapshots.recover(folder,first,dest,from_catalog=True)
    assert (dest/folder.name/"start.json").read_text()=="0"
    assert not (folder/"start.json").exists()
    with pytest.raises(ValueError):
        project_snapshots.recover(folder,pin,dest,from_catalog=True)


def test_print_checkpoint_rejects_unrestorable_edit(tmp_path):
    import sqlite3
    from said.ui import print_workspace as ui
    projects = BrowserProjects(tmp_path,{},None)
    ui.action(projects,dict(action="import",name="Scene.txt",medium="book"),raw_input=b"Hello")
    with sqlite3.connect(tmp_path/"print.sqlite3") as db:
        db.execute("UPDATE drafts SET body=json_set(body,'$.cursor',-1)")
    with pytest.raises(ValueError):
        projects.locations.backup_plan()
    with pytest.raises(ValueError):
        projects.locations.checkpoint()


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


@pytest.mark.parametrize("event", ["rewrite", "add", "remove"])
def test_checkpoint_rechecks_earlier_projects(tmp_path, monkeypatch, event):
    projects = BrowserProjects(tmp_path, {}, None)
    for name in ("First", "Second"):
        selection = dict(medium="film",game="",work=name,edition="",season="",episode="",evidence="")
        projects.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again"}'))
    folders = list(projects.locations._available_projects())
    assert len(folders)==2
    note = folders[0] / "note.txt"
    note.write_text("before")
    real = project_snapshots.snapshot
    def concurrent(folder, *args, **kwargs):
        if folder == folders[1]:
            if event == "rewrite":
                note.write_text("change")
            elif event == "add":
                (folders[0] / "second.txt").write_text("new")
            else:
                note.unlink()
        return real(folder, *args, **kwargs)
    monkeypatch.setattr(project_snapshots, "snapshot", concurrent)
    with pytest.raises(ValueError, match="Changed project"):
        projects.locations.checkpoint()
    monkeypatch.setattr(project_snapshots, "snapshot", real)
    projects.locations.checkpoint()


def test_update_pin_survives_checkpoint_and_launcher_handoff(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    import runpy
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle

    name = "release-update"
    dest = tmp_path / name
    dest.mkdir()
    updates.unpack(package(BASE, BASE), dest, "1.2.3")
    pin = hashlib.sha256((dest/"MANIFEST.sha256").read_bytes()).hexdigest()
    monkeypatch.setenv("SAID_SETUP_HOME", str(tmp_path))
    monkeypatch.setenv("SAID_SETUP_PINNED", "1")
    monkeypatch.setenv("SAID_SETUP_SIGNAL", "next-test")
    signal = tmp_path / "next-test"
    def change_file(budget):
        (dest / "old/test").write_bytes(b"modified")
    locations = SimpleNamespace(checkpoint=change_file)
    owner = Lifecycle(SimpleNamespace(browser_projects=SimpleNamespace(locations=locations)), None)
    owner.prepared = "1.2.3", name, pin
    owner._finish = lambda *a: pytest.fail("changed update accepted")
    with pytest.raises(ValueError, match="file mismatch"):
        owner.switch(name)
    assert not owner.closing and owner.prepared is None and not signal.exists()
    with pytest.raises(ValueError, match="file mismatch"):
        updates.publish(name, pin)
    assert not signal.exists()
    (dest / "old/test").write_bytes(BASE["old/test"])
    updates.publish(name, pin)
    launcher = runpy.run_path(str(Path(__file__).resolve().parents[1] / "setup_said.py"))
    assert launcher["checked_release"](tmp_path,signal) == (name,pin)
    (dest / "MANIFEST.sha256").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="Update changed"):
        launcher["checked_release"](tmp_path,signal)


@pytest.mark.parametrize("large", [False, True])
def test_corrupt_backup_stops_switch_without_touching_project(tmp_path, monkeypatch, large):
    from types import SimpleNamespace
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle
    projects = BrowserProjects(tmp_path, {}, None)
    selection = dict(medium="film",game="",work="Example",edition="",season="",episode="",evidence="")
    projects.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again"}'))
    folder = next(projects.locations._available_projects())
    source = folder / "data.bin"
    raw = b"Z" * (project_snapshots.BLOCK if large else 128)
    source.write_bytes(raw)
    projects.locations.checkpoint()
    key = hashlib.sha256(raw).hexdigest()
    damaged = folder.parent / ".said-history" / ("blocks" if large else "objects") / key[:2] / key
    assert damaged.is_file()
    damaged.write_bytes(b"bad")
    server = SimpleNamespace(device=False,browser_projects=projects)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    owner = Lifecycle(server,None)
    owner._finish = lambda *a: pytest.fail("unverified backup")
    monkeypatch.setattr(updates, "can_rollback", lambda: True)
    assert owner.handle(handler, {"action":"rollback"}) == ({"error":"backup_changed"},409)
    assert not owner.closing and source.read_bytes() == raw


@pytest.mark.parametrize("external", [False, True])
def test_print_snapshots_share_objects_and_restore_a_copy(tmp_path, external):
    import sqlite3
    from said.ui import print_workspace as ui
    projects = BrowserProjects(tmp_path, {}, None)
    root = tmp_path
    location = "home"
    if external:
        other = tmp_path / "other"
        other.mkdir()
        location = projects.locations.pick(str(other))["selected"]
        root = projects.locations.checked(location)

    def call(op, doc, **kw):
        return ui.action(projects,dict(doc,action=op,**kw))
    def create():
        return ui.action(projects, dict(action="import",name="Scene.txt",medium="book",
                                        location=location),raw_input=b"Hello")
    doc = create()
    sibling = create()
    doc.update(call("save",doc,edits={"0":"Hallo"}))
    estimate = projects.locations.backup_bytes()
    assert estimate > 0
    def storage():
        return sum(p.stat().st_size for base in {root, tmp_path}
                   for p in (base/".said-history").rglob("*") if p.is_file())
    before = storage()
    budget = project_snapshots.BackupBudget(estimate)
    projects.locations.checkpoint(budget)
    actual = storage()
    assert actual-before == budget.total == estimate
    projects.locations.checkpoint(project_snapshots.BackupBudget(0))
    assert projects.locations.backup_bytes()==0
    pin, = call("backup_list",doc)["items"]
    doc.update(call("save",doc,edits={"0":"Guten Morgen"}))
    copy = call("backup_copy",doc,pin=pin["pin"])
    assert copy["id"]!=doc["id"] and copy["edits"]=={"0":"Hallo"}
    assert call("open",doc)["edits"]=={"0":"Guten Morgen"}
    assert call("open",sibling)["edits"]=={}
    assert len(call("history",copy)["items"])==1
    vault = root/".said-history"
    files = project_snapshots._read_manifest(vault, "print-"+doc["id"],pin["pin"])
    key = files[doc["id"]+"/history/0"]
    (vault/"objects"/key[:2]/key).write_bytes(b"bad")
    with pytest.raises(ValueError):
        call("backup_copy",doc,pin=pin["pin"])
    with sqlite3.connect(root/"print.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM drafts").fetchone()[0]==3
        assert db.execute("SELECT COUNT(*) FROM shelf_media").fetchone()[0]==3


@pytest.mark.parametrize("damage", ["slot", "medium"])
def test_switch_rejects_unrestorable_book(tmp_path,damage):
    import sqlite3
    from said.ui import print_workspace as ui
    projects = BrowserProjects(tmp_path, {}, None)
    doc = ui.action(projects,dict(action="import",name="Scene.txt",medium="book"),raw_input=b"Hello")
    doc.update(ui.action(projects,dict(doc,action="save",edits={"0":"Hallo"})))
    with sqlite3.connect(tmp_path/"print.sqlite3") as db:
        query = ("UPDATE print_history SET slot=12 WHERE id=?" if damage=="slot" else
                 "UPDATE shelf_media SET medium='invalid' WHERE id=?")
        assert db.execute(query,(doc["id"],)).rowcount
    with pytest.raises(ValueError):
        projects.locations.backup_plan()
    with pytest.raises(ValueError):
        projects.locations.checkpoint()
    assert not ui.action(projects,dict(doc,action="backup_list"))["items"]


def test_switch_rechecks_book_history(tmp_path):
    import sqlite3
    from said.ui import print_workspace as ui
    projects = BrowserProjects(tmp_path, {}, None)
    doc = ui.action(projects,dict(action="import",name="Scene.txt",medium="book"),raw_input=b"Hello")
    doc.update(ui.action(projects,dict(doc,action="save",edits={"0":"Hallo"})))
    plan = projects.locations.backup_plan()
    with sqlite3.connect(tmp_path/"print.sqlite3") as db:
        assert db.execute("DELETE FROM print_history WHERE id=?",(doc["id"],)).rowcount
    with pytest.raises(ValueError,match="Book changed"):
        projects.locations.checkpoint(project_snapshots.BackupBudget.for_switch(plan.total, plan))
    assert not ui.action(projects,dict(doc,action="backup_list"))["items"]
    fresh = projects.locations.backup_plan()
    projects.locations.checkpoint(project_snapshots.BackupBudget.for_switch(fresh.total, fresh))
    pin, = ui.action(projects,dict(doc,action="backup_list"))["items"]
    copy = ui.action(projects,dict(doc,action="backup_copy",pin=pin["pin"]))
    assert copy["edits"]=={"0":"Hallo"}


def test_switch_legacy_numbered_jobs(tmp_path):
    import json
    projects = BrowserProjects(tmp_path, {}, None)
    selection = dict(medium="film",game="",work="Test",edition="",season="",episode="",evidence="")
    projects.create(dict(selection=selection,source="en",target="de",additional_targets=["fr"],text='{"line":"Try again"}'))
    folder = next(projects.locations._available_projects())
    start = folder/"start.json"
    record = json.loads(start.read_bytes())
    del record["layout"]
    start.write_text(json.dumps(record),encoding="utf-8")
    (folder/"job-de").rename(folder/"job")
    (folder/"job-fr").rename(folder/"job-2")
    plan = projects.locations.backup_plan()
    projects.locations.checkpoint(project_snapshots.BackupBudget.for_switch(plan.total,plan))
    assert len(BrowserProjects(tmp_path,{},None).workspaces)==2


def test_rescue_from_corrupt_print_database(tmp_path, monkeypatch):
    from said.ui import print_workspace as ui
    projects = BrowserProjects(tmp_path, {}, None)
    destination = tmp_path / "second"
    destination.mkdir()
    other = projects.locations.pick(str(destination))["selected"]
    doc = ui.action(projects,dict(action="import",name="Scene.txt",medium="book"),raw_input=b"Hello")
    ui.action(projects,dict(doc,action="save",edits={"0":"Hallo"}))
    projects.locations.checkpoint()
    path = tmp_path/"print.sqlite3"
    damaged = b"corrupt"*200
    path.write_bytes(damaged)
    entries = ui.action(projects,dict(action="backup_catalog",library="home"))
    item, = entries["items"]
    assert item["name"]=="Scene.txt" and not entries["failed"]
    result = ui.action(projects,dict(action="backup_recover",library="home",destination=other,
                                     key=item["key"],pin=item["pin"]))
    assert result["id"]!=doc["id"] and result["edits"]=={"0":"Hallo"}
    assert ui.action(projects,dict(action="open",id=result["id"]))==result
    assert ui.action(projects,dict(action="list"))["unavailable"]==1
    assert path.read_bytes()==damaged


def test_library_scope_and_offline_consent(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from said.ui.lifecycle import Lifecycle
    from said.ui.project_locations import LibraryChanged
    from said.ui.project_snapshots import BackupBudget
    parent = tmp_path / "drive"
    parent.mkdir()
    projects = BrowserProjects(tmp_path, {}, None)
    key = projects.locations.pick(str(parent))["selected"]
    root = projects.locations.checked(key)
    registry = projects.locations.path
    raw = registry.read_bytes()
    projects.locations.checkpoint()
    copy = tmp_path / ".said-history" / "locations" / hashlib.sha256(raw).hexdigest()
    assert copy.read_bytes() == raw
    assert projects.locations.backup_bytes() == 0
    for damaged in (b"null", b"{", b'{"schema":"bad"}'):
        registry.write_bytes(damaged)
        with pytest.raises(LibraryChanged):
            projects.locations.backup_plan()
        with pytest.raises(LibraryChanged):
            BrowserProjects(tmp_path, {}, None).locations.checkpoint()
    registry.write_bytes(raw)
    away = root.rename(parent / "away")
    with pytest.raises(LibraryChanged):
        projects.locations.backup_plan()
    cold = BrowserProjects(tmp_path, {}, None)
    server = SimpleNamespace(device=False,browser_projects=cold)
    owner = Lifecycle(server, None)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    monkeypatch.setattr(updates, "can_rollback", lambda:True)
    request = dict(action="prepare_rollback")
    offer, = owner.handle(handler,request)
    assert offer["offline_count"] == 1 and offer["backup_bytes"] == 0
    assert owner.handle(handler,dict(request,backup_bytes=0))[1] == 409
    offer, = owner.handle(handler,request)
    ready, = owner.handle(handler,dict(request,backup_bytes=0,offline_ticket=offer["offline_ticket"]))
    away.rename(root)
    assert owner.handle(handler,dict(action="confirm_switch", ticket=ready["ticket"])) == (
        {"error":"backup_library"},409)
    assert not owner.closing
    plan = cold.locations.backup_plan()
    assert not plan.excluded
    cold.locations.checkpoint(BackupBudget.for_switch(0,plan))
    registry.write_bytes(b"null")
    assert owner.handle(handler,request) == ({"error":"backup_library"},409)


def test_update_rejects_missing_planned_project(tmp_path):
    from said.ui.project_locations import LibraryChanged
    from said.ui.project_snapshots import BackupBudget
    projects = BrowserProjects(tmp_path, {}, None)
    selection = dict(medium="film",game="",work="Test",edition="",season="",episode="",evidence="")
    projects.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again"}'))
    plan = projects.locations.backup_plan()
    folder = next(projects.locations._available_projects())
    folder.rename(tmp_path / "elsewhere")
    with pytest.raises(LibraryChanged):
        projects.locations.checkpoint(BackupBudget.for_switch(plan.total, plan))


@pytest.mark.parametrize("change", ["language", "missing", "same_size"])
def test_switch_preserves_planned_languages_and_files(tmp_path, change):
    from said.ui.project_snapshots import BackupBudget
    projects = BrowserProjects(tmp_path, {}, None)
    selection = dict(medium="film",game="",work="Test",edition="",season="",episode="",evidence="")
    projects.create(dict(selection=selection,source="en",target="de",additional_targets=["fr"],text='{"line":"Try again"}'))
    folder = next(projects.locations._available_projects())
    note = folder / "draft.txt"
    note.write_bytes(b"First")
    plan = projects.locations.backup_plan()
    if change == "language":
        (folder / "job-fr").rename(tmp_path / "elsewhere")
    elif change == "missing":
        note.unlink()
    else:
        note.write_bytes(b"Other")
    with pytest.raises(ValueError):
        projects.locations.checkpoint(BackupBudget.for_switch(plan.total, plan))
    if change == "language":
        with pytest.raises(ValueError):
            projects.locations.backup_plan()
    else:
        fresh = projects.locations.backup_plan()
        projects.locations.checkpoint(BackupBudget.for_switch(fresh.total, fresh))


def test_full_disk_does_not_close_ui():
    from types import SimpleNamespace
    from said.ui.lifecycle import Lifecycle
    def fail(budget):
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


def test_shifted_backup_reuses_verified_blocks(tmp_path,monkeypatch):
    import random
    from said.ui import project_snapshots as s
    monkeypatch.setattr(s,"BLOCK",4096)
    folder = tmp_path / "project"
    folder.mkdir()
    (folder/"start.json").write_text("{}")
    source = folder/"large.bin"
    raw = random.Random(17).randbytes(5*s.BLOCK+19)
    source.write_bytes(raw)
    original = s.snapshot(folder)["pin"]
    vault = tmp_path/".said-history"
    def storage():
        return sum(f.stat().st_size for f in vault.rglob("*") if f.is_file())
    for i,added in enumerate((b"x",b"1234",b"12")):
        source.write_bytes(added+raw)
        estimate = s.BackupBudget()
        estimate.estimate(folder)
        assert 0<estimate.total<s.BLOCK
        before = storage()
        actual = s.BackupBudget(estimate.total)
        pin = s.snapshot(folder,actual)["pin"]
        assert storage()-before == actual.total == estimate.total
        assert s.read_snapshot(folder,pin)["large.bin"]["lead"]==len(added)
        dest = tmp_path / str(i)
        dest.mkdir()
        s.recover(folder,pin,dest)
        assert (dest/folder.name/source.name).read_bytes()==source.read_bytes()
    assert s.snapshot(folder,s.BackupBudget(0))["pin"]==pin
    entry = s.read_snapshot(folder,original)["large.bin"]
    assert "lead" not in entry
    source.write_bytes(source.read_bytes()+b"tail")
    appended = s.snapshot(folder)["pin"]
    assert s.read_snapshot(folder,appended)["large.bin"]["lead"]==2
    dest = tmp_path / "old"
    dest.mkdir()
    s.recover(folder,original,dest)
    assert (dest/folder.name/source.name).read_bytes()==raw
    digest = hashlib.sha256(raw[:s.BLOCK]).hexdigest()
    block = vault/"blocks"/digest[:2]/digest
    block.write_bytes(b"R"+bytes(s.BLOCK))
    with pytest.raises(ValueError,match="Damaged"):
        s.snapshot(folder)
    bad = tmp_path / "bad"
    bad.mkdir()
    with pytest.raises(ValueError,match="Damaged"):
        s.recover(folder,pin,bad)
    assert not list(bad.iterdir())


def test_budget_deduplicates_before_copy_and_checks_again(tmp_path,monkeypatch):
    from said.ui import project_snapshots as s
    monkeypatch.setattr(s,"BLOCK",4096)
    p = BrowserProjects(tmp_path,{},None)
    for title in ("First","Second"):
        selection = dict(medium="film",game="",work=title,edition="",season="",episode="",evidence="")
        p.create(dict(selection=selection,source="en",target="de",text='{"line":"Try again"}'))
    folders = [ws.root.parent for ws in p.workspaces.values()]
    base = p.locations.backup_bytes()
    raw = bytes(range(256))*16
    for folder in folders:
        (folder/"media").write_bytes(raw*3)
    needed = p.locations.backup_bytes()
    assert needed > base + len(s._pack(raw)) + 96
    vault = folders[0].parent / ".said-history"
    def storage():
        return sum(f.stat().st_size for f in vault.rglob("*") if f.is_file())
    initial = storage()
    assert not list(p.root.rglob("*.part"))
    budget = s.BackupBudget(needed)
    p.locations.checkpoint(budget)
    assert storage() - initial == budget.total == needed and p.locations.backup_bytes()==0
    (folders[0]/"media").write_bytes(raw*2 + raw[::-1])
    delta = p.locations.backup_bytes()
    assert delta > len(s._pack(raw[::-1])) + 96
    assert delta < needed
    with pytest.raises(ValueError,match="Backup size changed"):
        p.locations.checkpoint(s.BackupBudget(0))
    assert len(s.history(folders[0]))==1


def test_switch_requires_exact_large_backup_consent(monkeypatch):
    from types import SimpleNamespace
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle
    size = 5 * 1024**3
    locations = SimpleNamespace(backup_plan=lambda:SimpleNamespace(total=size, check_space=lambda:None))
    server = SimpleNamespace(device=False,browser_projects=SimpleNamespace(locations=locations))
    owner = Lifecycle(server,None)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    monkeypatch.setattr(updates,"can_rollback",lambda:True)
    called = []
    owner.switch = lambda target,budget:called.append((target,budget.limit))
    for value in ({},{"backup_bytes":size-1}):
        assert owner.handle(handler,{"action":"rollback",**value})==({"closing":False,"backup_bytes":size},)
    assert not called
    assert owner.handle(handler,{"action":"rollback","backup_bytes":size})==({"closing":True},)
    assert called==[("rollback",size)]
    assert owner.handle(handler,{"action":"rollback","backup_bytes":size})==({"closing":False,"backup_bytes":size},)
    assert called==[("rollback",size)]


def test_old_oversized_manifest_does_not_block_retry(tmp_path, monkeypatch):
    from said.ui import project_snapshots as s, workspaces
    import json
    folder = tmp_path / "source"
    folder.mkdir()
    for name in ["start.json", *(f"line-{i}.txt" for i in range(4))]:
        (folder / name).write_bytes(b"same")
    record = dict(schema=s.SCHEMA, project=folder.name, files=s._files(folder))
    old_pin = s.hash_json(record)
    old = tmp_path / ".said-history" / folder.name / (old_pin + ".said")
    old.parent.mkdir(parents=True)
    raw = json.dumps(dict(record, written_at="2026-01-01T00:00:00+00:00"), indent=2).encode()
    old.write_bytes(raw)
    monkeypatch.setattr(workspaces, "DOCUMENT_LIMIT", 512)
    assert len(raw) > 512
    budget = s.BackupBudget()
    budget.estimate(folder)
    pin = s.snapshot(folder, s.BackupBudget(budget.total))["pin"]
    assert pin != old_pin and old.read_bytes() == raw
    assert s.read_snapshot(folder, pin) == record["files"]
    assert s.snapshot(folder, s.BackupBudget(0))["pin"] == pin


def test_large_manifest_recovery_and_damage(tmp_path, monkeypatch):
    from said.ui import project_snapshots as s, workspaces
    import json
    monkeypatch.setattr(workspaces, "DOCUMENT_LIMIT", 512)
    project = tmp_path / "source"
    project.mkdir()
    original = {f"line-{i}.txt": b"same" for i in range(10)}
    original["start.json"] = b"{}"
    for name, raw in original.items():
        (project / name).write_bytes(raw)
    plan = s.BackupBudget()
    plan.estimate(project)
    vault = tmp_path / ".said-history"
    assert not vault.exists()
    with pytest.raises(ValueError, match="Backup size changed"):
        s.snapshot(project, s.BackupBudget(plan.total - 1))
    assert not s.history(project)
    pin = s.snapshot(project)["pin"]
    assert sum(p.stat().st_size for p in vault.rglob("*") if p.is_file()) == plan.total
    assert s.snapshot(project, s.BackupBudget(0))["pin"] == pin
    record = json.loads(next(vault.rglob("*.said")).read_bytes())
    assert record["schema"] == s.PAGED_SCHEMA and len(record["pages"]) > 1
    (project / "line-0.txt").write_bytes(b"edited")
    target = tmp_path / "recover"
    target.mkdir()
    s.recover(project, pin, target)
    assert {p.name:p.read_bytes() for p in (target / project.name).iterdir()} == original
    assert (project / "line-0.txt").read_bytes() == b"edited"
    next((vault / "pages").glob("*/*")).write_bytes(b"{}")
    with pytest.raises(ValueError, match="Damaged snapshot page"):
        s.read_snapshot(project, pin)


def test_preexisting_large_v1_object_is_free(tmp_path,monkeypatch):
    from said.ui import project_snapshots as s
    monkeypatch.setattr(s,"BLOCK",4096)
    project = tmp_path/"project"
    project.mkdir()
    raw = b"old"*8192
    (project/"start.json").write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    item = tmp_path/".said-history"/"objects"/digest[:2]/digest
    item.parent.mkdir(parents=True)
    item.write_bytes(raw)
    plan = s.BackupBudget()
    plan.estimate(project)
    assert 0 < plan.total < 512
    s.snapshot(project,s.BackupBudget(plan.total))
    assert next(item.parents[2].rglob("*.said")).stat().st_size == plan.total
    s.snapshot(project,s.BackupBudget(0))


def test_prepared_switch_requires_current_single_use_ticket(monkeypatch):
    from types import SimpleNamespace
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle

    server = SimpleNamespace(device=False)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    owner = Lifecycle(server,None)
    owner.offer = "1.0.0"
    calls = []
    owner.switch = lambda target,budget:calls.append(target)
    monkeypatch.setattr(updates, "enabled", lambda:True)
    monkeypatch.setattr(updates, "prepare", lambda version:("release-test","pin"))
    monkeypatch.setattr(updates, "prepared_pin", lambda name:"pin")
    monkeypatch.setattr(updates, "check_prepared", lambda name,pin:None)
    monkeypatch.setattr(updates, "check", lambda:"2.0.0")
    def send(action, **kw):
        return owner.handle(handler, dict(action=action, **kw))
    first = send("prepare_install", version="1.0.0")[0]["ticket"]
    assert not calls and not owner.closing
    send("check")
    assert send("confirm_switch", ticket=first)[1] == 409
    assert send("prepare_install", version="1.0.0")[1] == 409
    second = send("prepare_install", version="2.0.0")[0]["ticket"]
    assert send("confirm_switch", ticket=first)[1] == 409 and not calls
    assert send("confirm_switch", ticket=second) == ({"closing":True},)
    assert send("confirm_switch", ticket=second)[1] == 409
    assert calls == ["release-test"]


def test_space_checked_after_setup_and_candidate_reused(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle
    plan = project_snapshots.BackupBudget()
    plan.volumes[0] = (tmp_path,1000)
    free = [1000]
    monkeypatch.setattr(shutil,"disk_usage",lambda path:SimpleNamespace(free=free[0]))
    def estimate():
        plan.check_space()
        return plan
    projects = SimpleNamespace(locations=SimpleNamespace(backup_plan=estimate))
    server = SimpleNamespace(device=False,browser_projects=projects)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    owner = Lifecycle(server,None)
    owner.offer = "1.0.0"
    monkeypatch.setattr(updates,"enabled",lambda:True)
    attempts = []
    def prepare(version):
        attempts.append(version)
        free[0]=1
        return "release-test","pin"
    monkeypatch.setattr(updates,"prepare",prepare)
    monkeypatch.setattr(updates,"prepared_pin",lambda name:"pin")
    assert owner.handle(handler,{"action":"install"})[1]==507
    assert not owner.closing
    free[0]=2000
    def changed(name,pin):
        raise ValueError("changed")
    monkeypatch.setattr(updates,"check_prepared",changed)
    assert owner.handle(handler,{"action":"install"})[1]==503
    assert len(attempts)==1 and owner.prepared is None
    assert owner.handle(handler,{"action":"install"})[1]==507
    assert len(attempts)==2


def test_deferred_update_requires_consent_and_preserves_backup_budget(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from said.ui.lifecycle import Lifecycle

    monkeypatch.setenv("SAID_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(updates, "auto_supported", lambda: True)
    monkeypatch.setattr(updates, "enabled", lambda: True)
    monkeypatch.setattr(updates, "prepare", lambda _: ("release-test", "pin"))
    monkeypatch.setattr(updates, "check_prepared", lambda *args: None)
    plan = project_snapshots.BackupBudget()
    projects = SimpleNamespace(locations=SimpleNamespace(backup_plan=lambda:plan))
    server = SimpleNamespace(device=False, browser_projects=projects)
    handler = SimpleNamespace(server=server,client_address=("127.0.0.1",1),json=lambda *a:a)
    owner = Lifecycle(server,None)
    owner.offer = "1.2.3"
    calls = []
    owner.switch = lambda target,budget,**kw:calls.append((target,kw))
    def send(action,**kw):
        return owner.handle(handler,dict(action=action,**kw))
    assert send("update_settings")[0] == {"auto":False,"supported":True}
    assert send("prepare_auto",version=owner.offer)[1]==409
    assert send("set_auto_update",auto=True)[0]["auto"]
    assert updates.auto_enabled()
    first=send("prepare_auto",version=owner.offer)[0]["ticket"]
    assert send("set_auto_update",auto=False)[0]["auto"] is False
    assert send("confirm_switch",ticket=first)[1]==409 and not calls
    assert send("set_auto_update",auto=True)[0]["auto"]
    plan.excluded=("offline",)
    assert send("prepare_auto",version=owner.offer)==({"deferred":True},)
    plan.excluded=()
    ticket=send("prepare_auto",version=owner.offer)[0]["ticket"]
    assert send("confirm_switch",ticket=ticket)==({"closing":True},)
    assert calls==[("release-test",{"deferred":True})]
    assert send("confirm_switch",ticket=ticket)[1]==409


def test_signed_deferred_update_rejects_modified_archive(tmp_path,monkeypatch):
    import runpy
    from pathlib import Path
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    key=Ed25519PrivateKey.generate()
    monkeypatch.setenv("SAID_UPDATE_PUBLIC_KEY",key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex())
    blob=package(BASE,BASE)
    sig=key.sign(blob)
    url="https://updates.example/test.zip"
    monkeypatch.setattr(updates,"fetch",lambda address,limit:sig if address==url+".sig" else blob)
    assert updates.signed(url)==blob
    name="release-next"
    dest=tmp_path/name
    updates.unpack(blob,dest,"1.2.3")
    monkeypatch.setenv("SAID_SETUP_HOME",str(tmp_path))
    monkeypatch.setenv("SAID_SETUP_SIGNAL","next")
    monkeypatch.setenv("SAID_SETUP_PINNED","1")
    pin=updates.prepared_pin(name)
    updates.publish(name,pin,deferred=True)
    signal=tmp_path/"next"
    assert signal.read_text().endswith("\ndeferred")
    launcher=runpy.run_path(str(Path(__file__).resolve().parents[1]/"setup_said.py"))
    assert launcher["checked_release"](tmp_path,signal)==(name,pin)
    blob+=b"invalid"
    with pytest.raises((ValueError,RuntimeError)):
        updates.signed(url)


def test_webui_retries_interrupted_module_once(tmp_path,monkeypatch):
    import os
    from pathlib import Path
    import threading
    from urllib.parse import urlsplit
    from said.core.model_setup import ModelSetup
    from said.ui.disc_session import DiscSession
    from said.ui.server import make_server

    pw=pytest.importorskip("playwright.sync_api")
    if os.name!="nt" or not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
                               for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if k in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    with pw.sync_playwright() as driver:
        browser=driver.chromium.launch(channel="msedge",args=["--disable-gpu","--mute-audio"])
        try:
            for module,persistent in [("quick-audio.js",False),("app.js",True)]:
                with make_server({},0,model_setup=ModelSetup(tmp_path/"models.json")) as server:
                    server.disc=DiscSession(None,tmp_path)
                    server.disc.picker=True
                    worker=threading.Thread(target=server.serve_forever,daemon=True)
                    worker.start()
                    page=browser.new_page(locale="de-DE",viewport={"width":390,"height":844})
                    attempts=[]
                    pages=[]
                    def observe(req):
                        if req.is_navigation_request():
                            pages.append(bool(urlsplit(req.url).query))
                    def interrupt(route):
                        attempts.append(1)
                        if persistent or len(attempts)==1:
                            route.abort("connectionreset")
                        else:
                            route.continue_()
                    try:
                        page.on("request",observe)
                        page.route("**/"+module,interrupt)
                        page.goto(server.url+"/?boot="+server.boot+"#/library",wait_until="commit")
                        if persistent:
                            help_link=page.locator("#startup a")
                            pw.expect(help_link).to_be_focused(timeout=15000)
                            pw.expect(page.locator("#startup progress")).to_have_count(0)
                            pw.expect(page.locator("#startup [role=alert]")).to_be_visible()
                            assert len(attempts)==2 and pages==[True,False,False]
                            page.unroute("**/"+module,interrupt)
                            help_link.press("Enter")
                        pw.expect(page.locator('.quick-audio input[type=file]').first).to_be_enabled(timeout=15000)
                        assert len(attempts)==2 and pages==[True,False,False]+([False] if persistent else [])
                        assert urlsplit(page.url).fragment=="/library" and server.boot is None
                        assert not (tmp_path/"QuickAudio").exists() or not list((tmp_path/"QuickAudio").glob("*/project.json"))
                    finally:
                        page.close()
                        server.shutdown()
                        worker.join()
        finally:
            browser.close()


def test_update_webui_preferences_and_diagnostics(tmp_path, monkeypatch):
    import os
    import threading
    from pathlib import Path
    from said.core import diagnostics
    from said.ui import updates
    from said.ui.lifecycle import Lifecycle
    from said.ui.server import make_server

    pw = pytest.importorskip("playwright.sync_api")
    if os.name!="nt" or not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
                               for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if k in os.environ):
        pytest.skip("Edge unavailable")
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("SAID_DIAGNOSTICS","1")
    monkeypatch.setattr(updates,"auto_supported",lambda:True)
    monkeypatch.setattr(updates,"enabled",lambda:True)
    monkeypatch.setattr(updates,"check",lambda:"9.9.9")
    def unavailable():
        raise OSError("private C:/Users/Example/private.wav")
    from said.core.model_setup import ModelSetup
    with make_server({},0,model_setup=ModelSetup(tmp_path/"models.json")) as server,pw.sync_playwright() as driver:
        server.browser_projects=BrowserProjects(tmp_path,server.workspaces,server.games)
        server.lifecycle=Lifecycle(server,None)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        browser=driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        try:
            page=browser.new_page(locale="de-DE",viewport={"width":390,"height":844})
            page.goto(server.url+"/?boot="+server.boot)
            page.locator("#help").click()
            auto=page.locator("#auto-said-update")
            pw.expect(auto).to_be_enabled()
            with page.expect_response("**/api/lifecycle") as response:
                auto.check()
            assert response.value.json()["auto"]
            pw.expect(page.locator("#check-release")).to_be_enabled()
            assert updates.auto_enabled()
            pw.expect(page.get_by_text("9.9.9",exact=False)).to_be_visible()
            # A fresh browser receives the saved preference from the local server.
            page.reload()
            page.locator("#help").click()
            pw.expect(page.locator("#auto-said-update")).to_be_checked()
            pw.expect(page.locator("#check-release")).to_be_enabled()
            with page.expect_response("**/api/lifecycle") as response:
                page.locator("#auto-said-update").uncheck()
            assert not response.value.json()["auto"]
            pw.expect(page.locator("#auto-said-update")).not_to_be_checked()
            assert not updates.auto_enabled()
            monkeypatch.setattr(updates,"check",unavailable)
            with page.expect_response("**/api/lifecycle") as response:
                page.locator("#check-release").click()
            assert response.value.status==503
            job_id=response.value.headers["x-said-diagnostic-id"]
            import time
            for _ in range(50):
                if diagnostics.detail(job_id)["events"][-1]["event"]=="error":
                    break
                time.sleep(.02)
            jobs=diagnostics.overview()["jobs"]
            assert any(row["kind"]=="software_update" and row["event"]=="error" for row in jobs)
            dump=str([diagnostics.detail(row["job_id"]) for row in jobs])
            assert "private.wav" not in dump and "C:/Users" not in dump
            page.get_by_text("SAID Profiles – Updates",exact=True).click()
            checkbox=page.locator('input[name="profile-auto"]')
            pw.expect(checkbox).to_be_visible()
            assert 0<checkbox.bounding_box()["width"]<=32
        finally:
            browser.close()
            server.shutdown()
            worker.join(8)


def test_launcher_retains_verified_prior_version_after_bad_start(tmp_path, monkeypatch):
    from pathlib import Path
    import os
    import runpy
    import subprocess
    import sys

    home=tmp_path/"local"
    source=tmp_path/"source"
    source.mkdir()
    original_script=Path(__file__).resolve().parents[1]/"setup_said.py"
    source.joinpath("setup_said.py").write_bytes(original_script.read_bytes())
    original_manifest=b"synthetic launcher root"
    source.joinpath("MANIFEST.sha256").write_bytes(original_manifest)
    base=home/"SAID-Runtime"/hashlib.sha256(original_manifest).hexdigest()[:16]
    base.mkdir(parents=True)
    active=base/"current.txt"
    name="release-next"
    release=base/name
    release.mkdir()
    entry=release/"setup_said.py"
    entry.write_text("raise SystemExit(19)")
    manifest=hashlib.sha256(entry.read_bytes()).hexdigest()+"  setup_said.py\n"
    release.joinpath("MANIFEST.sha256").write_text(manifest,encoding="utf-8",newline="\n")
    base.joinpath(name+".sha256").write_text(hashlib.sha256(manifest.encode()).hexdigest(),encoding="ascii")
    active.write_text(name)
    monkeypatch.setenv("LOCALAPPDATA",str(home))
    monkeypatch.setattr(sys,"version_info",(3,12,0))
    launched=[]
    def run(args,**kw):
        launched.append((args,kw))
        if args[3]==str(entry):
            raise subprocess.CalledProcessError(19,args)
        assert args[3]==str(source/"setup_said.py")
        assert kw["env"]["SAID_UPDATE_RECOVERY"]=="1"
        return subprocess.CompletedProcess(args,0)
    monkeypatch.setattr(subprocess,"run",run)
    cwd=Path.cwd()
    try:
        assert runpy.run_path(str(source/"setup_said.py"))["main"](["--no-open"])==0
        assert not active.exists() and list(base.glob("previous-*"))[0].read_text()==name
        assert entry.read_text()=="raise SystemExit(19)" and len(launched)==2
        # A tampered candidate is rejected even before executing it.
        active.write_text(name)
        entry.write_text("tampered")
        launched.clear()
        assert runpy.run_path(str(source/"setup_said.py"))["main"](["--no-open"])==0
        assert len(launched)==1 and not active.exists()
        active.write_bytes(b"\xffcorrupt")
        launched.clear()
        assert runpy.run_path(str(source/"setup_said.py"))["main"](["--no-open"])==0
        assert len(launched)==1 and not active.exists()
        assert any(p.read_bytes()==b"\xffcorrupt" for p in base.glob("previous-*"))
    finally:
        os.chdir(cwd)


def test_prepare_signed_update_checks_setup_before_switch(tmp_path,monkeypatch):
    import sys
    from urllib.error import HTTPError
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    key=Ed25519PrivateKey.generate()
    monkeypatch.setenv("SAID_UPDATE_PUBLIC_KEY",key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex())
    source=tmp_path/"current"
    source.mkdir()
    updates.unpack(package(BASE,BASE),source,"1.2.3")
    candidates=tmp_path/"candidates"
    candidates.mkdir()
    monkeypatch.setenv("SAID_SETUP_SOURCE",str(source))
    monkeypatch.setenv("SAID_SETUP_HOME",str(candidates))
    monkeypatch.setenv("SAID_SETUP_FEATURES","text")
    monkeypatch.setenv("SAID_SETUP_SIGNAL","next")
    monkeypatch.setenv("SAID_SETUP_PYTHON",sys.executable)
    monkeypatch.setattr(updates,"enabled",lambda:True)
    content={**BASE,"pyproject.toml":b'[project]\nversion="9.9.9"',
             "setup_said.py":b"import sys, os\nassert sys.argv[1:]==['--check','--features','text']\nassert os.environ['SAID_SETUP_APPROVED']=='1'\n"}
    content["new/location"]=content.pop("old/test")
    blob=package(content,content)
    def fetch(url,limit):
        if "-from-" in url:
            raise HTTPError(url,404,"Missing delta",None,None)
        assert url.startswith("https://github.com/")
        return key.sign(blob) if url.endswith(".sig") else blob
    monkeypatch.setattr(updates,"fetch",fetch)
    name,pin=updates.prepare("9.9.9")
    assert not (candidates/"next").exists()
    assert (candidates/name/"new/location").read_bytes()==BASE["old/test"]
    assert (source/"old/test").read_bytes()==BASE["old/test"]
    updates.check_prepared(name,pin)
    content["setup_said.py"]=b"raise SystemExit(4)"
    blob=package(content,content)
    import subprocess
    with pytest.raises(subprocess.CalledProcessError):
        updates.prepare("9.9.9")
    assert list(candidates.iterdir())==[candidates/name]
    assert (source/"old/test").read_bytes()==BASE["old/test"]


def test_update_recovery_persists_pause_after_temporary_write_error(tmp_path,monkeypatch):
    from said.core import jobs
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    monkeypatch.setattr(updates,"auto_supported",lambda:True)
    updates.set_auto(True)
    monkeypatch.setenv("SAID_UPDATE_RECOVERY","1")
    write=jobs.write_receipt
    def busy(*args,**kwargs):
        raise OSError("Temporary sharing violation")
    monkeypatch.setattr(jobs,"write_receipt",busy)
    assert not updates.auto_enabled()
    assert not updates.auto_enabled()
    monkeypatch.setattr(jobs,"write_receipt",write)
    assert not updates.auto_enabled()
    assert not updates.auto_enabled()


def test_async_update_publish_failure_is_logged(tmp_path,monkeypatch):
    import threading
    from types import SimpleNamespace
    from said.core import diagnostics
    from said.ui.lifecycle import Lifecycle
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("SAID_DIAGNOSTICS","1")
    stopped=threading.Event()
    owner=Lifecycle(SimpleNamespace(shutdown=stopped.set),None)
    owner.drain=lambda:None
    def fail(*args,**kwargs):
        raise OSError("private C:/Users/Example/private.wav")
    monkeypatch.setattr(updates,"publish",fail)
    owner._finish("release-test","pin")
    assert stopped.wait(4)
    row=next(row for row in diagnostics.overview()["jobs"] if row["kind"]=="software_update")
    assert row["event"]=="error"
    assert "private.wav" not in str(diagnostics.detail(row["job_id"]))


@pytest.mark.parametrize("features", ["text", "speech", "studio"])
def test_setup_checks_pause_dependency_only_in_studio(tmp_path, monkeypatch, features):
    import runpy
    import subprocess
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parents[1]
    launcher = runpy.run_path(str(root / "setup_said.py"))
    monkeypatch.chdir(root)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "version_info", (3, 12, 0))
    def probe(cmd, **kwargs):
        if "-c" in cmd:
            return SimpleNamespace(returncode=int("parselmouth" in cmd[-1]))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(subprocess, "run", probe)
    monkeypatch.setattr(launcher["main"].__globals__["venv"], "create", lambda folder, **k: folder.mkdir(parents=True))
    monkeypatch.setenv("SAID_SETUP_APPROVED", "1")
    args = ["--check", "--features", features]
    if features == "studio":
        with pytest.raises(SystemExit, match="repair"):
            launcher["main"](args)
        assert not list(tmp_path.rglob("ready"))
    else:
        launcher["main"](args)
        assert list(tmp_path.rglob("ready"))
