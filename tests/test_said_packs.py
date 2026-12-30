"""Offline tests for the installed CLI, release format and transaction boundary."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import wave

import pytest

from said.core import packs
from said.core.pack_catalog import PRIVATE_INDEX_SCHEMA, Catalog, HTTPSOnly, PackError, Source, ed25519_verifier
from said.core.provenance import hash_bytes
from said.review.audio import read_audio

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("source", ["folder", "X:/Test"])
def test_profile_cancel_keeps_draft(tmp_path, monkeypatch, source):
    from types import SimpleNamespace
    from threading import Event
    from said.ui import profile_sync, disc_session
    monkeypatch.setattr(profile_sync, "store_path", lambda: tmp_path / "store")
    monkeypatch.setattr(profile_sync, "status", lambda: pytest.fail("stale settings"))
    monkeypatch.setattr(disc_session, "choose", lambda _: "")
    monkeypatch.setattr(disc_session, "confirm_folder", lambda _: None)
    replies = []
    server = SimpleNamespace(browser_projects=SimpleNamespace(read_only=False), retiring=Event())
    handler = SimpleNamespace(server=server, json=replies.append)
    profile_sync.handle(handler, dict(action="install", source=source, key="", pin="a"*64,
                                      ids="example", auto=False))
    assert replies == [{"cancelled": True}]
    assert not (tmp_path / "profile-sync.json").exists()
ENGINE = "engine:demo"
TITLE = "title:demo"
ENGINE_PATH = "games/engines/demo.json"
TITLE_PATH = "games/titles/demo/profile.json"


def test_catalogue_walk_uses_listing_for_files_and_checks_directories(tmp_path, monkeypatch):
    from said.core import pack_catalog

    nested = tmp_path / "sub"
    nested.mkdir()
    (tmp_path / ".git").write_text("gitdir: local")
    site = tmp_path / "site" / "dist"
    site.mkdir(parents=True)
    (site / "page").write_bytes(b"generated")
    for n in range(35):
        (nested / str(n)).write_bytes(b"test")
    checked = []
    original = Path.lstat

    def counted(path):
        checked.append(path)
        return original(path)

    monkeypatch.setattr(Path, "lstat", counted)
    assert pack_catalog.local_files(tmp_path, skip_git=True) == {f"sub/{n}" for n in range(35)}
    assert set(checked) == {tmp_path, nested, site.parent}
    assert {".git", "site/dist/page"} <= pack_catalog.local_files(tmp_path)
    monkeypatch.setattr(pack_catalog, "ENTRY_LIMIT", 4)
    with pytest.raises(PackError):
        pack_catalog.local_files(tmp_path)


def test_catalogue_walk_rejects_reparse_attributes_and_links():
    import stat
    from types import SimpleNamespace
    from said.core import pack_catalog

    for mode, directory, attributes in (
        (stat.S_IFDIR, True, 0x400), (stat.S_IFREG, False, 0x400),
        (stat.S_IFLNK, False, 0), (stat.S_IFIFO, False, 0),
    ):
        info = SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
        with pytest.raises(PackError):
            pack_catalog._plain_entry("example", info, directory)


def release(number=1, parents=(ENGINE,)):
    files = {
        ENGINE_PATH: json.dumps({"number": number}).encode(),
        TITLE_PATH: json.dumps({"inherits": list(parents)}).encode(),
    }
    records = [
        {"id": identifier, "kind": identifier.split(":")[0], "version": number, "path": path,
         "sha256": hash_bytes(files[path]), "size": len(files[path]), "inherits": list(inherits)}
        for identifier, path, inherits in [(ENGINE, ENGINE_PATH, ()), (TITLE, TITLE_PATH, parents)]
    ]
    return records, files


def manifests(records, files, schema="said.profiles.index.v2", **metadata):
    index = json.dumps({"schema": schema, "profiles": records, **metadata}).encode()
    sums = "".join(f"{hash_bytes(data)}  {path}\n" for path, data in
                   sorted({**files, "index.json": index}.items())).encode()
    return index, sums


def write_files(root, files):
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def write_release(root, number=1, parents=(ENGINE,)):
    records, files = release(number, parents)
    index, sums = manifests(records, files)
    write_files(root, {**files, "index.json": index, "SHA256SUMS": sums})
    return hash_bytes(sums)


@pytest.fixture(autouse=True)
def isolate_packs(monkeypatch):
    monkeypatch.delenv("SAID_PACKS_SOURCE", raising=False)
    monkeypatch.delenv("SAID_PACKS_SHA256", raising=False)
    monkeypatch.delenv("SAID_PACKS_PUBLIC_KEY", raising=False)


def test_large_release_index_is_bounded_on_install_and_reopen(tmp_path):
    from said.core import pack_catalog

    source = tmp_path / "source"
    records, files = release()
    empty, _ = manifests(records, files, padding="")
    limit = 16 * 1024**2
    index, sums = manifests(records, files, padding=" " * (limit - len(empty)))
    assert len(index) == limit
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    store = packs.PackStore(tmp_path / "store", source=source, pin=hash_bytes(sums))
    store.install([TITLE])
    assert packs.PackStore(tmp_path / "store").verify()["files"] == 2
    assert pack_catalog._data_limit(TITLE_PATH) == 8 * 1024**2
    with (source / "index.json").open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(PackError, match="Size limit exceeded: index.json"):
        Source(source).catalog(hash_bytes(sums))
    assert store.verify()["release"] == hash_bytes(sums)


def test_catalog_is_pinned_and_resolves_inheritance():
    records, files = release()
    index, sums = manifests(records, files)
    catalog = Catalog(index, sums)
    assert catalog.resolve([TITLE]) == [ENGINE, TITLE]
    assert catalog.select(["game"]) == [ENGINE, TITLE]
    assert catalog.select(["title"]) == [TITLE]
    assert catalog.pin == hash_bytes(sums)
    with pytest.raises(PackError, match="index.json"):
        Catalog(index + b" ", sums)


def test_catalogue_share_conflict(tmp_path, monkeypatch):
    entries, files = release()
    index, sums = manifests(entries, files)
    source = tmp_path / "source"
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    store = packs.PackStore(tmp_path / "store", source=source, pin=hash_bytes(sums))
    original = Path.rename
    attempts = []

    def interrupted(path, target):
        if path.name.startswith(".stage-"):
            attempts.append((path, target))
            if len(attempts) == 1:
                error = PermissionError("busy")
                error.winerror = 5
                raise error
        return original(path, target)

    monkeypatch.setattr(Path, "rename", interrupted)
    store.install([TITLE])
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert store.verify()["ok"]


def test_work_search_uses_indexed_metadata_with_only_title_packs_installed(tmp_path, monkeypatch):
    records, files = release()
    fixture = Path(__file__).with_name("locales") / "ja" / "works.json"
    japanese_title = json.loads(fixture.read_text("utf-8"))["moonlight"]
    for franchise, medium in (("after-hours", "film"), ("moon-set", "series")):
        path = f"bibles/{franchise}/works/moonlight.json"
        files[path] = b"{}"
        records.append({"id": f"bible:{franchise}:work:moonlight", "kind": "bible", "version": 1,
                        "path": path, "sha256": hash_bytes(files[path]), "size": len(files[path]),
                        "work": {"title": "Moonlight", "medium": medium, "aliases": ["Mondlicht", japanese_title],
                                 "original_languages": {"recording": ["en"]},
                                 "editions": {"first-release": "First release"}}})
    index, sums = manifests(records, files, bible_franchises={"after-hours": "After Hours"})
    source = tmp_path / "source"
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    store = packs.PackStore(tmp_path / "store", source=source, pin=hash_bytes(sums))
    store.install([TITLE])
    assert all(item["kind"] != "bible" for item in store.list()["packs"])

    def unexpected_fetch(*args, **kwargs):
        raise AssertionError("Search should read only the installed catalogue")

    monkeypatch.setattr(Source, "catalog", unexpected_fetch)
    assert store.find_works("Mondlicht", limit=1)["total"] == 2
    monkeypatch.setattr(store, "_snapshot", unexpected_fetch)
    result = store.find_works(japanese_title, medium="film")
    assert result["release"] == hash_bytes(sums)
    work, = result["works"]
    assert work["franchise_name"] == "After Hours" and work["work"] == "moonlight"
    assert work["editions"] == {"first-release": "First release"}
    assert work["original_languages"] == {"recording": ["en"]}
    work["original_languages"]["recording"].append("fr")
    assert store.find_works(japanese_title, medium="film")["works"][0]["original_languages"] == {"recording": ["en"]}
    assert store.find_works("Moonlight", medium="game")["works"] == []


def test_numbered_works_match_series_not_substrings_or_volume_numbers(tmp_path):
    records, files = release()
    for slug, title, medium in [
        ("ms-xv", "Moon Song XV", "game"),
        ("ms-xv-side", "Side Story", "series"),
        ("dawn", "Dawn: Moon Song XV", "film"),
        ("ms-xvi", "Moon Song XVI", "game"),
        ("ms-vii-2", "Moon Song VII-2", "game"),
        ("extra", "Moon Song Exvius", "game"),
        ("volume", "Moon Song Tales, Volume 15", "book"),
        ("ms-150", "Moon Song 150", "game"),
        ("ms-015", "Moon Song 015", "game"),
        ("bundle", "Moon Song I & II", "game"),
        ("sequel", "Moon Song III", "game"),
        ("part", "Moon Song IV-2", "game"),
        ("sun-set", "Sun Path 1 & 2 Remake", "game"),
        ("sun-game", "Sun Path 2: Dawn", "game"),
        ("sun-three", "Sun Path III", "game"),
    ]:
        path = f"bibles/moon-song/works/{slug}.json"
        files[path] = b"{}"
        records.append({"id": f"bible:moon-song:work:{slug}", "kind": "bible", "version": 1,
                        "path": path, "sha256": hash_bytes(files[path]), "size": len(files[path]),
                        "work": {"title": title, "medium": medium}})
    index, sums = manifests(records, files, bible_franchises={"moon-song": "Moon Song"})
    source = tmp_path / "source"
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    store = packs.PackStore(tmp_path / "store", source=source, pin=hash_bytes(sums))
    store.install([TITLE])

    def hits(q, medium=None):
        return [r["work"] for r in store.find_works(q, medium=medium)["works"]]

    for query in ("Moon Song XV", "MSXV", "ms 15", "MS１５", "Moon Song 15", "moon song ⅩⅤ"):
        found = hits(query)
        assert found[0] == "ms-xv"
        assert set(found) == {"ms-xv", "ms-xv-side", "dawn"}
        assert hits(query, "film") == ["dawn"]
        assert not hits(query, "book")
    assert hits("MS16") == ["ms-xvi"]
    assert hits("MSXV Dawn") == ["dawn"]
    assert hits("Moon Song 15 Side", "series") == ["ms-xv-side"]
    assert hits("MS15 Exvius") == []
    assert hits("Moon Song 015") == ["ms-015"]
    assert hits("MS7-2") == ["ms-vii-2"]
    assert hits("MS7-5") == []
    assert hits("Moon Song Exvi") == ["extra"]
    assert hits("Moon Song Tales 15") == ["volume"]
    for query in ("Moon Song II", "Moon Song 2", "MS2"):
        assert hits(query) == ["bundle"]
    assert hits("Moon Song I") == ["bundle"]
    assert hits("Moon Song III") == ["sequel"]
    assert hits("MS4-2") == ["part"]
    assert hits("Sun Path II") == ["sun-game", "sun-set"]
    assert hits("Sun Path 2 Remake") == ["sun-set"]


def test_work_metadata_must_be_bound_to_a_bible_work():
    records, files = release()
    records[1]["work"] = {"title": "Other title", "medium": "film"}
    with pytest.raises(PackError, match="belong to a Bible work"):
        Catalog(*manifests(records, files))


def test_private_import_opens_only_the_bound_take_from_a_new_root(tmp_path):
    source, data = tmp_path / "source", tmp_path / "store"
    original, relocated = tmp_path / "original", tmp_path / "relocated"
    take_path = "scene/take.wav"
    wave_path = original / take_path
    wave_path.parent.mkdir(parents=True)
    with wave.open(str(wave_path), "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x10\x00\x20")
    wav = wave_path.read_bytes()
    pcm_hash = read_audio(wave_path)[0]["sha256"]
    records, files = release()
    files[TITLE_PATH] = json.dumps({
        "schema": "said.game.profile.v1", "kind": "title", "profile_id": "demo",
        "build_identity": {"build_id": "demo-build"}, "inherits": [ENGINE],
    }).encode()
    records[-1].update(sha256=hash_bytes(files[TITLE_PATH]), size=len(files[TITLE_PATH]))
    build = "build:demo:demo-build"
    binding_path = "private-builds/demo.json"
    binding = {"schema": "said.private.build.v1", "profile": TITLE, "build_id": "demo-build",
               "take": {"id": "test-take", "path": take_path, "pcm_sha256": pcm_hash}}
    files[binding_path] = json.dumps(binding).encode()
    records.append({"id": build, "kind": "build", "version": 1, "path": binding_path,
                    "size": len(files[binding_path]), "sha256": hash_bytes(files[binding_path]), "inherits": [TITLE]})
    index, sums = manifests(records, files, PRIVATE_INDEX_SCHEMA)
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    assert _cli(data, "install", TITLE, "--source", str(source), expected=1)["error"]["message"] == "Unsupported pack index"
    assert _cli(data, "import-private", build, "--private-source", str(source),
                "--sha256", hash_bytes(sums))["installed"] == 3
    assert _cli(data, "list")["packs"] == []
    source.rename(tmp_path / "offline-source")
    original.rename(relocated)
    opened = _cli(data, "open-private-take", build, "--source-root", str(relocated))
    assert opened["private"] is True
    assert opened["profile"] == TITLE and opened["build_id"] == "demo-build"
    assert opened["take"]["id"] == "test-take" and opened["take"]["sha256"] == pcm_hash
    assert opened["take"]["frames"] == 2 and opened["take"]["sample_rate"] == 48000
    assert Path(opened["take"]["path"]) == relocated / take_path
    assert (relocated / take_path).read_bytes() == wav
    (relocated / take_path).write_bytes(wav[:-1] + b"\x30")
    assert "PCM does not match" in _cli(data, "open-private-take", build, "--source-root",
                                       str(relocated), expected=1)["error"]["message"]

    for field, invalid in [("build_id", "other-build"), ("path", "../escaped.wav")]:
        invalid_binding = {**binding, "take": dict(binding["take"])}
        (invalid_binding if field == "build_id" else invalid_binding["take"])[field] = invalid
        files[binding_path] = json.dumps(invalid_binding).encode()
        records[-1].update(sha256=hash_bytes(files[binding_path]), size=len(files[binding_path]))
        index, sums = manifests(records, files, PRIVATE_INDEX_SCHEMA)
        write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
        assert _cli(data, "import-private", build, "--private-source", str(source),
                    expected=1)["error"]["kind"] == "packs"
        assert _cli(data, "open-private-take", build, "--source-root", str(relocated),
                    expected=1)["error"]["message"].startswith("Private take PCM")


def test_catalog_keeps_site_and_example_files_out_of_pack_selection(tmp_path):
    records, files = release()
    extra = {".gitignore": b"cache/\n", ".github/workflows/pages.yml": b"name: Site\n",
             "site/build.py": b"pass\n", "tools/dubmod.py": b"pass\n",
             "community/dubmods/_examples/example-demo.json": b"{}"}
    # These are repository tooling only. The installer must never copy or run them.
    for name in (
        "tools/bible_inheritance.py", "tools/bible_scope.py",
        "tools/bible_titles.py", "tools/bible_work_ids.py",
        "tools/test_bible_cues.py", "tools/test_bible_inheritance.py",
        "tools/test_bible_scope.py", "tools/test_bible_titles.py",
        "tools/test_bible_transfer.py", "tools/test_bible_work_ids.py",
    ):
        extra[name] = b"raise AssertionError('repository code executed')"
    index, sums = manifests(records, {**files, **extra})
    source, data = tmp_path / "source", tmp_path / "store"
    write_files(source, {**files, **extra, "index.json": index, "SHA256SUMS": sums})
    assert _cli(data, "install", TITLE, "--source", str(source))["installed"] == 2
    assert _cli(data, "verify")["files"] == 2
    assert not any((path / name).exists() for path in (data / "packs/versions").iterdir()
                   for name in extra)

    name = "community/dubmods/_examples/example-demo.json"
    invalid = [{**records[-1], "path": name, "size": len(extra[name]), "sha256": hash_bytes(extra[name])}]
    with pytest.raises(PackError, match="Invalid pack record"):
        Catalog(*manifests(invalid, extra))


@pytest.mark.parametrize("filename", ["extra.exe", "data.pkl", "model.pt", "../escape.json",
                                      "games/nul.json", "model.json:program", "unknown.zip", "tools/unknown.py",
                                      "tools/bible_unknown.py", "tools/test_bible_unknown.py"])
def test_catalog_rejects_forbidden_manifest_paths(filename):
    records, files = release()
    with pytest.raises(PackError, match="Invalid SHA256SUMS|Forbidden file type"):
        Catalog(*manifests(records, {**files, filename: b"bad"}))


def test_missing_parent_and_cycle():
    for parents, message in [(("engine:missing",), "Missing pack"), ((TITLE,), "Inheritance cycle")]:
        with pytest.raises(PackError, match=message):
            Catalog(*manifests(*release(parents=parents)))


def test_https_request_and_signature_hook(monkeypatch):
    index, sums = manifests(*release())
    reads = {"SHA256SUMS": sums, "SHA256SUMS.sig": b"signature", "index.json": index}
    calls = []

    class Opener:
        def open(self, request, timeout):
            assert request.full_url.startswith("https://packs.example/release/")
            assert request.get_method() == "GET"
            assert request.header_items() == [("User-agent", "SAID")]
            assert timeout == 30
            name = request.full_url.rsplit("/", 1)[1]
            calls.append(name)
            return io.BytesIO(reads[name])

    monkeypatch.setattr("said.core.pack_catalog.build_opener", lambda handler: Opener())
    source = Source("https://packs.example/release")

    def reject(signed, signature):
        assert signed == sums and signature == b"signature"
        raise PackError("Bad detached signature")

    with pytest.raises(PackError, match="detached signature"):
        source.catalog(hash_bytes(sums), reject)
    assert calls == ["SHA256SUMS", "SHA256SUMS.sig"]
    calls.clear()
    with pytest.raises(PackError, match="release pin"):
        source.catalog("0" * 64)
    assert calls == ["SHA256SUMS"]
    assert source.catalog(hash_bytes(sums), lambda *_: None).resolve([TITLE]) == [ENGINE, TITLE]
    with pytest.raises(PackError, match="HTTPS"):
        Source("http://packs.example/release")
    with pytest.raises(PackError, match="credentials"):
        Source("https://user:pass@packs.example/release")
    with pytest.raises(PackError, match="HTTPS"):
        HTTPSOnly().redirect_request(None, None, 302, "", {}, "http://packs.example")


def test_ed25519_verifies_exact_manifest():
    ed25519 = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    signer = ed25519.Ed25519PrivateKey.generate()
    key = signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    _, sums = manifests(*release())
    signature = signer.sign(sums)
    verify = ed25519_verifier(key.hex())
    verify(sums, signature)
    with pytest.raises(PackError, match="Invalid detached"):
        verify(sums + b"\n", signature)


@pytest.mark.parametrize("mutation", ["tampered", "unlisted-executable", "missing-parent"])
def test_bad_update_preserves_active_version(tmp_path, mutation):
    source, target = tmp_path / "source", tmp_path / "store"
    pin = write_release(source)
    store = packs.PackStore(target, source=source)
    store.install([TITLE])
    state = (target / "state.json").read_bytes()
    write_release(source, 2, ("engine:missing",) if mutation == "missing-parent" else (ENGINE,))
    if mutation == "tampered":
        (source / ENGINE_PATH).write_bytes(b'{"number": 3}')
    if mutation == "unlisted-executable":
        (source / "extra.exe").write_bytes(b"MZ")
    with pytest.raises(PackError, match={
        "tampered": "Checksum mismatch", "unlisted-executable": "Unlisted source file",
        "missing-parent": "Missing pack",
    }[mutation]):
        store.update()
    assert (target / "state.json").read_bytes() == state
    assert store.verify() == {"ok": True, "release": pin, "files": 2}


def test_installed_extra_file_and_rollback_are_verified(tmp_path):
    source, target = tmp_path / "source", tmp_path / "store"
    pin = write_release(source)
    store = packs.PackStore(target, source=source)
    store.install([TITLE])
    old_engine = Path(store.list()["packs"][0]["path"])
    write_release(source, 2)
    store.update()
    engine = Path(store.list()["packs"][0]["path"])
    extra = engine.with_suffix(".exe")
    extra.write_bytes(b"MZ")
    with pytest.raises(PackError, match="Unlisted installed file"):
        store.verify()
    extra.rename(tmp_path / "extra.exe")
    with pytest.raises(PackError, match="required"):
        store.remove(ENGINE)
    assert store.rollback()["release"] == pin
    assert old_engine == Path(store.list()["packs"][0]["path"])
    assert store.remove(TITLE)["installed"] == 0
    assert store.verify()["files"] == 0
    assert store.rollback()["release"] == pin


def test_catalogue_fixture_stays_out_of_installed_packs(tmp_path):
    source, target = tmp_path / "source", tmp_path / "store"
    records, files = release()
    files["tools/build_index.py"] = b"raise AssertionError('repository-only fixture')"
    files["tools/validate.py"] = b"raise AssertionError('repository-only inventory query')"
    index, sums = manifests(records, files)
    write_files(source, {**files, "index.json": index, "SHA256SUMS": sums})
    store = packs.PackStore(target, source=source, pin=hash_bytes(sums))
    assert store.install([TITLE])["installed"] == 2
    assert store.verify()["files"] == 2
    assert not list(target.rglob("build_index.py"))
    assert not list(target.rglob("validate.py"))


def _cli(data, *args, expected=0, **extra_env):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "SAID_DATA_DIR": str(data), **extra_env}
    done = subprocess.run([sys.executable, "-B", "-m", "said", "packs", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == expected, done.stdout + done.stderr
    return json.loads(done.stdout)


def test_cli_can_move_old_snapshots_aside_without_changing_rollback(tmp_path):
    from said.core.jobs import exclusive_rename_supported

    if not exclusive_rename_supported():
        pytest.skip("This system does not support exclusive snapshot moves")
    source, data = tmp_path / "source", tmp_path / "data"
    first = write_release(source)
    _cli(data, "install", TITLE, "--source", str(source), "--keep-snapshots")
    store = data / "packs"
    old_state = json.loads((store / "state.json").read_bytes())["current"]
    old_files = store / "versions" / old_state["generation"]
    engine_bytes = (old_files / "data" / ENGINE_PATH).read_bytes()
    second = write_release(source, 2)
    _cli(data, "update", "--keep-snapshots")
    third = write_release(source, 3)
    _cli(data, "update", "--keep-snapshots")
    kept = store / "retained-versions" / old_state["generation"]
    assert (kept / "data" / ENGINE_PATH).read_bytes() == engine_bytes
    assert hash_bytes((kept / "SHA256SUMS").read_bytes()) == first
    assert _cli(data, "verify")["release"] == third
    assert _cli(data, "rollback")["release"] == second


def test_hard_exit_before_activation_recovers_on_retry(tmp_path):
    source, data = tmp_path / "source", tmp_path / "data"
    first = write_release(source)
    _cli(data, "install", "--kind", "title", "--source", str(source))
    second = write_release(source, 2)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "SAID_DATA_DIR": str(data)}
    script = """
