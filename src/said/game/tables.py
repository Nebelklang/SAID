"""Generic string-table reader: CSV/TSV, JSON, XML, PO, key = value files and SRT/VTT subtitles.

`parse` returns a table in the shape `striped.parse` returns (`table`, `description`, `count`, `entries`) plus
`format` and `notes`, or None when the text does not look like a string table. Pure functions, no I/O.
"""
import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import PurePosixPath

from said.game import languages

MAX_CHARS = 4_000_000
MAX_ENTRIES = 50_000
MAX_DEPTH = 3
MAX_XML_DEPTH = 64
MIN_ENTRIES = 5
KEY_HEADERS = ("id", "key", "name", "string_id", "stringid", "label", "tag", "identifier")
TEXT_HEADERS = ("text", "value", "string", "source", "translation", "line", "dialogue", "dialog", "content", "message")
XML_ID = ("id", "key", "name", "tag", "label")
XML_TEXT = ("text", "value", "string")
XML_LANG = ("lang", "language", "{http://www.w3.org/XML/1998/namespace}lang")
EXTENSIONS = (".csv", ".tsv", ".txt", ".json", ".xml", ".po", ".lang", ".strings", ".ini", ".loc", ".properties",
              ".srt", ".vtt", ".gxt", ".locres", ".xnb", ".std", ".langdb")
KEY_VALUE = (".lang", ".strings", ".ini", ".loc", ".properties")
BOM = "﻿"


def _token_codes():
    found = {}
    for code, names in languages.NAMES.items():
        for token in names:
            if len(token) >= 2:
                found.setdefault(token.lower(), set()).add(code)
    return {token: next(iter(codes)) for token, codes in found.items() if len(codes) == 1}


TOKENS = _token_codes()


def _code(value):
    """Language code for a header, key or attribute such as `en`, `German` or `en-US`; else None."""
    if not isinstance(value, str):
        return None
    low = value.strip().casefold()
    if low in TOKENS:
        return TOKENS[low]
    head = re.split(r"[^a-z0-9]+", low, maxsplit=1)[0]
    rest = low[len(head):]
    return TOKENS.get(head) if rest and re.fullmatch(r"[-_][a-z0-9]{2,4}", rest) else None


def _split(name):
    path = name.replace("\\", "/")
    pure = PurePosixPath(path)
    return pure.stem, [part for part in pure.parent.parts if part not in ("/", ".")], pure.suffix.lower()


def _hint(stem, folders):
    """Language token in the file stem or the nearest parent folder (whole tokens only), with the stem tokens left."""
    tokens = re.findall(r"[A-Za-z0-9]+", stem)
    for position, token in enumerate(tokens):
        if len(token) >= 2 and token.lower() in TOKENS:
            return TOKENS[token.lower()], tokens[:position] + tokens[position + 1:]
    for folder in reversed(folders):
        for token in re.findall(r"[A-Za-z0-9]+", folder):
            if len(token) >= 2 and token.lower() in TOKENS:
                return TOKENS[token.lower()], None
    return None, None


def _is_path(value):
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://\S+$", value):
        return True
    return bool(re.fullmatch(r"\S+", value)) and ("/" in value or "\\" in value) and bool(re.search(r"\.\w{1,6}$", value))


class _Rows:
    """Entries in first-seen order; one reference may collect several language slots."""

    def __init__(self):
        self.order, self.items, self.duplicates, self.truncated = [], {}, 0, False

    def add(self, reference, slot, text, extra=None):
        if not isinstance(reference, str) or not isinstance(text, str):
            return
        reference = reference.strip()
        text = text.strip()
        if not reference or not text or _is_path(text):
            return
        key = reference.casefold()
        if key not in self.items:
            if len(self.order) >= MAX_ENTRIES:
                self.truncated = True
                return
            self.items[key] = {"reference": reference, "texts": {}, "extra": extra or {}}
            self.order.append(key)
        item = self.items[key]
        if slot in item["texts"]:
            self.duplicates += 1
        else:
            item["texts"][slot] = text


