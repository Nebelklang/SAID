"""Bounded, offline source readers with optional unreviewed translation references for the text project importer."""
import csv
import hashlib
import io
import json
import re
from xml.etree import ElementTree as ET

FORMATS = {"csv", "tsv", "po", "xlf", "xliff", "resx"}


def _row(identifier, text, *, context=None, speaker=None, target=None):
    row = {"id": identifier, "text": text}
    for key, value in (("context", context), ("speaker", speaker)):
        if value:
            row[key] = value
    return row, target


_TARGET_NAMES = {"target", "translation", "target_text", "targettext", "translated_text",
                 "translatedtext", "translation_text", "translationtext", "msgstr"}
_TARGET_LOCALE = {"target_language", "target_locale", "targetlanguage", "targetlocale", "trglang"}


def _target_key(name):
    return re.sub(r"[ \t_-]+", "_", name)


def _table_header_delimiter(stream):
    # Inspect only the first logical record. Doubled quotes toggle twice.
    quoted = False
    delimiter = None
    for line in stream:
        for match in re.finditer(r'[";,]', line):
            char = match[0]
            if char == '"':
                quoted = not quoted
            elif not quoted:
                if delimiter is not None and delimiter != char:
                    raise ValueError("Mixed CSV header delimiters")
                delimiter = char
        if not quoted:
            break
    if quoted:
        raise ValueError("Unclosed CSV header")
    stream.seek(0)
    return delimiter or ","


_MAX_COLUMNS = 128


def _table_reader(stream, fmt):
    # Spreadsheet exports can include a single explicit delimiter record.
    first = stream.readline().rstrip("\r\n")
    directive = re.fullmatch(r"(?i:sep)=(.)", first)
    if directive:
        delimiter = directive[1]
        if delimiter not in ("\t" if fmt == "tsv" else ",;"):
            raise ValueError("Separator directive conflicts with table format")
    else:
        stream.seek(0)
        delimiter = "\t" if fmt == "tsv" else _table_header_delimiter(stream)
    reader = csv.reader(iter(stream.readline, ""), delimiter=delimiter, strict=True)
    names = [name.strip().casefold().replace(" ", "_") for name in next(reader, [])]
    if not names or len(names) > _MAX_COLUMNS or "" in names or len(set(names)) != len(names):
        raise ValueError("Invalid column names")

    # Ambiguous target columns cannot be attributed reliably.
    targets = [i for i, name in enumerate(names) if _target_key(name) in _TARGET_NAMES]
    return reader, names, targets


def _ambiguous_targets(names, targets, locale=None):
    keys = [_target_key(name) for name in names]
    if len(targets) > 1 or sum(key in _TARGET_LOCALE for key in keys) > 1:
        return True
    # Do not append a generic target to an apparent multilingual table.
    if not targets and sum(bool(re.fullmatch(r"[a-z]{2}(?:_(?:[a-z]{2}|[0-9]{3}))?", key))
                           for key in keys if key != "id") > 1:
        return True
    # A bare locale heading is not an explicit writable target column.
    if locale:
        requested = locale.casefold().replace("-", "_")
        language = requested.partition("_")[0]
        if any(key != "id" and (key in {requested, language} or
                                re.fullmatch(re.escape(language) + r"_(?:[a-z]{2}|[0-9]{3})", key))
               for key in keys):
            return True
    for key in keys:
        if key in _TARGET_NAMES or key in _TARGET_LOCALE:
            continue
        if key.endswith(("_id", "_key", "_url")):
            continue
        if re.fullmatch(r"(?:target|translation|translated_text|translation_text|target_text|msgstr)_?"
                        r"(?:[a-z]{2,3}(?:_[a-z0-9]{2,8})*|\([^()]+\)|\[[^\[\]]+\])", key):
            return True
    return False


def _table(text, fmt):
    reader, names, targets = _table_reader(io.StringIO(text, newline=""), fmt)

    def column(*aliases):
        matches = [names.index(name) for name in aliases if name in names]
        if len(matches) > 1:
            raise ValueError("Ambiguous column names")
        return matches[0] if matches else None

    source = column("source", "source_text", "sourcetext", "original", "msgid", "text")
    if "msgid_plural" in names:
        raise ValueError("Use PO for plural messages")
    if source is None:
        raise ValueError("Missing source column")
    key = column("id", "key", "string_id")
    speaker = column("speaker", "character")
    context = column("context", "msgctxt")
    target = targets[0] if targets and not _ambiguous_targets(names, targets) else None
    for number, fields in enumerate(reader, 1):
        if not fields:
            continue
        if len(fields) != len(names):
            raise ValueError("Inconsistent row width")
        yield _row(fields[key] if key is not None else f"{fmt}/{number}", fields[source],
                   target=fields[target] if target is not None else None,
                   speaker=fields[speaker] if speaker is not None else None,
                   context=fields[context] if context is not None else None)


