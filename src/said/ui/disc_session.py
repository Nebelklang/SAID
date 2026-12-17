"""One local game source per authenticated browser session."""
from said._display_copy import messages as _said_display_copy
import os
import subprocess
import sys
import threading
from pathlib import Path

from ..core.model_setup import _local_path
from ..game.disc import Disc
from .games import GameCatalog

_DIALOG = """
import sys, tkinter
from tkinter import filedialog
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
try:
    if sys.argv[1] == "folder":
        path = filedialog.askdirectory(parent=root, mustexist=True)
    elif sys.argv[1] == "addon":
        path = filedialog.askopenfilename(parent=root, title="SAID · Add-on", filetypes=[("SAID", "*.json *.said-addon")])
    elif sys.argv[1] == "module":
        path = filedialog.askopenfilename(parent=root, title="SAID · WebAssembly", filetypes=[("WebAssembly", "*.wasm")])
    elif sys.argv[1] == "source":
        path = filedialog.askopenfilename(parent=root, title="SAID · Input")
    elif sys.argv[1] == "output":
        path = filedialog.asksaveasfilename(parent=root, title="SAID · New file", defaultextension=".bin",
                                           filetypes=[("Binary", "*.bin"), ("ZIP", "*.zip"), ("WAV", "*.wav"),
                                                      ("PCM", "*.pcm"), ("DUB1", "*.dub1")])
    elif sys.argv[1] == "xa_studio":
        path = filedialog.askopenfilename(parent=root, title="SAID · DASH2-Studio", filetypes=[("DASH2-Studio ZIP", "*.zip")])
    elif sys.argv[1] == "xa":
        path = filedialog.askopenfilename(parent=root, filetypes=[("PCM WAV", "*.wav")])
    elif sys.argv[1] == "media":
        path = filedialog.askopenfilename(parent=root, title="SAID · Audio / Video",
                                          filetypes=[("Audio / Video", "*.mkv *.mp4 *.mov *.webm *.bik *.bk2 *.bik2 *.m4b *.m4a *.mp3 *.wav *.flac *.ogg *.opus")])
    elif sys.argv[1] == "sound":
        path = filedialog.askopenfilename(parent=root, filetypes=[("Audio / Video", sys.argv[2])])
    else:
        path = filedialog.askopenfilename(parent=root, filetypes=[("ISO / CSO / CUE", "*.iso *.cso *.cue"), ("*", "*")])
    print(path, end="")
finally:
    root.destroy()
"""


def _choose_game():
    """One local shell tree for folders and images, on a dedicated STA thread."""
    import ctypes as c
    from ctypes import wintypes as w

    class BrowseInfo(c.Structure):
        _fields_ = [("owner", w.HWND), ("root", c.c_void_p), ("display", w.LPWSTR),
                    ("title", w.LPCWSTR), ("flags", w.UINT), ("callback", c.c_void_p),
                    ("parameter", w.LPARAM), ("image", c.c_int)]

    shell = c.WinDLL("shell32")
    ole = c.OleDLL("ole32")
    shell.SHBrowseForFolderW.argtypes = [c.POINTER(BrowseInfo)]
    shell.SHBrowseForFolderW.restype = c.c_void_p
    shell.SHGetPathFromIDListEx.argtypes = [c.c_void_p, w.LPWSTR, w.DWORD, w.DWORD]
    ole.CoTaskMemFree.argtypes = [c.c_void_p]
    ole.CoTaskMemFree.restype = ole.CoUninitialize.restype = None
    ole.CoInitializeEx(None, 2)
    try:
        # BIF_USENEWUI | BIF_NONEWFOLDERBUTTON | BIF_BROWSEINCLUDEFILES
        info = BrowseInfo(title="SAID   ·   Game folder / Disc image (ISO, CSO, CUE)", flags=0x4250)
        pidl = shell.SHBrowseForFolderW(c.byref(info))
        if not pidl:
            return ""
        try:
            path = c.create_unicode_buffer(32768)
            if not shell.SHGetPathFromIDListEx(pidl, path, len(path), 0):
                raise ValueError("disc_picker_failed")
            return path.value
        finally:
            ole.CoTaskMemFree(pidl)
    finally:
        ole.CoUninitialize()