def _finish(rows, name, fmt, single_hint=True):
    entries = [rows.items[key] for key in rows.order if rows.items[key]["texts"]]
    texts = [text for item in entries for text in item["texts"].values()]
    if len(entries) < MIN_ENTRIES or not texts:
        return None
    if sum(1 for text in texts if any(char.isalpha() for char in text)) * 5 < len(texts) * 3:
        return None
    if not 2 <= sum(len(text) for text in texts) / len(texts) <= 2000:
        return None
    # Sentences have spaces; scripts written without spaces count through their characters. Hashes and identifiers do not.
    if sum(1 for text in texts if " " in text or any(ord(char) > 0x2E7F for char in text)) * 10 < len(texts) * 3:
        return None
    stem, folders, _ = _split(name)
    table = stem
    slots = {slot for item in entries for slot in item["texts"]}
    if slots == {"1"} and single_hint:
        code, rest = _hint(stem, folders)
        if code:
            for item in entries:
                item["texts"] = {code: item["texts"]["1"]}
            if rest is None:  # language came from a folder; the stem stays the table name
                rest = re.findall(r"[A-Za-z0-9]+", stem)
            named = "_".join(rest)
            if not named:
                named = next((folder for folder in reversed(folders) if not _hint(folder, [])[0]), "strings")
            table = named
    out = []
    for number, item in enumerate(entries):
        entry = {"index": number, "reference": item["reference"], "texts": item["texts"]}
        entry.update(item["extra"])
        out.append(entry)
    notes = {}
    if rows.duplicates:
        notes["duplicates"] = rows.duplicates
    if rows.truncated:
        notes["truncated"] = True
    return {"table": table, "description": None, "count": len(out), "entries": out, "format": fmt, "notes": notes}


class _Slots:
    """Text-key names to slots: language names give their code, other text keys count up from 1."""

    def __init__(self):
        self.plain = {}

    def of(self, key):
        code = _code(key)
        if code:
            return code
        if isinstance(key, str) and key.strip().casefold() in TEXT_HEADERS:
            return self.plain.setdefault(key.strip().casefold(), str(len(self.plain) + 1))
        return None


def _csv(name, text, delimiter=None):
    text = text.lstrip(BOM)
    first = text.split("\n", 1)[0]
    if delimiter is None:
        delimiter = max((",", "\t", ";"), key=lambda mark: first.count(mark))
    try:
        table = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if row]
    except csv.Error:
        return None
    if len(table) < MIN_ENTRIES + 1 or len(table[0]) < 2:
        return None
    header = [cell.strip().casefold() for cell in table[0]]
    body = table[1:]
    key_column = next((header.index(word) for word in KEY_HEADERS if word in header), None)
    if key_column is None:
        values = [row[0].strip() for row in body if row]
        if len(set(values)) != len(values) or any(not value or " " in value or len(value) > 80 for value in values):
            return None
        key_column = 0
    slots, columns = _Slots(), []
    for position, cell in enumerate(header):
        slot = slots.of(cell) if position != key_column else None
        if slot is not None and all(existing != slot for _, existing in columns):
            columns.append((position, slot))
    if not columns:
        return None
    rows = _Rows()
    for row in body:
        if key_column >= len(row):
            continue
        for position, slot in columns:
            if position < len(row):
                rows.add(row[key_column], slot, row[position])
    return _finish(rows, name, "csv")


def _csv_sniff(text):
    """Delimiter when the first lines split into the same number (>= 2) of cells, else None."""
    head = text.lstrip(BOM).split("\n")[:20]
    head = [line for line in head if line.strip()]
    for delimiter in ("\t", ","):
        try:
            counts = {len(row) for row in csv.reader(head, delimiter=delimiter)}
        except csv.Error:
            continue
        if len(counts) == 1 and counts.pop() >= 2:
            return delimiter
    return None


