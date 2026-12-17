"""One local game source per authenticated browser session."""
from said._display_copy import messages as _said_display_copy
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from ..core.model_setup import _local_path
from ..game.disc import Disc, checked_name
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
        info = BrowseInfo(title="SAID   ·   Game folder / Steam appmanifest (.acf) / Disc image (ISO, CSO, CUE)", flags=0x4250)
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


def _steam_install(manifest):
    """Read only top-level fields of a standard local Steam AppState."""
    match = re.fullmatch(r"appmanifest_([0-9]{1,12})\.acf", manifest.name, re.I)
    if not match or manifest.parent.name.casefold() != "steamapps":
        raise ValueError("steam_manifest")
    with manifest.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("steam_manifest")
    lines = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    if len(lines) < 5 or lines[0].casefold() != '"appstate"' or lines[1] != "{":
        raise ValueError("steam_manifest")
    fields = {}
    depth = 1
    for line in lines[2:]:
        if not depth:
            raise ValueError("steam_manifest")
        if line in ("{", "}"):
            depth += 1 if line == "{" else -1
        elif depth == 1:
            pair = re.fullmatch(r'"(appid|installdir)"\s+"([^"]+)"', line, re.I)
            if pair:
                key = pair[1].casefold()
                if key in fields:
                    raise ValueError("steam_manifest")
                fields[key] = pair[2]
    folder = fields.get("installdir", "")
    if depth or fields.get("appid") != match[1] or not folder or "/" in folder:
        raise ValueError("steam_manifest")
    checked_name(folder)
    target = Path(_local_path(str(manifest.parent / "common" / folder)))
    if not target.is_dir():
        raise ValueError("steam_manifest")
    return target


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
        if path.suffix.casefold() == ".acf" and path.is_file():
            try:
                path = _steam_install(path)
            except (OSError, ValueError) as exc:
                raise ValueError("steam_manifest") from exc
        if not path.name:
            raise ValueError("disc_root")
        if path.is_dir():
            # Never recursively scan a whole Steam library as one title.
            name = path.name.casefold()
            if ((name == "common" and path.parent.name.casefold() == "steamapps")
                    or (name == "steamapps" and (path / "common").is_dir())
                    or (path / "steamapps" / "common").is_dir()):
                raise ValueError("steam_library")
        return Disc(path, self.output, GameCatalog._signatures)

    def _prepare_line(self, raw, source, target, locale):
        import io
        import wave
        from ..game.disc import stamp as stamp_asr
        from ..core.model_setup import configured_faster_whisper_directory
        from ..dialogue.local_asr import LocalFasterWhisper
        from ..text.print_translation import SOURCES, source_key
        from .print_workspace import _local_translation, TranslationUnavailable
        if not source:
            path = configured_faster_whisper_directory()
            if not path:
                raise ValueError("speech_setup")
            try:
                with wave.open(io.BytesIO(raw)) as stream:
                    duration = stream.getnframes() / stream.getframerate()
                    if not 1 <= duration <= 15:
                        raise ValueError("voice_length")
                identity = (path, stamp_asr((Path(path)/"model.bin").stat()))
                if getattr(self, "_asr_path", None) != identity:
                    self._asr = LocalFasterWhisper(path, device="cpu", compute_type="int8", cpu_threads=4)
                    self._asr_path = identity
                spans, info = self._asr.model.transcribe(io.BytesIO(raw), language=None,
                    vad_filter=True, condition_on_previous_text=False, beam_size=3)
                if info.language != locale or info.language_probability < .5:
                    raise ValueError("voice_language")
                source = " ".join(s.text.strip() for s in spans if s.no_speech_prob < .6 and s.avg_logprob > -1).strip()
                if not source:
                    raise ValueError("no_speech")
            except (wave.Error, EOFError, ZeroDivisionError, ImportError) as error:
                raise ValueError("speech_setup") from error
        if not target:
            try:
                target = _local_translation(self, {"noncommercial": True}, lambda model:
                    model.translate([source], source_language=SOURCES[source_key(locale)])[source])
                if locale=="en":
                    from ..native.meaning_anchors import spoken_german
                    target = spoken_german(source,target)
            except (TranslationUnavailable, RuntimeError, ValueError, KeyError, ImportError, OSError):
                target = ""
        return source, target

    def _voices(self, disc, data):
        import base64
        from types import SimpleNamespace
        from ..game.disc import stamp
        from ..game.evidence import voice_clip_inventory
        from ..review.files import read_stable_bytes
        from .project_external import game_candidate, _hidden
        if not disc.folder or not self.picker or data.get("revision") != disc.revision:
            raise ValueError("disc_changed")
        if set(data)=={"revision","voices"} and data["voices"]=="release":
            self._asr = self._asr_path = None
            self._print_translator = (None, None)
            return {"released": True}
        audio = disc.groups.get("audio", ())
        if getattr(self,"_voice_revision",None) != disc.revision:
            assets = [dict(id=i,kind="audio",member=name,container="loose")
                      for i,(name,_,size) in enumerate(audio)
                      if size<=4000000 and game_candidate(name,{"wav"})]
            context = SimpleNamespace(assets=assets,root_name=disc.path.name,memo={"branches":{}})
            rows = {}
            for claim in voice_clip_inventory(context):
                i = claim["asset"]
                if claim["kind"]=="line":
                    rows[i] = dict(id=i,name=Path(audio[i][0]).name)
                elif claim["kind"]=="speaker" and i in rows:
                    rows[i]["speaker"] = claim["value"].get("speaker")
            self._voice_texts = {name.casefold():(name,identity) for name,identity,size in disc.groups.get("text",())
                                 if size<=4096 and game_candidate(name,{"txt"})}
            self._voice_rows = rows
            self._voice_ids = list(rows)
            self._voice_revision = disc.revision

        def read(entry,limit):
            name,identity = entry[:2]
            path = Path(_local_path(str(disc.path/name)))
            meta = path.lstat()
            if _hidden(meta) or stamp(meta)!=identity:
                raise ValueError("disc_changed")
            raw = read_stable_bytes(path,limit=limit)
            if stamp(path.lstat())!=identity:
                raise ValueError("disc_changed")
            return raw

        if set(data)=={"revision","voice"}:
            i=data["voice"]
            if type(i) is not int or i not in self._voice_rows:
                raise ValueError("invalid_disc_groups")
            return {"wav":base64.b64encode(read(audio[i],4000000)).decode("ascii")}
        import hashlib
        import sqlite3
        from contextlib import closing
        def key(i):
            name = audio[i][0]
            stem = name.rsplit(".", 1)[0].casefold()
            identity = (str(disc.path), audio[i], self._voice_texts.get(stem+".txt"),
                        self._voice_texts.get(stem+".de.txt"))
            return hashlib.sha256(repr(identity).encode()).hexdigest()
        def connect():
            root = Path(_local_path(str(self.output), destination=True))
            root.mkdir(parents=True, exist_ok=True)
            file = root / "dialogues.sqlite3"
            for suffix in ("","-journal","-wal","-shm"):
                item = Path(str(file)+suffix)
                if os.path.lexists(item):
                    _local_path(str(item))
                    if item.stat().st_nlink != 1 or not item.is_file():
                        raise ValueError("storage_error")
            db = sqlite3.connect(file)
            db.execute("CREATE TABLE IF NOT EXISTS lines (id TEXT PRIMARY KEY, source TEXT, target TEXT, version INTEGER)")
            return db
        if "line" in data:
            i = data["line"]
            version = data.get("version")
            if (set(data) != {"revision","line","version","source","target","prepare"}
                    or type(i) is not int or i not in self._voice_rows or type(version) is not int
                    or not 0 <= version < 2**62 or data["prepare"] not in ("","en","fr","ja","ko","zh")):
                raise ValueError("invalid_disc_groups")
            def clean(value):
                if not isinstance(value, str) or len(value)>400 or not value.isprintable():
                    raise ValueError("invalid_disc_groups")
                return value.strip()
            source, target = clean(data["source"]), clean(data["target"])
            raw = read(audio[i],4000000)
            if data["prepare"]:
                source, target = self._prepare_line(raw, source, target, data["prepare"])
                if read(audio[i],4000000) != raw:
                    raise ValueError("disc_changed")
            source, target = clean(source), clean(target)
            with closing(connect()) as db, db:
                if version:
                    changed = db.execute("UPDATE lines SET source=?, target=?, version=version+1 WHERE id=? AND version=?",
                                         (source,target,key(i),version))
                else:
                    changed = db.execute("INSERT OR IGNORE INTO lines VALUES (?,?,?,1)", (key(i),source,target))
                if not changed.rowcount:
                    raise ValueError("line_conflict")
            return dict(source=source,target=target,version=version+1)
        offset = data.get("voices")
        if type(offset) is not int or not 0<=offset<=len(self._voice_ids):
            raise ValueError("invalid_disc_groups")
        rows=[]
        for i in self._voice_ids[offset:offset+50]:
            row=self._voice_rows[i].copy()
            stem=audio[i][0].rsplit(".",1)[0].casefold()
            for field,suffix in (("source",".txt"),("target",".de.txt")):
                entry=self._voice_texts.get(stem+suffix)
                if entry:
                    try:
                        value=read(entry,4096).decode("utf-8-sig").strip()
                        if 0<len(value)<=400 and value.isprintable():
                            row[field]=value
                    except UnicodeError:
                        pass
            rows.append(row)
        if rows and (self.output / "dialogues.sqlite3").exists():
            with closing(connect()) as db:
                for row in rows:
                    stored = db.execute("SELECT source,target,version FROM lines WHERE id=?", (key(row["id"]),)).fetchone()
                    if stored:
                        row.update(zip(("source","target","version"), stored))
        return {"rows":rows,"total":len(self._voice_ids)}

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
            if disc and not project and ("line" in data or set(data) in ({"revision","voices"},{"revision","voice"})):
                import sqlite3
                try:
                    return self._voices(disc,data)
                except sqlite3.Error as error:
                    raise ValueError("storage_error") from error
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