def _po_entries(text):
    """Read quoted PO fields, keeping continuation lines bound to their directive."""
    fields = {}
    current = None
    fuzzy = False
    obsolete_target = None
    for line in io.StringIO(text, newline=None):
        line = line.strip(" \t\n")
        if not line or line.startswith("#"):
            if fields:
                yield fields, fuzzy
                fields = {}
                current = None
                fuzzy = False
            # A fuzzy flag can belong to a removed message. Only a paired
            # obsolete source and target consume it, never ordinary notes.
            if fuzzy and line.startswith("#~"):
                mark = re.fullmatch(r'#~[ \t]+(?:(msgid|msgid_plural|msgstr|msgstr\[0\])[ \t]+)?(".*")', line)
                if mark:
                    try:
                        json.loads(mark[2])
                    except ValueError:
                        mark = None
                if not mark:
                    obsolete_target = None
                elif mark[1] == "msgid":
                    obsolete_target = "msgstr"
                elif mark[1] == "msgid_plural" and obsolete_target == "msgstr":
                    obsolete_target = "msgstr[0]"
                elif mark[1]:
                    fuzzy = mark[1] != obsolete_target
                    obsolete_target = None
                continue
            obsolete_target = None
            if line.startswith(("#,", "#=")):
                fuzzy |= any(flag.strip().casefold() == "fuzzy" for flag in line[2:].split(","))
            continue
        if not line.startswith('"'):
            match = re.fullmatch(r'(msgctxt|msgid|msgid_plural|msgstr(?:\[[0-9]+\])?)[ \t]+(.*)', line)
            if not match:
                raise ValueError("Unsupported PO directive")
            current, line = match.groups()
            if current in fields:
                raise ValueError("Duplicate PO directive")
            fields[current] = []
        if current is None or not line.startswith('"'):
            raise ValueError("Malformed PO string")
        fields[current].append(json.loads(line))
    if fields:
        yield fields, fuzzy


def _po(text):
    seen = set()
    for index, (fields, fuzzy) in enumerate(_po_entries(text)):
        source = "".join(fields.get("msgid", []))
        context = "".join(fields["msgctxt"]) if "msgctxt" in fields else None
        plural = "msgid_plural" in fields
        keys = (["msgctxt"] if context is not None else []) + ["msgid"]
        if plural:
            count = len(fields) - len(keys) - 1
            if count < 1:
                raise ValueError("Missing PO plural translations")
            keys += ["msgid_plural"] + [f"msgstr[{i}]" for i in range(count)]
        else:
            keys.append("msgstr")
        if list(fields) != keys:
            raise ValueError("Invalid PO entry")
        if not source and index == 0 and context is None and not plural:
            continue  # gettext catalog metadata
        identity = (context, source)
        if identity in seen:
            raise ValueError("Duplicate PO message")
        seen.add(identity)
        # A context can occur on many messages. Keep the gettext pair stable
        # across changes in ordering, comments and target translations.
        key = "po/" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        target = None if plural or fuzzy else "".join(fields["msgstr"])
        yield _row(key, source, context=context, target=target)
        if plural:
            yield _row(key + "/plural", "".join(fields["msgid_plural"]), context=context)


class _BoundedTree(ET.TreeBuilder):
    depth = 0
    count = 0

    def start_ns(self, prefix, uri):
        if len(uri) > 256:
            raise ValueError("XML namespace too long")

    def doctype(self, name, pubid, system):
        raise ValueError("Document types are unsupported")

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1 + len(attrs)
        if self.depth > 64 or self.count > 200000 or len(attrs) > 128:
            raise ValueError("XML complexity limit")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _plain(node, tag, *, optional=False):
    items = node.findall(tag)
    if optional and not items:
        return None
    if len(items) != 1 or len(items[0]):
        raise ValueError("Expected one plain-text element")
    return items[0].text


def _resx(root):
    if root.tag != "root":
        raise ValueError("Expected RESX root")
    if len(root.findall(".//data")) != len(root.findall("data")):
        raise ValueError("Nested RESX data")
    for node in root:
        if node.tag in {"resheader", "metadata", "assembly", "{http://www.w3.org/2001/XMLSchema}schema"}:
            continue
        if (node.tag != "data" or "mimetype" in node.attrib
                or node.get("type", "System.String").split(",")[0].strip() != "System.String"
                or any(child.tag not in {"value", "comment"} for child in node)):
            raise ValueError("Expected a string resource")
        yield _row(node.get("name"), _plain(node, "value"), context=_plain(node, "comment", optional=True))


