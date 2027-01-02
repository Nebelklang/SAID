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


def voice_inventory(disc):
    """Recognize speech candidates with the existing path and format evidence."""
    cached=getattr(disc,"_voice_inventory_cache",None)
    if cached is not None:
        return dict(cached[0]),*cached[1:]
    from types import SimpleNamespace
    from ..game.evidence import voice_clip_inventory
    from ..game import telltale_audio, telltale_dialogue, telltale_lipsync, tables
    from collections import defaultdict
    from .project_external import game_candidate
    audio = list(disc.groups.get("audio", ()))
    archive_unread = 0
    references=defaultdict(lambda:defaultdict(set))
    animations=defaultdict(lambda:defaultdict(list))
    metadata_budget=64<<20
    for archive in disc.groups.get("archives", ()):
        if Path(archive[0]).suffix.casefold() not in (".ttarch", ".ttarch2"):
            continue
        try:
            path = _disc_entry_path(disc, archive)
            entries = telltale_audio.archive_index(path)
            _disc_entry_path(disc, archive)
        except (ValueError, RuntimeError, ImportError, OSError):
            archive_unread += 1
            continue
        from ..game.zip_assets import _safe
        archive_locale=tables.TOKENS.get(Path(archive[0]).stem.casefold().rsplit("_",1)[-1])
        if archive_locale:
            for voice_id,member in telltale_lipsync.animation_index(entries).items():
                name=member["name"]
                if _safe(name) and member["size"]<=16<<20:
                    entry=(archive[0]+"!/"+name,archive[1],member["size"],(archive,member))
                    animations[int(voice_id)][archive_locale].append(entry)
        for member in entries:
            name, size = member["name"], member["size"]
            if not _safe(name) or not 0<size<=4000000:
                continue
            suffix=Path(name).suffix.casefold()
            if suffix in (".vox",".wav"):
                audio.append((archive[0]+"!/"+name, archive[1], size, (archive,member)))
            elif suffix==".langdb" and size<=metadata_budget:
                locale=tables.TOKENS.get(Path(name).stem.casefold())
                if not locale:
                    continue
                metadata_budget-=size
                try:
                    document=telltale_dialogue.probe(telltale_audio.read_entry(path,member))
                    _disc_entry_path(disc,archive)
                except (ValueError,RuntimeError,ImportError,OSError):
                    continue
                if document:
                    for resource in document["rows"]:
                        text=resource["text"].strip()
                        if 0<len(text)<=400 and text.isprintable():
                            references[resource["id"]][locale].add(text)
    vox=set()
    for i,entry in enumerate(audio):
        if entry[2]>4000000 or Path(entry[0]).suffix.casefold()!=".vox":
            continue
        if len(entry)==4 or telltale_audio.is_voice_header(read_disc_head(disc,entry,64)):
            vox.add(i)
    assets = [dict(id=i,kind="audio",member=entry[0],container="loose")
              for i,entry in enumerate(audio)
              if entry[2]<=4000000 and (i in vox or game_candidate(entry[0],{"wav"}))]
    context = SimpleNamespace(assets=assets,root_name=disc.path.name,memo={"branches":{}})
    rows = {}
    for claim in voice_clip_inventory(context):
        i=claim["asset"]
        if claim["kind"]=="line":
            rows[i]=dict(id=i,name=Path(audio[i][0]).name)
        elif claim["kind"]=="speaker" and i in rows:
            rows[i]["speaker"]=claim["value"].get("speaker")
    for i,entry in enumerate(audio):
        name=Path(entry[0])
        numbered=len(name.stem)==8 and name.stem.isascii() and name.stem.isdecimal()
        voice_id=int(name.stem) if numbered else None
        # Numbered legacy VOX assets are candidates. A numbered WAV only gains
        # speech evidence through the actual language-resource table.
        if numbered and (i in vox or (name.suffix.casefold()==".wav" and voice_id in references)):
            rows.setdefault(i,dict(id=i,name=name.name))
        if i not in rows:
            continue
        if i in vox:
            rows[i]["codec"]="telltale_vox"
        if numbered and (i in vox or voice_id in references):
            rows[i]["resource_id"]=voice_id
            rows[i]["references"]={lang:next(iter(values)) for lang,values in references.get(voice_id,{}).items()
                                   if len(values)==1}
            rows[i]["reference_conflicts"]=[lang for lang,values in references.get(voice_id,{}).items()
                                            if len(values)>1]
            rows[i]["animation_languages"]=[lang for lang,entries in animations.get(voice_id,{}).items()
                                           if len(entries)==1]
    disc._voice_animations={number:{lang:entries[0] for lang,entries in languages.items() if len(entries)==1}
                            for number,languages in animations.items()}
    texts={name.casefold():(name,identity) for name,identity,size in disc.groups.get("text",())
           if size<=4096 and game_candidate(name,{"txt"})}
    disc._voice_inventory_cache=(dict(sorted(rows.items())),texts,audio,archive_unread)
    return dict(disc._voice_inventory_cache[0]),*disc._voice_inventory_cache[1:]


