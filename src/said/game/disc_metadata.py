"""Read bounded game metadata. Never execute disc contents."""
from said._display_copy import messages as _said_display_copy
import re
import struct
from xml.etree import ElementTree


def label(value):
    value = value.strip()
    return value if value.isprintable() and len(value) <= 160 else ""


def sfo(raw):
    if len(raw) < 20:
        return {}
    magic, _, keys, values, n = struct.unpack_from("<4sIIII", raw)
    if magic != b"\0PSF" or not (20 + n*16 <= keys <= values <= len(raw)) or n > 1024:
        return {}
    result = {}
    for i in range(n):
        pos, fmt, size, capacity, offset = struct.unpack_from("<HHIII", raw, 20+i*16)
        end = raw.find(b"\0", keys+pos, values)
        if end < 0 or size > capacity or values+offset+size > len(raw):
            return {}
        if fmt == 0x204:
            key = raw[keys+pos:end]
            if key in result:
                return {}
            try:
                result[key] = label(raw[values+offset:values+offset+size].rstrip(b"\0").decode())
            except UnicodeDecodeError:
                return {}
    return result


def xbox(raw):
    try:
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        if "<!" in text.replace("<!--", "") or "\0" in text:
            return "", ""
        root = ElementTree.fromstring(text)
    except (UnicodeError, ElementTree.ParseError):
        return "", ""
    targets = {"Scarlett": "Xbox Series X|S", "XboxOne": "Xbox One", "PC": "PC"}
    systems = set()
    title = ""
    for item in root.iter():
        tag = item.tag.split("}")[-1]
        if tag == "Executable":
            target = item.get("TargetDeviceFamily")
            if target in targets:
                systems.add(targets[target])
        if tag == "ShellVisuals":
            title = label(item.get("DefaultDisplayName", ""))
            if title.lower().startswith("ms-resource:"):
                title = ""
    return (next(iter(systems)) if len(systems) == 1 else ""), title


def inspect(table, read, signatures):
    systems = set()
    title = edition = ""
    for marker, platform in (("psp_game/param.sfo", "PSP"), ("ps3_game/param.sfo", "PS3"),
                             ("default.xbe", "Xbox"), ("default.xex", "Xbox 360")):
        if marker in table and table[marker][1]:
            systems.add(platform)
            if marker.endswith(".sfo"):
                info = sfo(read(marker))
                title = info.get(b"TITLE", "")
                edition = " ".join(filter(None, (info.get(b"TITLE_ID") or info.get(b"DISC_ID"),
                                                 info.get(b"APP_VER") or info.get(b"DISC_VERSION"))))
    if "system.cnf" in table:
        settings = read("system.cnf")
        for key in re.findall(rb"(?im)^\s*(BOOT2?)\s*=", settings):
            systems.add("PS2" if key.upper() == b"BOOT2" else "PlayStation")
        product = re.search(rb"(?i)\b([a-z]{4})_(\d{3})\.(\d{2})\b", settings)
        if product:
            edition = b"".join(product.groups()).decode().upper()
    if "microsoftgame.config" in table:
        system, game = xbox(read("microsoftgame.config"))
        if system:
            systems.add(system)
        title = title or game
    if not table or len(systems) > 1:
        raise ValueError("ambiguous_or_empty_disc")
    basis = "metadata" if title else "unknown"
    if not title and signatures:
        from .library import identify
        hit = identify({"files": table, "complete": True}, signatures())
        if hit["state"] == "matched" and hit.get("display_name"):
            title = label(hit["display_name"])
            basis = "profile"
    return next(iter(systems), _said_display_copy['game.disc_metadata.message_1']), title, edition[:160], basis