def _json_fields(item):
    """(slot, text) pairs of one object: language keys and plain text keys."""
    slots, found = _Slots(), []
    for key, value in item.items():
        if isinstance(value, str):
            slot = slots.of(key)
            if slot is not None:
                found.append((slot, value))
    return found


def _json_rows(data, depth):
    if isinstance(data, dict):
        if data and all(_code(key) and isinstance(value, dict) and value for key, value in data.items()):
            rows = _Rows()  # {"en": {key: text}, "de": {key: text}}
            for key, value in data.items():
                for name, text in value.items():
                    rows.add(name, _code(key), text)
            if rows.order:
                return rows
        strings = [key for key, value in data.items() if isinstance(value, str)]
        if data and len(strings) * 10 >= len(data) * 9:
            rows = _Rows()
            for key in strings:
                rows.add(key, "1", data[key])
            return rows
        objects = [(key, value) for key, value in data.items() if isinstance(value, dict)]
        if objects and len(objects) * 2 >= len(data):
            rows, hits = _Rows(), 0
            slots = _Slots()
            for key, value in objects:
                found = [(slots.of(name), text) for name, text in value.items() if isinstance(text, str)]
                found = [(slot, text) for slot, text in found if slot is not None]
                hits += bool(found)
                for slot, text in found:
                    rows.add(key, slot, text)
            if hits * 2 >= len(objects) and rows.order:
                return rows
    elif isinstance(data, list):
        objects = [item for item in data if isinstance(item, dict)]
        if objects and len(objects) * 10 >= len(data) * 9:
            key = next((word for word in KEY_HEADERS if sum(1 for item in objects if word in
                                                           {str(name).casefold() for name in item}) * 2 >= len(objects)), None)
            if key is not None:
                rows, slots = _Rows(), _Slots()
                for item in objects:
                    names = {str(name).casefold(): name for name in item}
                    if key not in names:
                        continue
                    for name, text in item.items():
                        slot = slots.of(name) if isinstance(text, str) and str(name).casefold() != key else None
                        if slot is not None:
                            rows.add(item[names[key]], slot, text)
                if rows.order:
                    return rows
    if depth < MAX_DEPTH:
        children = [value for value in (data.values() if isinstance(data, dict) else ())
                    if isinstance(value, (dict, list)) and value]
        if len(children) == 1:
            return _json_rows(children[0], depth + 1)
    return None


def _json(name, text):
    try:
        data = json.loads(text.lstrip(BOM))
    except (ValueError, RecursionError):
        return None
    if isinstance(data, dict) and "inkVersion" in data:
        return None
    rows = _json_rows(data, 1)
    return _finish(rows, name, "json") if rows is not None else None


def _xml(name, text):
    low = text.lower()
    if "<!entity" in low or ("<!doctype" in low and "[" in low.split("<!doctype", 1)[1].split(">", 1)[0]):
        return None
    try:
        root = ET.fromstring(text.lstrip(BOM))
    except (ET.ParseError, ValueError):
        return None
    rows, slots = _Rows(), _Slots()
    stack = [(root, None, 1)]
    while stack:
        element, inherited, depth = stack.pop()
        if depth > MAX_XML_DEPTH:
            return None
        language = next((_code(element.get(attr)) for attr in XML_LANG if element.get(attr)), None) or inherited
        children = list(element)
        stack.extend((child, language, depth + 1) for child in reversed(children))
        reference = next((element.get(attr) for attr in XML_ID if element.get(attr)), None)
        if reference is None or any(child.get(attr) for child in children for attr in XML_ID):
            continue
        by_language = [(_code(child.tag.rsplit("}", 1)[-1]), "".join(child.itertext())) for child in children]
        by_language = [(code, value) for code, value in by_language if code and value.strip()]
        attribute = next((element.get(attr) for attr in XML_TEXT if element.get(attr)), None)
        if by_language:
            for code, value in by_language:
                rows.add(reference, code, value)
        elif attribute is not None and not "".join(element.itertext()).strip():
            rows.add(reference, language or "1", attribute)
        elif "".join(element.itertext()).strip():
            rows.add(reference, language or "1", "".join(element.itertext()))
    return _finish(rows, name, "xml")