def _disc_entry_path(disc,entry):
    from ..game.disc import stamp
    from .project_external import _hidden
    name,identity=entry[:2]
    path=Path(_local_path(str(disc.path/name)))
    meta=path.lstat()
    if _hidden(meta) or stamp(meta)!=identity:
        raise ValueError("disc_changed")
    return path


def read_disc_head(disc,entry,limit):
    from ..game.disc import stamp
    path = _disc_entry_path(disc,entry)
    with path.open("rb") as stream:
        before=stamp(os.fstat(stream.fileno()))
        if before[:4]!=entry[1][:4]:
            raise ValueError("disc_changed")
        raw=stream.read(limit)
        if stamp(os.fstat(stream.fileno()))!=before:
            raise ValueError("disc_changed")
    _disc_entry_path(disc,entry)
    return raw


def read_disc_entry(disc,entry,limit):
    from ..review.files import read_stable_bytes
    if len(entry)==4:
        from ..game import telltale_audio
        archive, member=entry[3]
        if entry[2]>limit:
            raise ValueError("voice_length")
        path=_disc_entry_path(disc,archive)
        raw=telltale_audio.read_entry(path,member)
        _disc_entry_path(disc,archive)
        if len(raw)!=entry[2]:
            raise ValueError("disc_changed")
        return raw
    path=_disc_entry_path(disc,entry)
    raw=read_stable_bytes(path,limit=limit)
    _disc_entry_path(disc,entry)
    return raw


def voice_wav(raw, name):
    """Decode only verified native voice containers. Keep all existing WAV bytes."""
    if Path(name).suffix.casefold()==".vox":
        from ..game import telltale_audio
        wav=telltale_audio.decode(raw)
        if len(wav)>16<<20:
            raise ValueError("voice_length")
        return wav
    return raw


