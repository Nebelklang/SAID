"""Private selective import from a single registered disc. Never mount or run files."""
from said._display_copy import messages as _said_display_copy
import hashlib
import os
import re
import shutil
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from ..core.jobs import _while_shared, rename_exclusive, write_receipt
from ..core.pack_catalog import DEVICE_NAME, plain_path
from .disc_iso import MAX_ENTRIES, iter_files, read_at

GROUPS = {
    "audio": (_said_display_copy['game.disc.message_1'], "wav wave vag at3 aa3 atrac oma adx ahx hca xma xwma xwb xsb fsb fev bnk wem awb acb at9 ogg opus mp3 aac flac vpk ss2 int str dsp sad xwb2 vox aud"),
    "video": (_said_display_copy['game.disc.message_2'], "bik bk2 pmf pss mpg mpeg m2v m2ts mp4 sfd pam psmf usm wmv mve"),
    "text": (_said_display_copy['game.disc.message_3'], "txt srt vtt ass xml csv tsv po xlf xliff resx json gxt gxt2 loc locres lng lang sub landb langdb dlog dlg"),
    "textures": (_said_display_copy['game.disc.message_4'], "dds tm2 gim gtf png jpg jpeg bmp tga pvr txd xtx d3dtx"),
    "archives": (_said_display_copy['game.disc.message_5'], "pak arc archive cpk afs big dat idx bin img rpf pck pac psarc vfs wad zip cab ttarch ttarch2"),
    "animation": ("Animation / Lip-Sync", "anm chore ptable"),
}
EXT = {ext: group for group, (_, names) in GROUPS.items() for ext in names.split()}


def checked_name(name):
    parts = name.split("/")
    if len(parts) > 32 or len(name) > 1024:
        raise ValueError("unsafe_disc_path")
    for p in parts:
        if (not p or len(p) > 255 or p[-1] in " ." or re.search(r'[\\:*?"<>|\x00-\x1f]', p)
                or DEVICE_NAME.fullmatch(p.split(".")[0].rstrip()) or re.fullmatch(r"(?i)(?:conin[$]|conout[$]|(?:com|lpt)[¹²³])", p.split(".")[0].rstrip())):
            raise ValueError("unsafe_disc_path")
    return unicodedata.normalize("NFC", name).casefold()


def stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@contextmanager
def source(path, expected):
    if stamp(plain_path(path)) != expected:
        raise ValueError("disc_changed")
    with path.open("rb") as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), path.stat()):
            raise ValueError("disc_changed")
        size = expected[2]
        magic = read_at(stream, 0, 4)
        if magic == b"CISO":
            from .disc_cso import CsoReader
            logical = CsoReader(stream, size)
            yield logical, logical.size, "CSO"
        else:
            yield stream, size, "ISO"
        if stamp(plain_path(path)) != expected or not os.path.samestat(os.fstat(stream.fileno()), path.stat()):
            raise ValueError("disc_changed")


GOALS = {"audio": ["dub", "voice", "sync"], "video": ["dub", "sync", "subtitles"],
         "text": ["text", "translate", "subtitles", "dub"], "textures": ["texture"],
         "archives": [], "animation": []}


def walk(root):
    todo = [root]
    seen = 0
    while todo:
        current = todo.pop()
        plain_path(current, directory=True)
        with os.scandir(current) as listing:
            for item in listing:
                seen += 1
                if seen > MAX_ENTRIES:
                    raise ValueError("invalid_disc_entry")
                path = Path(item.path)
                name = path.relative_to(root).as_posix()
                checked_name(name)
                directory = item.is_dir(follow_symlinks=False)
                identity = stamp(plain_path(path, directory=directory))
                if directory:
                    todo.append(path)
                else:
                    yield name, identity, identity[2]


def catalogue(stream, size, kind, signatures=None):
    if size < 17*2048 or size > 256*1024**3:
        raise ValueError("unsupported_disc_size")
    from .disc_xbox import has_signature
    from .disc_xbox import iter_files as xbox_files
    if kind == "ISO" and has_signature(stream, size):
        entries, kind = xbox_files(stream, size), "XDVDFS"
    else:
        entries = iter_files(stream, size)
    return index(entries, kind, stream=stream, size=size, signatures=signatures)


def index(entries, kind, *, stream=None, size=None, root=None, signatures=None):
    from .disc_metadata import inspect
    table = {}
    total = 0
    groups = {}
    dirs = set()
    for path, offset, count in entries:
        name = checked_name(path)
        if (name in table or name in dirs or len(table) >= MAX_ENTRIES
                or (stream is not None and (min(count, offset) < 0 or offset+count > size))):
            raise ValueError("invalid_disc_entry")
        for parent in Path(name).parents:
            if parent.as_posix() in table:
                raise ValueError("invalid_disc_entry")
            dirs.add(parent.as_posix())
        table[name] = offset, count, path
        total += count
        if size is not None and total > size:
            raise ValueError("invalid_disc_entry")
        if not count or name in {"umd_data.bin", "ps3_game/usrdir/eboot.bin", "psp_game/sysdir/eboot.bin",
                                "psp_game/sysdir/boot.bin"} or name.startswith(("ps3_update/", "$systemupdate/")):
            continue
        group = "audio" if kind == "PSX CUE" and name.endswith(".xa") else EXT.get(Path(name).suffix[1:])
        if group:
            groups.setdefault(group, []).append((path, offset, count))
    def read(marker):
        offset, count, path = table[marker]
        if count > 1024**2:
            return b""
        if stream is not None:
            return read_at(stream, offset, count)
        with (root/path).open("rb") as f:
            if stamp(os.fstat(f.fileno()))[:4] != offset[:4] or stamp(plain_path(root/path)) != offset:
                raise ValueError("disc_changed")
            return f.read(count)

    return inspect(table, read, signatures), kind, len(table), groups