def _unquote(text):
    return re.sub(r'\\(["\\nt])', lambda found: {"n": "\n", "t": "\t"}.get(found.group(1), found.group(1)), text)


def _po(name, text):
    entries, current, field, header = [], {}, None, None
    for raw in text.lstrip(BOM).replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("#"):
            continue
        found = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[0\])?)\s+"(.*)"$', line)
        if found:
            field = "msgstr" if found.group(1).startswith("msgstr") else found.group(1)
            if field == "msgid_plural":
                field = None
                continue
            if field in ("msgctxt", "msgid") and "msgstr" in current:
                entries.append(current)
                current = {}
            if field == "msgctxt" and "msgid" in current:
                entries.append(current)
                current = {}
            current[field] = _unquote(found.group(2))
        elif line.startswith('"') and line.endswith('"') and len(line) >= 2 and field:
            current[field] = current.get(field, "") + _unquote(line[1:-1])
        elif not line:
            field = None
    if "msgid" in current:
        entries.append(current)
    translation = "2"
    rows = _Rows()
    for item in entries:
        if item.get("msgid") == "" and "msgctxt" not in item:
            header = item.get("msgstr", "")
            match = re.search(r"^Language:\s*([A-Za-z0-9_@-]+)", header, re.M)
            code = _code(match.group(1)) if match else None
            translation = code or "2"
    for item in entries:
        source = item.get("msgid", "")
        if not source:
            continue
        if "msgctxt" in item:
            reference = item["msgctxt"] + "|" + source
        else:
            reference = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16] if len(source) > 80 else source
        rows.add(reference, "1", source)
        if item.get("msgstr"):
            rows.add(reference, translation, item["msgstr"])
    return _finish(rows, name, "po", single_hint=False)


KV_APPLE = re.compile(r'^"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;?$')
KV_ID = re.compile(r'^"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"$')
KV_PLAIN = re.compile(r"^([\w.\-$@%/]+)\s*[=:]\s*(.*)$")


def _kv_lines(text):
    lines, joined = [], ""
    for raw in text.lstrip(BOM).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = joined + raw.strip()
        if line.endswith("\\") and not line.endswith("\\\\") and not line.startswith('"'):
            joined = line[:-1]
            continue
        joined = ""
        if line and not line.startswith(("#", ";", "//")):
            lines.append(line)
    return lines


def _kv_parse(lines):
    section, parsed, total = "", [], 0
    for line in lines:
        total += 1
        header = re.fullmatch(r"\[([^\]]+)\]", line)
        if header:
            section = header.group(1).strip()
            continue
        apple = KV_APPLE.match(line)
        if apple:
            parsed.append((_prefixed(section, _unquote(apple.group(1))), _unquote(apple.group(2))))
            continue
        pair = KV_ID.match(line)
        if pair:
            if not pair.group(1).startswith("#font_"):
                parsed.append((_prefixed(section, _unquote(pair.group(1))), _unquote(pair.group(2))))
            continue
        plain = KV_PLAIN.match(line)
        if plain:
            value = plain.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = _unquote(value[1:-1])
            parsed.append((_prefixed(section, plain.group(1)), value))
    return parsed, total


def _prefixed(section, key):
    return section + "." + key if section else key


def _key_value(name, text, loose):
    parsed, total = _kv_parse(_kv_lines(text))
    sections = sum(1 for line in _kv_lines(text) if re.fullmatch(r"\[([^\]]+)\]", line))
    if not total or (loose and (len(parsed) + sections) * 5 < total * 4):
        return None
    keys = [key for key, _ in parsed]
    if loose and all(key.isdigit() for key in keys) and len(set(keys)) < len(keys):
        return None  # repeated numeric stamps in front of each line: a log, not a string table
    rows = _Rows()
    for key, value in parsed:
        rows.add(key, "1", value)
    return _finish(rows, name, "keyvalue")


