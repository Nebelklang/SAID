"""Font packages are optional and project data never grants download permission."""
import io
import threading
from hashlib import sha256
from types import SimpleNamespace
import pytest

from said.game import print_fonts
from said.ui.lifecycle import Lifecycle
from said.ui.media_setup import MediaSetup


def test_font_local_only(tmp_path, monkeypatch):
    monkeypatch.delenv("SAID_OFFLINE", raising=False)
    monkeypatch.setattr(print_fonts, "directory", lambda: tmp_path)
    projects = SimpleNamespace(read_only=False)
    server = SimpleNamespace(device=False, retiring=threading.Event(), browser_projects=projects)
    handler = SimpleNamespace(server=server, client_address=("127.0.0.1", 1),
                              json=lambda data, status=200: data if "ticket" in data else status)
    owner = Lifecycle(server, None)
    owner.media = MediaSetup(tmp_path)
    calls = []
    monkeypatch.setattr(owner.media, "enqueue", calls.append)
    data = dict(action="offer_font", font="kalam-bold", revision=print_fonts.REVISION)
    def send(**extra):
        return owner.handle(handler, data | extra)
    server.device = True
    assert send() == 403
    server.device = False
    handler.client_address = ("192.0.2.1", 1)
    assert send() == 403
    handler.client_address = ("127.0.0.1", 1)
    projects.read_only = True
    assert send() == 403
    projects.read_only = False
    server.retiring.set()
    assert send() == 403
    server.retiring.clear()
    assert send(font="../example") == send(font=[]) == send(revision="old") == send(url="") == 400
    owner.media.online = False
    assert send() == 409
    assert calls == []
    owner.media.online = True
    ticket = send()["ticket"]
    assert send(action="install_font") == 400
    assert send(action="install_font", ticket=ticket, font="kalam-regular") == 409
    assert send(action="install_font", ticket=ticket) == 200
    assert send(action="install_font", ticket=ticket) == 409
    assert calls == ["font:kalam-bold"]


def test_download_verifies_both_files(tmp_path, monkeypatch):
    key = "test-regular"
    payload = b"example"
    notice = b"license"
    monkeypatch.setattr(print_fonts, "directory", lambda: tmp_path)
    monkeypatch.setitem(print_fonts.CATALOG, key, ("Test-Regular.ttf",
                        sha256(payload).hexdigest(), sha256(notice).hexdigest()))
    replies = iter([b"unexpected", notice, b"wrong", payload])
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(next(replies)))
    monkeypatch.setenv("SAID_OFFLINE", "1")
    with pytest.raises(RuntimeError):
        print_fonts.install(key)
    monkeypatch.delenv("SAID_OFFLINE")
    for _ in range(2):
        with pytest.raises(OSError):
            print_fonts.install(key)
        assert not list(tmp_path.glob("*.ttf"))
    print_fonts.install(key)
    assert key in print_fonts.installed()
    file = tmp_path / "Test-Regular.ttf"
    file.write_bytes(b"damaged file")
    assert key not in print_fonts.installed()
    with pytest.raises(OSError):
        print_fonts.install(key)
    assert file.read_bytes() == b"damaged file"