class Disc:
    def __init__(self, path, root, signatures=None):
        self.path, self.root = Path(path).absolute(), Path(root).absolute()
        self.lock = threading.Lock()
        self.folder = self.path.is_dir()
        self.expected = stamp(plain_path(self.path, directory=self.folder))
        self.revision = uuid4().hex
        self.signatures = signatures
        self.psx = None
        if self.folder:
            meta, self.kind, self.count, self.groups = self.scan()
        elif self.path.suffix.lower() == ".cue":
            from .disc_psx import open_cue
            with open_cue(self.path) as (stream, profile):
                self.psx = profile
                meta, self.kind, self.count, self.groups = index(
                    stream.entries(profile["serial"]), "PSX CUE", stream=stream, size=stream.size)
                if meta[0] != "PlayStation":
                    raise ValueError("invalid_psx_disc")
                meta = ("PlayStation", profile["display_name"], profile["edition"], "profile")
        else:
            with source(self.path, self.expected) as (stream, size, kind):
                meta, self.kind, self.count, self.groups = catalogue(stream, size, kind, signatures)
        self.platform, title, edition, basis = meta
        self.details = {"platform": self.platform, "title": title or self.path.stem[:160],
                            "edition": edition, "title_basis": basis if title else "filename",
                            "name": self.path.name, "source_kind": "folder" if self.folder else "image",
                            "revision": self.revision}
        if self.psx:
            self.details.update(profile_id=self.psx["profile_id"], serial=self.psx["serial"],
                                track_sha256=list(self.psx["hashes"]))
        self.finished = {}

    @contextmanager
    def _image(self):
        if self.psx:
            from .disc_psx import open_cue
            with open_cue(self.path) as (stream, profile):
                if profile != self.psx:
                    raise ValueError("disc_changed")
                yield stream
        else:
            with source(self.path, self.expected) as (stream, _, _):
                yield stream

    def scan(self):
        return index(sorted(walk(self.path)), "Folder", root=self.path, signatures=self.signatures)

    def verify(self, *, opening=False):
        if stamp(plain_path(self.path, directory=self.folder)) != self.expected:
            raise ValueError("disc_changed")
        if self.psx and not opening:
            with self._image():
                pass
        if self.folder:
            meta, _, count, groups = self.scan()
            if count != self.count or groups != self.groups or meta[0] != self.platform:
                raise ValueError("disc_changed")

    def free(self):
        target = self.root
        while not target.exists() and target != target.parent:
            target = target.parent
        return shutil.disk_usage(target).free

    def describe(self):
        telltale_archives=sum(Path(name).suffix.casefold() in (".ttarch",".ttarch2")
                              for name,_,_ in self.groups.get("archives",()))
        return {**self.details, "format": self.kind, "files": self.count,
                **({"telltale_archives":telltale_archives} if telltale_archives else {}),
                "free_bytes": self.free(), "groups": [
                    {"id": k, "goals": GOALS[k], "label": GROUPS[k][0], "files": len(v), "bytes": sum(x[2] for x in v)}
                    for k,v in sorted(self.groups.items())]}

    def extract(self, groups):
        if (not isinstance(groups, list) or not groups or len(groups) > len(self.groups)
                or not all(isinstance(k, str) and k in self.groups for k in groups)
                or len(set(groups)) != len(groups)):
            raise ValueError("invalid_disc_groups")
        if not self.lock.acquire(False):
            raise ValueError("disc_busy")
        try:
            self.verify(opening=True)
            key = tuple(sorted(groups))
            if any(set(key).intersection(previous) for previous in self.finished):
                raise ValueError("disc_already_imported")
            files = sorted((v for k in key for v in self.groups[k]), key=lambda v:v[1])
            total = sum(v[2] for v in files)
            if self.folder:
                self.finished[key] = self.path
                return {"folder": str(self.path), "bytes": total, "files": len(files), "reused": True}
            if total + len(files)*4096 + 16*1024**2 > self.free():
                raise ValueError("insufficient_space")
            from ..core.model_setup import _local_path
            _local_path(str(self.root), destination=True)
            self.root.mkdir(parents=True, exist_ok=True)
            plain_path(self.root, directory=True)
            tag = "disc-" + uuid4().hex
            pending, final = self.root / (tag+".pending"), self.root / tag
            pending.mkdir(mode=0o700)
            manifest = []
            with self._image() as stream:
                for name, offset, count in files:
                    dest = pending / "files" / name
                    parent = pending
                    for part in dest.parent.relative_to(pending).parts:
                        parent /= part
                        parent.mkdir(exist_ok=True)
                        plain_path(parent, directory=True)
                    if not dest.parent.resolve().is_relative_to(pending.resolve()):
                        raise ValueError("unsafe_disc_path")
                    stream.seek(offset)
                    h = hashlib.sha256()
                    with dest.open("xb") as target:
                        remaining = count
                        while remaining:
                            block = stream.read(min(remaining, 1024*1024))
                            if not block:
                                raise ValueError("short_disc_read")
                            target.write(block)
                            h.update(block)
                            remaining -= len(block)
                    manifest.append({"path": name, "bytes": count, "sha256": h.hexdigest()})
            write_receipt(pending/"inventory.json", {"platform": self.platform, "format": self.kind,
                                                     "files": manifest}, create_only=True)
            _while_shared(lambda: rename_exclusive(pending, final), 1.0)
            self.finished[key] = final
            return {"folder": str(final/"files"), "bytes": total, "files": len(files)}
        finally:
            self.lock.release()