def _seconds(stamp):
    main, millis = re.split(r"[.,]", stamp)
    hours, minutes, seconds = ([0, 0] + [int(part) for part in main.split(":")])[-3:]
    return round(hours * 3600 + minutes * 60 + seconds + int(millis) / 10 ** len(millis), 3)


STAMP = r"(?:\d+:)?\d+:\d+[.,]\d+"
CUE = re.compile("(" + STAMP + r")\s*-->\s*(" + STAMP + ")")


def _subtitles(name, text):
    blocks = re.split(r"\n\s*\n", text.lstrip(BOM).replace("\r\n", "\n").replace("\r", "\n"))
    rows, counter = _Rows(), 0
    for block in blocks:
        lines = block.strip("\n").split("\n")
        place = next((number for number, line in enumerate(lines) if CUE.search(line)), None)
        if place is None or place > 1:
            continue
        found = CUE.search(lines[place])
        counter += 1
        label = lines[0].strip() if place == 1 else ""
        number = label if label.isdigit() else str(counter)
        body = "\n".join(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", line).strip() for line in lines[place + 1:])
        rows.add("cue-" + number, "1", body.strip(), {"start": _seconds(found.group(1)), "end": _seconds(found.group(2))})
    return _finish(rows, name, "subtitle")


def _pairs(name, text):
    """Decoded binary tables arrive as key<TAB>text lines."""
    rows = _Rows()
    for line in text.split("\n"):
        key, tab, value = line.partition("\t")
        if tab:
            rows.add(key, "1", value)
    return _finish(rows, name, "pairs")


def _xnb(name, text):
    """Decoded .xnb strings. `Name.de-DE.xnb` and `Name.xnb` become one table `Name`; the bare file has no language."""
    stem, folders, _ = _split(name)
    base, dot, token = stem.rpartition(".")
    slot = None
    if dot and base and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?", token):
        slot = _code(token)
        if slot is None and "-" in token:
            slot = token.split("-", 1)[0].lower()  # a region code the language data does not know: keep it as it is
    if slot is None:
        base = stem
        slot = _hint("", folders)[0]
    rows = _Rows()
    for line in text.split("\n"):
        key, tab, value = line.partition("\t")
        if tab:
            rows.add(key, slot or "1", value)
    table = _finish(rows, "/".join(folders + [base]) + ".xnb", "xnb", single_hint=False)
    if table and folders:
        table["table"] = folders[-1] + "/" + table["table"]  # the same file name in two folders is two tables
    return table


def parse(name, text):
    """Table for one text asset, or None when it is not a plausible string table. `name` is the asset path."""
    if not isinstance(name, str) or not isinstance(text, str) or len(text) > MAX_CHARS:
        return None
    ext = _split(name)[2]
    if ext not in EXTENSIONS:
        return None
    try:
        if ext in (".csv", ".tsv"):
            return _csv(name, text, "\t" if ext == ".tsv" else None)
        if ext in (".json",".langdb"):
            return _json(name, text)
        if ext == ".xml":
            if "<doc>" in text[:300] and "<assembly>" in text[:600]:
                return None  # API documentation that ships next to a library, not game text
            return _xml(name, text)
        if ext == ".po":
            return _po(name, text)
        if ext in (".gxt", ".locres", ".std"):
            return _pairs(name, text)
        if ext == ".xnb":
            return _xnb(name, text)
        if ext in (".srt", ".vtt"):
            return _subtitles(name, text)
        if ext in KEY_VALUE:
            return _key_value(name, text, False)
        delimiter = _csv_sniff(text)
        table = _csv(name, text, delimiter) if delimiter else None
        return table or _key_value(name, text, True)
    except (RecursionError, ValueError, IndexError):
        return None