import os
import sys
from said.core import packs

def stop_before_activation(*args, **kwargs):
    os._exit(73)

packs.write_receipt = stop_before_activation
packs.PackStore(source=sys.argv[1]).update()
"""
    done = subprocess.run([sys.executable, "-B", "-c", script, str(source)], cwd=ROOT, env=env, timeout=30)
    assert done.returncode == 73
    versions = data / "packs" / "versions"
    assert len(list(versions.iterdir())) == 2  # Renamed generation and active release.
    assert _cli(data, "verify")["release"] == first
    assert _cli(data, "update")["release"] == second
    assert len(list(versions.iterdir())) == 2
    assert _cli(data, "rollback")["release"] == first


def test_profile_preferences_are_independent_of_install(tmp_path, monkeypatch):
    from said.ui import profile_sync
    from said.core.jobs import write_receipt
    from types import SimpleNamespace
    monkeypatch.setattr(profile_sync, "store_path", lambda: tmp_path/"packs")
    actions = []
    monkeypatch.setattr(profile_sync, "PackStore", lambda **kw:SimpleNamespace(
        list=lambda:dict(packs=[dict(id="title:demo")],rollback=True,release="current"),
        update=lambda:actions.append("update") or dict(changed=False),
        rollback=lambda:actions.append("rollback")))
    with pytest.raises(ValueError):
        profile_sync.sync({"action":"set_auto","auto":True})
    write_receipt(tmp_path/"profile-sync.json",{"source":"https://raw.githubusercontent.com/Nebelklang/said-profiles/main","key":"a"*64,"auto":False})
    assert profile_sync.status()["configured"]
    profile_sync.sync({"action":"set_auto","auto":True})
    assert profile_sync.status()["enabled"] and not actions
    profile_sync.startup()
    assert actions==["update"]
    profile_sync.sync({"action":"set_auto","auto":False})
    profile_sync.startup()
    assert actions==["update"]
    profile_sync.sync({"action":"update"})
    assert actions==["update","update"] and not profile_sync.status()["enabled"]
    profile_sync.sync({"action":"set_auto","auto":True})
    profile_sync.sync({"action":"rollback"})
    assert actions[-1]=="rollback" and not profile_sync.status()["enabled"]


def test_signed_profiles_update_rollback_and_failure_log(tmp_path,monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from said.ui import profile_sync, disc_session
    from said.core import diagnostics
    signer=Ed25519PrivateKey.generate()
    key=signer.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()
    source=tmp_path/"source"
    data=tmp_path/"data"
    monkeypatch.setenv("SAID_DATA_DIR",str(data))
    monkeypatch.setenv("SAID_DIAGNOSTICS","1")
    monkeypatch.setattr(disc_session,"choose",lambda _:str(source))
    def publish(number):
        pin=write_release(source,number)
        (source/"SHA256SUMS.sig").write_bytes(signer.sign((source/"SHA256SUMS").read_bytes()))
        return pin
    initial=publish(1)
    profile_sync.sync(dict(action="install",source="folder",key=key,pin="",ids=TITLE,auto=True))
    assert profile_sync.status()["release"]==initial
    newer=publish(2)
    profile_sync.startup()
    assert profile_sync.status()["release"]==newer
    publish(3)
    (source/"SHA256SUMS.sig").write_bytes(bytes(64))
    profile_sync.startup()
    assert profile_sync.status()["release"]==newer and profile_sync.status()["result"]=="failed"
    events=diagnostics.overview()["jobs"]
    assert any(row["kind"]=="profile_update" and row["event"]=="error" for row in events)
    profile_sync.sync({"action":"rollback"})
    assert profile_sync.status()["release"]==initial and not profile_sync.status()["enabled"]
    assert packs.PackStore().verify()["release"]==initial
