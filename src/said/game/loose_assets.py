"""Read-only inventory of loose audio and text files that sit in plain folders; standard library only."""
import os

from said.game import gxt, locres_text, wwise_assets, xnb
from said.game.zip_assets import AUDIO as ZIP_AUDIO, DRIVE, MAX_TEXT, TEXT as ZIP_TEXT, _asset_id

COUNTS_UNREAD = True  # scan() adds .xnb files that hold no text to the unread rows
XNB_HEAD = 65536  # enough compressed bytes to decode the type reader names of an .xnb file
AUDIO = ZIP_AUDIO | {".aif", ".opus", ".wma", ".wem", ".xwm"}
TEXT = ZIP_TEXT | {".tsv", ".srt", ".vtt", ".lang", ".loc", ".strings", ".po", ".yaml", ".yml", ".lua", ".properties", ".gxt",
                               ".locres", ".xnb"}
UNPLAYABLE = {".wem", ".xwm", ".wma"}
REPARSE = 0x400


def _ext(name):
    base = name.rsplit("/", 1)[-1]
    return base[base.rfind("."):].lower() if "." in base else ""


def _safe(path):
    parts = path.split("/")
    return not (not path or path.startswith("/") or "\\" in path or "\0" in path or DRIVE.match(path)
                or ".." in parts or "." in parts or "" in parts)


def claims(path, head):
    """Container adapters are asked first; this one takes only plain audio and text files."""
    return _safe(path) and _ext(path) in AUDIO | TEXT


def _regular(base, path):
    """The absolute file for a relative path when it is a regular, unlinked file inside the game root."""
    target = base / path
    info = os.lstat(target)
    if os.path.islink(target) or getattr(info, "st_file_attributes", 0) & REPARSE or not os.path.isfile(target):
        raise ValueError("Not a regular file")
    if not target.resolve().is_relative_to(base):
        raise ValueError("Path leaves the game folder")
    return target, info.st_size


def read_audio(base, record, max_bytes):
    """The bytes and file name of one scanned audio file; refuses unplayable types and oversize files."""
    path = record["path"]
    ext = _ext(path)
    if not _safe(path) or ext not in AUDIO:
        raise ValueError("Unsafe or non-audio file")
    if ext in UNPLAYABLE:
        raise ValueError("Audio export is not available for this adapter")
    try:
        target, size = _regular(base, path)
        if size > max_bytes:
            raise ValueError("Audio file is too large")
        with open(target, "rb") as stream:
            data = stream.read(max_bytes + 1)
    except OSError as error:
        raise ValueError("Audio file is not readable") from error
    if len(data) > max_bytes:
        raise ValueError("Audio file is too large")
    return data, record["name"]


def read_text(base, record):
    """The decoded text of one scanned loose text file, read directly without walking the folder again."""
    try:
        target, size = _regular(base, record["path"])
        if size > MAX_TEXT:
            raise ValueError("text file too large")
        with open(target, "rb") as stream:
            data = stream.read(MAX_TEXT + 1)
    except OSError as error:
        raise ValueError("Text file is not readable") from error
    if len(data) > MAX_TEXT:
        raise ValueError("text file too large")
    return _decode(record["path"], data)


def _decode(path, data):
    if _ext(path) == ".gxt":
        return gxt.as_text(data)  # binary key/text table, handed on as key<TAB>text lines
    if _ext(path) == ".locres":
        return locres_text.as_text(data)  # Unreal localization table, same key<TAB>text lines
    if _ext(path) == ".xnb":
        return xnb.as_text(data)  # XNA/MonoGame content file; empty unless it holds strings
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _holds_text(target):
    """Whether an .xnb file holds strings, judged from its type reader names (only the start is decoded)."""
    with open(target, "rb") as stream:
        return xnb.is_text(stream.read(XNB_HEAD))


def scan(base, files, kinds, want=None, unread=None):
    records, texts, unreadable = [], {}, 0
    for path in files:
        ext = _ext(path)
        kind = "audio" if ext in AUDIO else "text" if ext in TEXT else None
        if kind is None or kind not in kinds:
            continue
        if not _safe(path):
            unreadable += 1
            continue
        asset_id = _asset_id("", path)
        if want is not None and asset_id != want:
            continue
        try:
            target, size = _regular(base, path)
            if kind == "text" and ext == ".xnb" and (size > MAX_TEXT or not _holds_text(target)):
                if unread is not None:  # textures, sounds, fonts and game data are not text: report them as unread
                    row = unread.setdefault(ext, [0, 0])
                    row[0] += 1
                    row[1] += size
                continue
            if kind == "text" and size > MAX_TEXT:
                raise ValueError("text file too large")
            row = {"id": asset_id, "adapter": "files", "container": "", "member": path, "path": path,
                   "kind": kind, "name": path.rsplit("/", 1)[-1], "bytes": size}
            if kind == "audio":
                row["playable"] = ext not in UNPLAYABLE
            if kind == "text" and want is not None:
                with open(target, "rb") as stream:
                    data = stream.read(MAX_TEXT + 1)
                if len(data) > MAX_TEXT:
                    raise ValueError("text file too large")
                texts[asset_id] = _decode(path, data)
        except (OSError, ValueError):
            unreadable += 1
            continue
        records.append(row)
        if want is not None:
            break
    wwise_assets.name_streamed(base, records)
    return records, texts, unreadable