def choose(kind):
    if kind == "game":
        try:
            return _choose_game()
        except (OSError, AttributeError) as exc:
            raise ValueError("disc_picker_failed") from exc
    from .media_preview import extensions
    patterns = [" ".join("*"+ext for ext in sorted(extensions()))] if kind == "sound" else []
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", _DIALOG, kind, *patterns],
                          capture_output=True, timeout=600, encoding="utf-8", check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("disc_picker_failed") from exc
    if proc.returncode:
        raise ValueError("disc_picker_failed")
    return proc.stdout


class DiscSession:
    def __init__(self, path, output):
        self.lock = threading.Lock()
        self.output = output
        self.play_ticket = None
        self.play_process = None
        self.xa_saved = None
        self.xa_studio = None
        self.xa_files = {}
        self.xa_preview = None
        self.picker = os.name == "nt" and not getattr(sys, "frozen", False)
        self.current = self.open(Path(path).absolute()) if path else None

    def open(self, path):
        # A manually selected CUE can live under a relocated Windows library.
        # Resolve local directory junctions once. Never follow links from the CUE.
        if os.name == "nt" and path.suffix.lower() == ".cue" and path.is_absolute():
            from ctypes import windll
            parent = Path(path.anchor)
            for part in path.parts[1:-1]:
                if len(parent.drive) != 2 or windll.kernel32.GetDriveTypeW(str(parent.anchor)) not in (2, 3):
                    raise ValueError("disc_root")
                parent /= part
                if parent.is_junction():
                    parent = Path(os.readlink(parent).removeprefix("\\\\?\\"))
                    if not parent.is_absolute() or len(parent.drive) != 2:
                        raise ValueError("disc_root")
                elif parent.is_symlink():
                    raise ValueError("disc_root")
            path = parent / path.name
        path = Path(_local_path(str(path)))
        if not path.name:
            raise ValueError("disc_root")
        return Disc(path, self.output, GameCatalog._signatures)

    def describe(self):
        disc = self.current
        if not disc:
            raise KeyError("disc")
        return disc.describe()

    def action(self, data, *, project=False):
        if not self.lock.acquire(False):
            raise ValueError("disc_busy")
        try:
            if not isinstance(data, dict) or not data:
                raise ValueError("invalid_disc_groups")
            if not project and self.picker and set(data) == {"pick"} and data["pick"] in ("image", "folder", "game"):
                path = choose(data["pick"])
                if not path:
                    return {"cancelled": True}
                disc = self.open(Path(path))
                if data["pick"] != "game" and disc.folder != (data["pick"] == "folder"):
                    raise ValueError("disc_changed")
                result = disc.describe()
                self.play_ticket = None
                self.xa_saved = None
                self.xa_files.clear()
                self.xa_preview = None
                self.current = disc
                return result
            disc = self.current
            if not disc or set(data) != {"revision", "groups"} or data["revision"] != disc.revision:
                raise ValueError("disc_changed")
            groups = data["groups"]
            if not project:
                result = disc.extract(groups)
                if disc.folder and "text" in groups:
                    from .project_external import CUES, GAME_TEXT, game_candidate
                    result["game_text"] = sum(game_candidate(name, GAME_TEXT)
                                              for name, _, _ in disc.groups["text"])
                    result["captions"] = sum(game_candidate(name, CUES)
                                             for name, _, _ in disc.groups["text"])
                return result
            if groups == [] and disc.psx:
                disc.verify()
                return {**disc.details, "groups": [], "reference_only": True}
            if (not isinstance(groups, list) or not all(isinstance(k, str) for k in groups)
                    or tuple(sorted(groups)) not in disc.finished):
                raise ValueError("invalid_disc_groups")
            disc.verify()
            return {**disc.details, "groups": sorted(groups)}
        finally:
            self.lock.release()


_FOLDER_PROMPT = _said_display_copy['ui.disc_session.message_1']
_FOLDER_TITLE = _said_display_copy['ui.disc_session.message_2']


def confirm_folder(value):
    """Confirm a pasted path on the host before inspecting any part of it."""
    import re
    from ctypes import windll

    if (os.name != "nt" or not isinstance(value, str) or len(value) > 400
            or not value.isprintable() or not re.fullmatch(r"[a-zA-Z]:[\\/][^:*?\"<>|]+", value)
            or ".." in Path(value).parts or any(not p.strip() or p.rstrip(". ") != p
                                              for p in Path(value).parts[1:])):
        raise ValueError("Invalid local folder")
    # Standard Yes/No, default No. The host sees the exact proposed root.
    if windll.user32.MessageBoxW(None, _FOLDER_PROMPT + value, _FOLDER_TITLE, 0x124) != 6:
        return None
    return value