def _xliff(root, declarations=None):
    ns, _, name = root.tag.rpartition("}")
    prefix = ns + "}" if ns else ""
    version = root.get("version", "")
    if name != "xliff" or version not in {"1.0", "1.1", "1.2", "2.0", "2.1", "2.2"}:
        raise ValueError("Unsupported XLIFF version")
    modern = version.startswith("2.")
    if prefix and prefix != "{urn:oasis:names:tc:xliff:document:" + ("2.0" if modern else version) + "}":
        raise ValueError("Unexpected XLIFF namespace")

    # Reuse the validated XML tree. Inspect only explicit language declarations,
    # never notes, namespaced extension attributes or arbitrary nested metadata.
    def declare(key, value):
        if declarations is not None and value is not None:
            if len(declarations) < 32:
                declarations.add((key, value if len(value) <= 40 else ""))
            else:
                declarations.add((key, ""))

    def languages(element, names):
        for key in names:
            declare(key, element.get(key))

    if modern:
        languages(root, ("srcLang", "trgLang"))
    unit = prefix + ("unit" if modern else "trans-unit")
    containers = {prefix + k for k in ("file", "body", "group")}
    metadata = {prefix + k for k in ("header", "notes", "note", "context-group")}
    remaining = sum(1 for _ in root.iter(unit))

    def message(identifier, element, context):
        if declarations is not None and not modern:
            for role in ("source", "target"):
                for body in element.findall(prefix + role):
                    tag = body.get("{http://www.w3.org/XML/1998/namespace}lang")
                    declare(role+"-language", tag)
        targets = element.findall(prefix + "target")
        # Never flatten inline codes or select an arbitrary alternative.
        target = targets[0].text if len(targets) == 1 and not len(targets[0]) else None
        return _row(identifier, _plain(element, prefix + "source"), context=context, target=target)

    def walk(parent):
        nonlocal remaining
        for node in parent:
            if node.tag in containers:
                if not modern and node.tag == prefix+"file":
                    languages(node, ("source-language", "target-language"))
                yield from walk(node)
            elif node.tag == unit:
                remaining -= 1
                key = node.get("id")
                if not modern:
                    yield message(key, node, node.get("resname"))
                    continue
                segments = node.findall(prefix + "segment")
                if not segments or any(child.tag not in {prefix + "segment", prefix + "notes",
                                                           prefix + "originalData"} for child in node):
                    raise ValueError("Unsupported XLIFF segmentation")
                for segment in segments:
                    identifier = key
                    if len(segments) > 1:
                        part = segment.get("id")
                        if not key or not key.strip() or not part or not part.strip():
                            raise ValueError("Missing segment identity")
                        identifier = key + "/" + part
                    yield message(identifier, segment, node.get("name"))
            elif node.tag not in metadata:
                raise ValueError("Unsupported XLIFF structure")

    yield from walk(root)
    if remaining:
        raise ValueError("Nested XLIFF unit")


def _xml(text, fmt, declarations=None):
    parser = ET.XMLParser(target=_BoundedTree())
    root = ET.fromstring(text, parser=parser)
    for node in root.iter():
        if (node.tag.startswith("{http://www.w3.org/2001/XInclude}")
                or node.tag.rpartition("}")[2] == "external-file"
                or any(k.rpartition("}")[2] in {"href", "schemaLocation"} for k in node.attrib)):
            raise ValueError("External XML references are unsupported")
    return _resx(root) if fmt == "resx" else _xliff(root, declarations)


def convert(raw: bytes, fmt: str) -> bytes:
    """Return UTF-8 SAID rows or fail the entire import."""
    return _convert(raw, fmt, None)


def convert_with_references(raw: bytes, fmt: str, *, declarations=None) -> tuple[bytes, dict[str, str]]:
    """Return identical source bytes and separate, unreviewed comparison text by ID."""
    references = {}
    source = _convert(raw, fmt, references, declarations)
    return source, references


# Keep line breaks and tabs, reject unsafe controls, bidi overrides, invalid
# Unicode and replacement characters. Omit the entire target, never a fragment.
_UNSAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069"
                     r"\ud800-\udfff\ufffd-\uffff]")


def _convert(raw, fmt, references, declarations=None):
    if not isinstance(raw, bytes) or len(raw) > 4 << 20 or not isinstance(fmt, str) or fmt not in FORMATS:
        raise ValueError("Invalid source format or size")
    text = raw.decode("utf-8-sig")
    if "\0" in text:
        raise ValueError("Unexpected NUL")
    seen = set()
    result = bytearray(b"[")
    try:
        if fmt in {"csv", "tsv"}:
            rows = _table(text, fmt)
        elif fmt == "po":
            rows = _po(text)
        else:
            rows = _xml(text, fmt, declarations)
        for row, target in rows:
            if any(not v or not v.strip() or "\0" in v for v in row.values()):
                raise ValueError("Empty or invalid field")
            if len(seen) >= 20000 or row["id"] in seen:
                raise ValueError("Too many rows or duplicate ID")
            if seen:
                result.extend(b",")
            seen.add(row["id"])
            if references is not None and target and target.strip() and not _UNSAFE.search(target):
                references[row["id"]] = target
            result.extend(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if len(result) >= 8 << 20:
                raise ValueError("Converted source too large")
    except (csv.Error, ET.ParseError) as exc:
        raise ValueError("Malformed source") from exc
    if not seen:
        raise ValueError("No source entries")
    result.extend(b"]")
    return bytes(result)