class DiscSession:
    def __init__(self, path, output):
        self.lock = threading.Lock()
        self.output = output
        self.edition = None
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

    def _prepare_line(self, raw, source, target, locale, previous=None, *, keep_rejected=False, comparison=None, following=None):
        from ..dialogue.cascade import recognize_recording
        from ..text.print_translation import RejectedPassage, SOURCES, source_key, translate_dialogue
        from .print_workspace import _local_translation, TranslationUnavailable
        if not source:
            source = recognize_recording(self, raw, locale)
        if not target and locale=="de":
            target=source
        if not target:
            try:
                target = _local_translation(self, {"noncommercial": True}, lambda model:
                    translate_dialogue(model, source, SOURCES[source_key(locale)], previous, comparison=comparison, following=following))
                if locale=="en":
                    from ..native.meaning_anchors import spoken_german
                    target = spoken_german(source,target)
                    for key in ("standalone","with_following"):
                        if comparison is not None and key in comparison:
                            comparison[key] = spoken_german(source,comparison[key])
            except TranslationUnavailable as exc:
                if not keep_rejected and isinstance(exc.__cause__, RejectedPassage):
                    raise ValueError("translation_input") from exc
                target = ""
            except (RuntimeError, ValueError, KeyError, ImportError, OSError):
                # Preserve the recognized source even when the translator is offline.
                target = ""
        return source, target

    def _voices(self, disc, data):
        import base64
        if not disc.folder or not self.picker or data.get("revision") != disc.revision:
            raise ValueError("disc_changed")
        if set(data)=={"revision","voices"} and data["voices"]=="release":
            self._asr = self._asr_path = None
            self._print_translator = (None, None)
            return {"released": True}
        if getattr(self,"_voice_revision",None) != disc.revision:
            self._voice_rows,self._voice_texts,self._voice_audio,self._voice_archive_unread = voice_inventory(disc)
            self._voice_ids = list(self._voice_rows)
            self._voice_revision = disc.revision
        audio = self._voice_audio

        def read(entry,limit):
            return read_disc_entry(disc,entry,limit)

        if set(data)=={"revision","voice"}:
            i=data["voice"]
            if type(i) is not int or i not in self._voice_rows:
                raise ValueError("invalid_disc_groups")
            wav=voice_wav(read(audio[i],4000000),audio[i][0])
            result={"wav":base64.b64encode(wav).decode("ascii")}
            if self._voice_rows[i].get("codec")=="telltale_vox":
                from ..game.telltale_lipsync import voice_curve
                try:
                    result["lip_curve"]=voice_curve(wav)
                except ValueError:
                    pass
            return result
        import hashlib
        import sqlite3
        from contextlib import closing
        def legacy_key(i):
            name = audio[i][0]
            stem = name.rsplit(".", 1)[0].casefold()
            identity = (str(disc.path), audio[i], self._voice_texts.get(stem+".txt"),
                        self._voice_texts.get(stem+".de.txt"))
            return hashlib.sha256(repr(identity).encode()).hexdigest()
        def portable_key(i, raw):
            # Bind edits to the relative asset, recording and both sidecars.
            # A renamed installation keeps its edits. Different recordings never share them.
            name = audio[i][0]
            digest = hashlib.sha256(b"said.voice.v2")
            stem = name.rsplit(".", 1)[0].casefold()
            for chunk in (name.encode("utf8"), raw):
                digest.update(hashlib.sha256(chunk).digest())
            for suffix in (".txt", ".de.txt"):
                side = self._voice_texts.get(stem+suffix)
                digest.update(hashlib.sha256(read(side,4096)).digest() if side else bytes(32))
            return digest.hexdigest()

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
            db.execute("CREATE TABLE IF NOT EXISTS portable (name TEXT, id TEXT PRIMARY KEY)")
            db.execute("CREATE INDEX IF NOT EXISTS by_name ON portable(name)")
            return db
        if "line" in data:
            i = data["line"]
            version = data.get("version")
            if (set(data) != {"revision","line","version","source","target","prepare"}
                    or type(i) is not int or i not in self._voice_rows or type(version) is not int
                    or not 0 <= version < 2**62 or data["prepare"] not in ("","en","de","fr","it","ja","ko","zh","es","pt","nl","pl")):
                raise ValueError("invalid_disc_groups")
            def clean(value):
                if not isinstance(value, str) or len(value)>400 or not value.isprintable():
                    raise ValueError("invalid_disc_groups")
                return value.strip()
            source, target = clean(data["source"]), clean(data["target"])
            raw = read(audio[i],4000000)
            if data["prepare"]:
                source, target = self._prepare_line(voice_wav(raw,audio[i][0]), source, target, data["prepare"], keep_rejected=True)
                if read(audio[i],4000000) != raw:
                    raise ValueError("disc_changed")
            source, target = clean(source), clean(target)
            with closing(connect()) as db, db:
                stable = portable_key(i, raw)
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM lines WHERE id=?", (stable,)).fetchone():
                    db.execute("INSERT INTO lines SELECT ?,source,target,version FROM lines WHERE id=?",
                               (stable,legacy_key(i)))
                db.execute("INSERT OR IGNORE INTO portable VALUES (?,?)", (audio[i][0], stable))
                if version:
                    changed = db.execute("UPDATE lines SET source=?, target=?, version=version+1 WHERE id=? AND version=?",
                                         (source,target,stable,version))
                else:
                    changed = db.execute("INSERT OR IGNORE INTO lines VALUES (?,?,?,1)", (stable,source,target))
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
                    i = row["id"]
                    sql = "SELECT source,target,version FROM lines WHERE id=?"
                    stored = None
                    if db.execute("SELECT 1 FROM portable WHERE name=?", (audio[i][0],)).fetchone():
                        stored = db.execute(sql, (portable_key(i,read(audio[i],4000000)),)).fetchone()
                    if not stored:
                        stored = db.execute(sql, (legacy_key(i),)).fetchone()
                    if stored:
                        row.update(zip(("source","target","version"), stored))
        return {"rows":rows,"total":len(self._voice_ids),"archives_unread":self._voice_archive_unread}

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
                self.edition = None
                return result
            disc = self.current
            if disc and not project and "edition" in data:
                if not self.picker or not disc.folder or data.get("revision")!=disc.revision:
                    raise ValueError("disc_changed")
                from .edition_restore import handle_edition
                return handle_edition(self,disc,data)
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
