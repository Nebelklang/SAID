"""Loss-minimizing export of a single original from a ready SAID text job."""
from collections import Counter
from string import Formatter
from typing import NamedTuple
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

from said.ui import project_formats as formats


_LIMIT = 4 << 20


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _splice(raw, edits):
    result = bytearray()
    last = 0
    for start, end, value in edits:
        _require(last <= start <= end <= len(raw), "Overlapping template changes")
        _require(len(result) + start - last + len(value) <= _LIMIT, "Export size limit")
        result.extend(raw[last:start])
        result.extend(value)
        last = end
    _require(len(result) + len(raw) - last <= _LIMIT, "Export size limit")
    result.extend(raw[last:])
    return bytes(result)


def _cell(value, delimiter, quoted=False):
    if quoted or any(c in value for c in (delimiter, '"', '\r', '\n')):
        return '"' + value.replace('"', '""') + '"'
    return value


def _field(record, delimiter, index):
    """Locate a field in one logical record already validated by csv.reader."""
    start = 0
    for field in range(index + 1):
        end = start
        if record.startswith('"', start):
            while True:
                end = record.find('"', end + 1)
                _require(end >= 0, "Invalid quoted field")
                end += 1
                if not record.startswith('"', end):
                    break
            _require(end == len(record) or record[end] == delimiter, "Ambiguous field")
        else:
            end = record.find(delimiter, start)
            if end < 0:
                end = len(record)
        if field == index:
            return start, end
        start = end + 1
    raise ValueError("Missing target field")


class CatalogIssue(NamedTuple):
    """Zero-based projected entry range. None identifies a document-level issue."""
    code: str
    reason: str
    index: int | None = None
    count: int = 0
    copy_only: bool = False


def review_catalog(raw: bytes, fmt: str, *, target_locale: str) -> tuple[CatalogIssue, ...]:
    """Check template constraints without approval, file access or trial translations.

    A copy-only record still needs the exact accepted existing target. A clean
    template does not guarantee validity of the eventual translation text.
    """
    _require(fmt in {"csv", "tsv", "po"} and isinstance(target_locale, str)
             and target_locale.strip(), "Expected a supported catalog and target locale")
    formats.convert(raw, fmt)
    if fmt == "po":
        return tuple(_po_issues(raw.decode("utf-8-sig"), target_locale))
    return _table(raw, fmt, None, target_locale)


_FLAGS = {"approved", "reviewed", "locked", "final"}
_STATUS = _FLAGS | {"approvedby", "reviewedby", "status", "state", "translate", "reviewstatus"}
_FORMULA = re.compile(r"[\s\ufeff\u200b-\u200f\u2060]*[=+@＝＋－＠-]")


def _status_key(key):
    return re.sub(r"^(?:target|translation)", "", key.replace("_", ""))


def _same_language(value, locale):
    return value.replace("_", "-").casefold() == locale.casefold()


def _protected(key, value):
    if key in _FLAGS and value in {"0", "no", "false"}:
        return False
    return not (key == "translate" and value in {"1", "yes", "true"})


def _table_issues(fields, index, language, status, target, locale):
    if language is not None and fields[language].strip():
        if not _same_language(fields[language].strip(), locale):
            yield CatalogIssue("language", "Template language mismatch", index, 1)
    formula = _FORMULA.match(target)
    if formula and (formula[0][-1] in "=＝" or re.match(
            r"\s*(?:[\w.]+\s*\(|\$?[A-Za-z]{1,3}\$?\d+\b)", target[formula.end():])):
        yield CatalogIssue("formula", "Existing target may contain a spreadsheet formula", index, 1)
    for column, key in status:
        value = fields[column].strip().casefold()
        if not value:
            continue
        if not _protected(key, value):
            continue
        can_copy = bool(target.strip() and not formula and not formats._UNSAFE.search(target))
        reason = ("Status permits only an unchanged target" if can_copy else
                  "Status prevents editing and no safe target can be copied")
        yield CatalogIssue("status", reason, index, 1, can_copy)
        break


def _table(raw, fmt, values, locale):
    text = raw.decode("utf-8-sig")
    stream = io.StringIO(text, newline="")
    reader, names, columns = formats._table_reader(stream, fmt)
    delimiter = reader.dialect.delimiter
    issue = None
    if formats._ambiguous_targets(names, columns, locale):
        issue = CatalogIssue("columns", "Ambiguous translation columns")
    elif not columns and len(names) == formats._MAX_COLUMNS:
        issue = CatalogIssue("width", "No room for an additional target column")
    if issue:
        if values is None:
            return (issue,)
        raise ValueError(issue.reason)
    keys = [formats._target_key(name) for name in names]
    language = next((i for i, key in enumerate(keys) if key in formats._TARGET_LOCALE), None)
    status = [(i, flag) for i, key in enumerate(keys) if (flag := _status_key(key)) in _STATUS]
    issues = []
    output = io.StringIO(newline="")
    start = stream.tell()
    line = text[:start]
    head = line.rstrip("\r\n")
    output.write(head + ("" if columns else delimiter + "target") + line[len(head):])
    index = 0
    for fields in reader:
        end = stream.tell()
        line = text[start:end]
        start = end
        if fields:
            target = fields[columns[0]] if columns else ""
            checks = _table_issues(fields, index, language, status, target, locale)
            if values is None:
                issues.extend(checks)
                index += 1
                continue
            value = values[index]
            for issue in checks:
                _require(issue.copy_only and value == target, issue.reason)
            index += 1
            _require(not _FORMULA.match(value), "Potential spreadsheet formula in translation")
            record = line.rstrip("\r\n")
            if columns:
                if fields[columns[0]] != value:
                    a, b = _field(record, delimiter, columns[0])
                    line = record[:a] + _cell(value, delimiter, record.startswith('"', a)) + line[b:]
            else:
                line = record + delimiter + _cell(value, delimiter) + line[len(record):]
        output.write(line)
    if values is None:
        return tuple(issues)
    _require(index == len(values), "Table entry count changed")
    return (raw[:3] if raw.startswith(b"\xef\xbb\xbf") else b"") + output.getvalue().encode()


def _language(actual, expected):
    _require(_same_language(actual, expected), "Template language mismatch")


# The generic job check does not see named percent conversions, C length
# modifiers, spaced .NET alignment fields, or desktop mnemonic escapes.
_PERCENT = re.compile(
    r"%(?:%|(?:\([^) \t\r\n]+\)|[1-9][0-9]*\$)?[-+#0']*(?:[1-9][0-9]*|\*(?:[1-9][0-9]*\$)?)?"
    r"(?:\.(?:[0-9]*|\*(?:[1-9][0-9]*\$)?))?(?:hh|ll|I32|I64|[hljztL])?[diouxXeEfFgGaAcCsSpnr]|L?[1-9][0-9]*)"
)


# Work on decoded text, not the XML/PO transport escapes. Literal entity
# spellings and backslash counts are part of the resource's runtime syntax.
_LITERAL = re.compile(
    r"(?<!\$)\$+[0-9]+(?![0-9]|[.,][0-9])|&(?:amp|lt|gt|quot|apos|#[0-9]+|#[xX][0-9a-fA-F]+);"
)
_ESCAPED_BREAK = re.compile(r"(?<!\\)\\+[nNr]")


_ESCAPED_INDEX = re.compile(r"(?<!\{)\{\{[0-9]+(?:, *-?[0-9]+)?(?::[^{}]*)?\}\}(?!\})")
_FIELD = re.compile(r"\{(?:[0-9]+|[A-Za-z_]\w*)?[,!:}]")


def _catalog_signature(text, *, table=False):
    fields, ordered, literals = Counter(), [], []
    # Ordinary table content may contain literal brackets or JSON text.
    fields.update(("escaped-index", token) for token in _ESCAPED_INDEX.findall(text))
    parsed = ((text, None, None, None),) if table and not _FIELD.search(text) else Formatter().parse(text)
    for literal, name, spec, conversion in parsed:
        literals.append(literal)
        if name is not None:
            token = ("brace", name, spec, conversion)
            if literal.endswith("$") and name.isidentifier():
                fields[("dollar-brace", name)] += 1
            if not name or "{}" in spec:
                ordered.append(token)
            else:
                fields[token] += 1
    plain = " ".join(literals)
    for match in _PERCENT.finditer(plain):
        value = match[0]
        if value == "%%" or re.match(r"%(?:\(|[1-9][0-9]*\$|L?[1-9][0-9]*$)", value):
            fields[value] += 1
        else:
            ordered.append(value)
    # Doubled markers are literal characters. A mnemonic may move to another
    # letter, but may not disappear or turn into an escaped marker.
    plain = _PERCENT.sub(" ", plain)
    fields.update(("literal", match[0]) for match in _LITERAL.finditer(plain))
    ordered.extend(_ESCAPED_BREAK.findall(plain))
    if not table:
        for marker in ("&", "_"):
            fields[marker * 2] += plain.count(marker * 2)
            visible = plain.replace(marker * 2, " ")
            fields[marker] += len(re.findall(marker + r"(?=[^\W_])", visible))
    fields["{{"] += plain.count("{")
    fields["}}"] += plain.count("}")
    return fields, ordered


def _po_issues(text, locale):
    index = 0
    for fields, fuzzy in formats._po_entries(text):
        if not "".join(fields["msgid"]):
            header = "".join(fields["msgstr"])
            for field in header.splitlines():
                key, separator, lang = field.partition(":")
                if separator and key.strip().casefold() == "language":
                    if not _same_language(lang.strip(), locale):
                        yield CatalogIssue("language", "Template language mismatch")
                        break
            if any(enc.lower() not in {"utf8", "utf-8"}
                   for enc in re.findall(r"(?i)charset\s*=\s*([^\s;]+)", header)):
                yield CatalogIssue("encoding", "Non-UTF-8 PO metadata")
            continue
        plural = "msgid_plural" in fields
        count = 2 if plural else 1
        if plural:
            forms = sum(key.startswith("msgstr[") for key in fields)
            yield CatalogIssue("plural", f"Unsupported PO plural with {forms} target form(s). "
                               "The two source entries do not define a target plural mapping", index, count)
        if fuzzy:
            yield CatalogIssue("fuzzy", "Fuzzy PO requires review in the template", index, count)
        index += count


def _po(raw, values, locale):
    text = raw.decode("utf-8-sig")
    issue = next(_po_issues(text, locale), None)
    if issue:
        raise ValueError(issue.reason)
    entries = formats._po_entries(text)
    # Locate msgstr spans only. The import reader has already validated order,
    # directives, complete quoted strings, and source identities.
    edits = []
    pos = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
    start = end = None
    index = 0
    for line in _lines(raw[pos:]):
        body = line.rstrip(b"\r\n")
        if start is not None and not body.lstrip(b" \t").startswith(b'"'):
            fields, _ = next(entries)
            if "".join(fields["msgid"]):
                if "".join(fields["msgstr"]) != values[index]:
                    edits.append((start, end, json.dumps(values[index], ensure_ascii=False).encode()))
                index += 1
            start = None
        match = re.match(rb'[ \t]*msgstr[ \t]+', body)
        if match:
            start = pos + match.end()
        if start is not None:
            end = pos + len(body.rstrip(b" \t"))
        pos += len(line)
    _require(index == len(values), "Unsupported PO plural or missing translation")
    return _splice(raw, edits)


def _lines(raw):
    for line in io.StringIO(raw.decode(), newline=""):
        body = line.lstrip(" \t")
        _require(not body.startswith(("msgid_plural", "msgstr[")), "Unsupported PO plural")
        yield line.encode()
    yield b""  # Flush the last directive even without a final newline.


def _tag_end(raw, offset):
    quote = None
    for i in range(offset, len(raw)):
        c = raw[i]
        if quote is not None:
            if c == quote:
                quote = None
        elif c in (34, 39):
            quote = c
        elif c == 62:
            return i + 1
    raise ValueError("Unterminated XML tag")


_XML_BREAK = re.compile(rb"&#(?:0*(?:10|13)|x0*[aAdD]);|\r\n?|\n")
_XML_TAB = re.compile(rb"&#(?:0*9|x0*9);|\t")
_CDATA_END = b"]]]]><![CDATA[>"
_CDATA_CR = b"]]>&#13;<![CDATA["


def _editable_cdata(old):
    # Recognize only one section and the exact escape sequences we emit.
    if not old.startswith(b"<![CDATA[") or not old.endswith(b"]]>"):
        return False
    return b"]]>" not in old[9:-3].replace(_CDATA_END, b"\0").replace(_CDATA_CR, b"\0")


def _restore_marks(old, body, regex, *, breaks=False):
    """Reuse a compatible sequence without letting adjacent CR + LF coalesce."""
    marks = regex.finditer(old)
    restored = bytearray()
    last = 0
    for match in regex.finditer(body):
        original = next(marks, None)
        if original is None:
            return None
        if breaks and _is_cr(original[0]) != _is_cr(match[0]):
            return None
        restored.extend(body[last:match.start()])
        if original[0] == b"\n" and restored.endswith(b"\r"):
            restored.extend(b"\r")
        restored.extend(original[0])
        last = match.end()
    if next(marks, None) is not None:
        return None
    restored.extend(body[last:])
    return bytes(restored)


def _is_cr(mark):
    return mark.startswith(b"&") and bool(re.fullmatch(rb"&#(?:0*13|x0*[dD]);", mark))


_PADDING = re.compile(rb"&#(?:0*(?:32|160)|x0*(?:20|[aA]0));|[ \t]|\xc2\xa0|&#(?:0*9|x0*9);")


def _xml_padding(old, body):
    # Reuse encoded horizontal padding only if the approved wording includes it.
    left = right = cursor = 0
    for m in _PADDING.finditer(old):
        if left == m.start():
            left = m.end()
        if cursor != m.start():
            right = m.start()
        cursor = m.end()
    if cursor != len(old):
        right = len(old)
    if right < left:
        return body
    for edge, start in ((old[:left], True), (old[right:], False)):
        if b"&#" not in edge:
            continue
        def decode(m):
            token = m[0]
            if token.endswith((b"160;", b"a0;", b"A0;")):
                return b"\xc2\xa0"
            return b"\t" if token.endswith(b"9;") else b" "
        plain = re.sub(rb"&#[^;]+;", decode, edge)
        if start and body.startswith(plain):
            body = edge + body[len(plain):]
        if not start and body.endswith(plain):
            body = body[:-len(plain)] + edge
    return body


def _xml_spacing(old, body, *, resx=False, cdata=False):
    # XML normalizes physical CR and CRLF to LF, but not numeric references.
    # Work in lockstep without materializing a list of every match.
    if b"\r" not in old and (cdata or b"&#" not in old):
        return body
    regex = re.compile(rb"\r\n?|\n") if cdata else _XML_BREAK

    restored = _restore_marks(old, body, regex, breaks=True)
    if restored is not None:
        body = restored
    elif resx and not cdata:
        _require(not any(m[0].startswith(b"&#") for m in regex.finditer(old)),
                 "RESX encoded line breaks changed")
    if not cdata and b"&#" in old:
        body = _xml_padding(old, body)
    if not cdata and b"&#" in old and b"\t" in body:
        restored = _restore_marks(old, body, _XML_TAB)
        if restored is not None:
            body = restored
    return body


def _xml_text(old, value, *, resx=False):
    if _editable_cdata(old):
        # Split for a literal terminator or CR, which XML would otherwise fold.
        data = value.encode()
        expanded = (len(data) + 12 + data.count(b"]]>") * (len(_CDATA_END) - 3)
                    + data.count(b"\r") * (len(_CDATA_CR) - 1))
        _require(expanded <= _LIMIT, "Export size limit")
        body = data.replace(b"]]>", _CDATA_END).replace(b"\r", _CDATA_CR)
        body = _xml_spacing(old, body, cdata=True)
        return b"<![CDATA[" + body + b"]]>"
    _require(b"<" not in old, "XML translation contains markup or comments")
    body = escape(value).replace("\r", "&#13;").encode()
    return _xml_spacing(old, body, resx=resx)


def _unit_id(attrs, seen):
    key = attrs.get("id")
    _require(key and key.strip() and key not in seen, "Missing or duplicate XLIFF unit ID")
    seen.add(key)
    return key


def xliff_notes(raw: bytes, fmt: str, *, language=None) -> list:
    """Read direct, plain unit notes separately from source, reference and approval.

    A 2.x note belongs to its whole unit. Entries retain their actual imported
    IDs. No note or language is inferred from the source or translated wording.
    """
    _require(fmt in {"xlf", "xliff"}, "Expected XLIFF")
    if language is not None:
        _require(isinstance(language, str) and language.strip(), "Invalid note language")
        language = language.replace("_", "-").casefold()
    return _unit_notes(raw, json.loads(formats.convert(raw, fmt)), language)


def _unit_notes(raw, rows, language=None):
    """Read annotations after either validated projection has pinned the entry sequence."""
    from xml.etree import ElementTree as ET

    root = ET.fromstring(raw.decode("utf-8-sig"), parser=ET.XMLParser(target=formats._BoundedTree()))
    prefix = root.tag[:-len("xliff")]
    modern = root.get("version").startswith("2.")
    unit = prefix + ("unit" if modern else "trans-unit")
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    seen, notes = set(), []
    cursor = 0

    def walk(node, inherited):
        nonlocal cursor
        lang = node.get(xml_lang, inherited)
        if node.tag != unit:
            for child in node:
                walk(child, lang)
            return
        key = _unit_id(node.attrib, seen)
        count = len(node.findall(prefix + "segment")) if modern else 1
        ids = [row["id"] for row in rows[cursor:cursor + count]]
        cursor += count
        _require(len(ids) == count and (ids == [key] if count == 1 else
                 all(i.startswith(key + "/") for i in ids)), "Unexpected XLIFF unit order")
        containers = node.findall(prefix + "notes") if modern else [node]
        items = []
        for container in containers:
            for item in container.findall(prefix + "note"):
                actual = item.get(xml_lang, container.get(xml_lang, lang))
                if language is not None and actual.replace("_", "-").casefold() != language:
                    continue
                _require(not len(item), "Mixed XLIFF note markup")
                text = item.text or ""
                if text.strip():
                    info = {k: item.attrib[k] for k in ("id", "from", "category", "priority",
                                                        "annotates", "appliesTo") if k in item.attrib}
                    items.append(dict(info, text=text, language=actual))
        if items:
            notes.append({"unit": key, "entries": ids, "notes": items})

    walk(root, "")
    _require(cursor == len(rows), "Incomplete XLIFF note binding")
    return notes


def review_xliff(raw: bytes, fmt: str, *, target_locale: str, unit_ids=None):
    """Flat XLIFF only. Inspect the complete input before filtering by native unit ID."""
    from . import xliff_inline as workflow

    _require(fmt in {"xlf", "xliff"} and isinstance(target_locale, str) and target_locale.strip(),
             "Expected XLIFF and a target locale")
    normalized, hints = formats.convert_with_references(raw, fmt)
    rows = json.loads(normalized)
    items = _xml(raw, fmt, rows, target_locale, review_hints=hints)
    selected = workflow._selection(unit_ids, (item.unit_id for item in items))
    return tuple(item for item in items if selected is None or item.unit_id in selected)


def _catalog_rows(data):
    """The two JSON shapes accepted by the project reader, with unique keys."""
    def invalid(_):
        raise ValueError("Non-standard JSON number")

    try:
        doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=invalid)
    except RecursionError as exc:
        raise ValueError("Excessive JSON nesting") from exc
    if isinstance(doc, dict):
        return [dict(id=key, text=value) for key, value in doc.items()]
    _require(isinstance(doc, list) and all(isinstance(row, dict) and "id" in row and "text" in row
                                           for row in doc), "Expected JSON catalog")
    return doc


class _CatalogConflict(ValueError):
    def __init__(self, code, reason):
        self.issue = CatalogIssue(code, reason)
        super().__init__(reason)


def _check_keys(rows):
    import unicodedata

    _require(0 < len(rows) <= 20000, "Invalid catalog size")
    seen = set()
    for row in rows:
        key, value = row["id"], row["text"]
        if (not isinstance(key, str) or not key.strip() or formats._UNSAFE.search(key)
                or any(c in key for c in "\r\n\t\ufeff\u200b")):
            raise _CatalogConflict("unsafe_key", "Catalog key contains invisible controls or is empty")
        normalized = unicodedata.normalize("NFC", key)
        if normalized in seen:
            raise _CatalogConflict("duplicate", "Duplicate or normalization-ambiguous catalog key")
        seen.add(normalized)
        if not isinstance(value, str) or not value.strip() or formats._UNSAFE.search(value):
            raise _CatalogConflict("unsafe_text", "Expected nonempty text without unsafe controls")


def _template_rows(raw, fmt):
    _require(isinstance(raw, bytes) and 0 < len(raw) <= _LIMIT, "Invalid catalog template")
    rows = _catalog_rows(raw) if fmt == "json" else json.loads(formats.convert(raw, fmt))
    if fmt in {"json", "resx"}:
        _check_keys(rows)
    return rows


_LANGUAGE_FIELDS = formats._TARGET_LOCALE | {"lang", "language", "locale", "xml:lang"}


def _metadata_issues(attrs, locale, index):
    for name, flag in attrs.items():
        key = formats._target_key(name.rpartition("|")[2].casefold())
        if key in _LANGUAGE_FIELDS:
            if not isinstance(flag, str) or not _same_language(flag, locale):
                yield CatalogIssue("language", "Template language mismatch", index, 1)
        elif _status_key(key) in _STATUS and flag is not None:
            marker = str(flag).strip().casefold() if isinstance(flag, (bool, str, int)) else "unknown"
            if marker and _protected(_status_key(key), marker):
                yield CatalogIssue("status", "Status permits only an unchanged target", index, 1, True)


def review_pair(source: bytes, reference: bytes, fmt: str, *, target_locale: str) -> tuple[CatalogIssue, ...]:
    """Report template conflicts in reference order, before editing. No approval or I/O."""
    _require(fmt in {"json", "resx"} and isinstance(target_locale, str) and target_locale.strip(),
             "Expected two catalogs and a target locale")
    try:
        rows = _template_rows(source, fmt)
        layout = _template_rows(reference, fmt)
    except _CatalogConflict as exc:
        return (exc.issue,)
    except ValueError:
        return (CatalogIssue("template", "Invalid catalog or duplicate field"),)
    if {r["id"] for r in rows} != {r["id"] for r in layout}:
        return (CatalogIssue("keys", "Catalog key sets differ"),)
    if fmt == "resx":
        return tuple(_xml(reference, fmt, layout, target_locale, review_hints={}))
    return tuple(issue for i, row in enumerate(layout)
                 for issue in _metadata_issues(row, target_locale, i))


def _json_text_spans(text):
    """Input already checked by json.loads. Skip whole metadata values, including nested ones."""
    decoder = json.JSONDecoder()
    ws = re.compile(r"[ \t\r\n]*")

    def skip(pos):
        return ws.match(text, pos).end()

    pos = skip(0)
    array = text[pos] == "["
    if array:
        pos = skip(pos + 1)
    while True:
        pos = skip(pos + 1)  # opening object
        while True:
            key, end = decoder.raw_decode(text, pos)
            start = skip(skip(end) + 1)
            _, end = decoder.raw_decode(text, start)
            if not array or key == "text":
                yield start, end
            pos = skip(end)
            if text[pos] == "}":
                break
            pos = skip(pos + 1)
        pos = skip(pos + 1)
        if not array or text[pos] == "]":
            break
        pos = skip(pos + 1)


def _json_target(raw, rows, texts, locale):
    text = raw.decode("utf-8-sig")
    parts = []
    cursor = 0
    for i, (row, (start, end)) in enumerate(zip(rows, _json_text_spans(text), strict=True)):
        value = texts[row["id"]]
        for issue in _metadata_issues(row, locale, i):
            _require(issue.copy_only and value == row["text"], issue.reason)
        if value != row["text"]:
            parts.append(text[cursor:start])
            parts.append(json.dumps(value, ensure_ascii=False))
            cursor = end
    parts.append(text[cursor:])
    bom = raw[:3] if raw.startswith(b"\xef\xbb\xbf") else b""
    result = bom + "".join(parts).encode()
    _require(_template_rows(result, "json") == [dict(row, text=texts[row["id"]]) for row in rows],
             "JSON target round trip failed")
    return result


def _xml(raw, fmt, values, locale, *, unchanged=(), review_hints=None):
    # The bounded import parser runs first. Expat supplies original UTF-8 byte
    # offsets so declarations, namespace prefixes and unrelated nodes survive.
    parser = expat.ParserCreate(namespace_separator="|")
    resx = fmt == "resx"
    if not resx:
        from dataclasses import replace
        from . import xliff_inline as workflow
        scopes = [workflow._Scope()]
    reviews = []
    stack = []
    slots = []
    namespace = ""
    modern = False
    language_edit = None
    resource_root = ()
    unlabelled_alternatives = set()
    unit_ids = set()
    xml_lang = "http://www.w3.org/XML/1998/namespace|lang"

    def declaration(version, encoding, standalone):
        _require(not encoding or encoding.casefold() in {"utf-8", "utf8"}, "XML encoding mismatch")

    def start(name, attrs):
        nonlocal namespace, modern, language_edit, resource_root
        if not stack:
            namespace = name.rpartition("|")[0]
            modern = not resx and attrs.get("version", "").startswith("2.")
            if modern and "trgLang" not in attrs:
                pos = _tag_end(raw, parser.CurrentByteIndex) - 1
                language_edit = (pos, pos, b" trgLang=" + quoteattr(locale).encode())
        ns, _, tag = name.rpartition("|")
        parent, _, inherited, file_pos = stack[-1] if stack else ("", None, None, None)
        container = "data" if resx else "segment" if modern else "trans-unit"
        if ns != namespace:
            _require(resx or parent != container or tag not in {"source", "target"},
                     "Ambiguous XLIFF field namespace")
            tag = ""
        language = attrs.get(xml_lang, inherited)
        slot = None
        if not resx:
            # Check declarations on the translated path only. Alternative
            # translations and source-language metadata are separate scopes.
            if tag in {"xliff", "file", "body", "group", "unit", "segment", "trans-unit"} or (
                    tag == "target" and parent == container):
                for key in ("target-language", "trgLang"):
                    if key in attrs:
                        _language(attrs[key], locale)
            if tag == "target" and parent == "alt-trans" and file_pos is not None and not language:
                unlabelled_alternatives.add(file_pos)
            if tag == "file" and not modern:
                file_pos = None
                if "target-language" not in attrs:
                    file_pos = _tag_end(raw, parser.CurrentByteIndex) - 1
            if tag == ("unit" if modern else "trans-unit"):
                _unit_id(attrs, unit_ids)
            # Only direct fields of the primary entry carry its workflow.
            active = tag if tag not in {"source", "target"} or parent == container else ""
            scopes.append(workflow._scope(scopes[-1], active, attrs, parser.CurrentLineNumber,
                                          modern, locale, flat=True))
        if resx and not stack:
            resource_root = tuple(_metadata_issues({k: v for k, v in attrs.items() if k != xml_lang},
                                                   locale, None))
        if tag == container:
            slot = {"data_attrs": attrs} if resx else {"scope": scopes[-1]}
            # Only the parent prefix is guaranteed to remain in scope when a
            # new sibling is inserted after a locally prefixed source.
            prefix = b""
            if not resx:
                start_at = parser.CurrentByteIndex + 1
                qname = raw[start_at:_tag_end(raw, start_at) - 1].split(None, 1)[0]
                if b":" in qname:
                    prefix = qname.partition(b":")[0] + b":"
            slots.append((slot, language, prefix, file_pos))
        if not resx and parent == container and tag == "seg-source":
            raise ValueError("Segmented XLIFF 1.x is unsupported")
        if parent == container and tag in ({"value"} if resx else {"source", "target"}):
            current = stack[-1][1]
            _require(tag not in current, "Ambiguous XML field")
            if resx:
                current["value_attrs"] = attrs
                current["effective_lang"] = language
            if tag == "target":
                _require(language_edit is None, "XLIFF target has no declared language")
                if xml_lang in attrs or language:
                    _language(language, locale)
                if "lang" in attrs:
                    _language(attrs["lang"], locale)
                current["line"] = parser.CurrentLineNumber
            if not resx:
                current[tag + "_scope"] = scopes[-1]
            a = parser.CurrentByteIndex
            b = _tag_end(raw, a)
            current[tag] = [a, b]
        stack.append((tag, slot, language, file_pos))

    def end(name):
        tag = stack.pop()[0]
        if not resx:
            scopes.pop()
        if stack and stack[-1][1] is not None and tag in {"value", "source", "target"} and tag in stack[-1][1]:
            span = stack[-1][1][tag]
            span.append(parser.CurrentByteIndex)

    parser.XmlDeclHandler = declaration
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as exc:
        raise ValueError("Invalid XML template") from exc
    _require(len(slots) == len(values), "Unsupported XML structure")
    edits = [language_edit] if language_edit else []
    declared = set()
    for index, ((slot, inherited, prefix, file_pos), value) in enumerate(zip(slots, values)):
        if resx:
            issues = [issue._replace(index=index) for issue in resource_root]
            language = slot["effective_lang"]
            if language and not _same_language(language, locale):
                issues.append(CatalogIssue("language", "Template language mismatch", index, 1))
            for attrs in (slot["data_attrs"], slot["value_attrs"]):
                issues.extend(_metadata_issues({k: v for k, v in attrs.items() if k != xml_lang},
                                               locale, index))
            if review_hints is not None:
                _, start, end = slot["value"]
                old = raw[start:end]
                if b"<" in old and not _editable_cdata(old):
                    issues.append(CatalogIssue("markup", "Inline markup permits only an unchanged value",
                                               index, 1, True))
                reviews.extend(issues)
                continue
            for issue in issues:
                _require(issue.copy_only and index in unchanged, issue.reason)
        else:
            base = slot["scope"]
            src = slot["source_scope"]
            dst = slot.get("target_scope", base)
            scope = base.with_fields(src, dst)
            flags = scope.flags
            if "target" in slot:
                _, start, end = slot["target"]
                old = raw[start:end]
                if b"<" in old and not _editable_cdata(old):
                    flags += (workflow.WorkflowFlag("target", "#markup", "", slot["line"], True),)
            elif inherited:
                _language(inherited, locale)
            if review_hints is not None:
                key = value["id"]
                if key not in review_hints or file_pos is not None:
                    flags = tuple(replace(f, copy_only=False, block_code="cannot_copy")
                                  if f.copy_only else f for f in flags)
                reviews.append(workflow.UnitReview(
                    key, base.unit_id, base.segment_id, value["text"], review_hints.get(key),
                    base.source_language, base.target_language, src.xml_language, dst.xml_language,
                    locale, flags))
                continue
            replace(scope, flags=flags).require_editable(unchanged=index in unchanged and file_pos is None)
        if file_pos is not None and file_pos not in declared:
            # Label only 1.x files for which a translation is actually written.
            _require(file_pos not in unlabelled_alternatives, "Cannot relabel an unmarked alternative")
            edits.append((file_pos, file_pos, b" target-language=" + quoteattr(locale).encode()))
            declared.add(file_pos)
        if index in unchanged:
            continue
        field = "value" if resx else "target"
        if field not in slot:
            _require(not resx and "source" in slot, "Missing XML source")
            body = _xml_text(b"", value)
            pos = _tag_end(raw, slot["source"][2])
            target = prefix + b"target"
            edits.append((pos, pos, b"<" + target + b">" + body + b"</" + target + b">"))
            continue
        a, b, close = slot[field]
        if raw[b - 2:b] == b"/>":
            body = _xml_text(b"", value)
            tag = raw[a + 1:b - 2].split()[0]
            edits.append((b - 2, b, b">" + body + b"</" + tag + b">"))
        else:
            body = _xml_text(raw[b:close], value, resx=resx)
            edits.append((b, close, body))
    return reviews if review_hints is not None else _splice(raw, edits)


class _InlineRows(list):
    """Only _bind attaches the verified template and import projection digests."""
    __slots__ = ("proof",)


def _fixed_xml(raw, patterns):
    cursor = 0
    for pattern in patterns:
        for start, end in pattern.spans:
            yield raw[cursor:start]
            cursor = end
    yield raw[cursor:]


def _render(raw, fmt, rows, texts, locale, *, resx_layout=None, json_layout=None):
    _require(set(texts) == {row["id"] for row in rows}, "Incomplete or unknown translations")
    values = [texts[row["id"]] for row in rows]
    size = 0
    for value in values:
        _require(isinstance(value, str) and value.strip() and not formats._UNSAFE.search(value),
                 "Unsafe or empty translation")
        size += len(value.encode())
        _require(size <= _LIMIT, "Translation size limit")
    if fmt in {"po", "resx", "csv", "tsv", "xlf", "xliff", "json"}:
        table = fmt in {"csv", "tsv", "xlf", "xliff", "json"}
        for row, value in zip(rows, values):
            source = row["text"]
            if table and source == value:
                continue
            _require(_catalog_signature(source, table=table) == _catalog_signature(value, table=table),
                     "Catalog mnemonic or format arguments changed")
            if fmt == "po" and ("\r" in source or "\n" in source):
                _require(re.findall(r"[\r\n]", source) == re.findall(r"[\r\n]", value),
                         "PO line breaks changed")
    if fmt == "json":
        _require(json_layout is not None, "Select a confirmed JSON reference template")
        reference, layout = json_layout
        return _json_target(reference, layout, texts, locale)
    if isinstance(rows, _InlineRows):
        from . import xliff_inline

        _require(fmt in {"xlf", "xliff"} and resx_layout is None and hasattr(rows, "proof"),
                 "Missing inline import binding")
        original, patterns = xliff_inline._inspect(raw, fmt, locale)
        _require(rows.proof == original.origin and json.loads(original.source) == rows,
                 "Inline import binding changed")
        edits = []
        for row, pattern in zip(rows, patterns, strict=True):
            key = row["id"]
            before = xliff_inline._parts(original.references[key], pattern.tokens)
            after = xliff_inline._parts(texts[key], pattern.tokens)
            if before != after:
                pattern.require_editable()
            _require(any(part.strip() for part in after), "Missing translated wording")
            for (start, end), old, new in zip(pattern.spans, before, after, strict=True):
                if old != new:
                    edits.append((start, end, _xml_text(raw[start:end], new)))
        payload = _splice(raw, edits)
        result, revised = xliff_inline._inspect(payload, fmt, locale)
        _require(result.source == original.source and result.references == texts
                 and result.placeholders == original.placeholders
                 and list(_fixed_xml(raw, patterns)) == list(_fixed_xml(payload, revised)),
                 "Inline XLIFF round trip failed")
        return payload
    if fmt in {"csv", "tsv"}:
        payload = _table(raw, fmt, values, locale)
    elif fmt == "po":
        payload = _po(raw, values, locale)
    elif fmt == "resx":
        if resx_layout is not None:
            raw, rows = resx_layout
            values = [texts[row["id"]] for row in rows]
        same = {i for i, row in enumerate(rows) if row["text"] == values[i]}
        payload = _xml(raw, fmt, values, locale, unchanged=same)
    else:
        original, hints = formats.convert_with_references(raw, fmt)
        _require(json.loads(original) == rows, "XLIFF rows differ from imported source")
        # A match only avoids a lexical rewrite. Every ID still needs an
        # accepted value and all language, structural and lock checks run.
        same = {i for i, row in enumerate(rows) if hints.get(row["id"]) == values[i]}
        payload = _xml(raw, fmt, values, locale, unchanged=same)
    normalized, refs = formats.convert_with_references(payload, fmt)
    expected = rows
    if fmt == "resx":
        expected = [dict(row, text=texts[row["id"]]) for row in rows]
    else:
        _require(refs == texts, "Translation round trip failed")
    _require(json.loads(normalized) == expected, "Source or context changed during export")
    return payload


def _path(value, *, new=False, directory=False):
    path = Path(value)
    _require(path.is_absolute() and ".." not in path.parts and not path.drive.startswith("\\\\")
             and path.root != "//",
             "Use absolute local paths")
    if os.name == "nt":
        _require(all(":" not in part and not part.endswith((" ", ".")) and not Path(part).is_reserved()
                     for part in path.parts[1:]), "Unsafe Windows path")
    for item in reversed((path, *path.parents)):
        try:
            meta = item.lstat()
        except FileNotFoundError:
            if new and item == path:
                return path
            raise
        _require(not stat.S_ISLNK(meta.st_mode) and not getattr(meta, "st_file_attributes", 0) & 0x400,
                 "Linked path")
        if item == path and new:
            raise FileExistsError(path)
        test = stat.S_ISDIR if item != path or directory else stat.S_ISREG
        _require(test(meta.st_mode), "Unexpected file type")
    return path


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items), "Duplicate receipt key")
    return result


def _select(record, part):
    _require(record.get("schema") == "said.ui.start.v1" and record.get("layout") == "locale-v1",
             "Expected an imported locale project")
    origin = record["external"]
    if origin["format"] != "collection":
        _require(part is None, "Single imports have no part number")
        return origin, ""
    parts = origin["parts"]
    _require(type(part) is int and 1 <= part <= len(parts) <= 16, "Select a collection part")
    selected = parts[part - 1]
    _require(selected["part"] == part, "Inconsistent part number")
    return selected, f"part{part:02d}/"


def _bind(origin, prefix, template, normalized):
    fmt = origin["format"]
    _require(_sha(template) == origin["sha256"], "Original template changed")
    preview = None
    if "xliff_inline" in origin:
        from . import xliff_inline

        binding = origin["xliff_inline"]
        _require(isinstance(binding, dict), "Invalid inline import binding")
        part = origin.get("part")
        if prefix or "part" in origin:
            _require(type(part) is int and 1 <= part <= 16 and prefix == f"part{part:02d}/",
                     "Wrong inline collection part")
        preview = xliff_inline.read(template, fmt, target_locale=binding.get("target_locale"))
        _require(preview.origin["xliff_inline"] == binding, "Stale inline import binding")
        source = preview.source
    else:
        source = template if fmt == "json" else formats.convert(template, fmt)
    rows = _catalog_rows(source) if fmt == "json" else json.loads(source)
    if fmt in {"json", "resx"}:
        _require(len(template) <= _LIMIT, "Catalog size limit")
        _check_keys(rows)
    if fmt == "json" and (prefix or "part" in origin):
        part = origin.get("part")
        _require(type(part) is int and 1 <= part <= 16 and prefix == f"part{part:02d}/",
                 "Wrong JSON collection part")
    if prefix:
        selected = [row for row in json.loads(normalized) if row["id"].startswith(prefix)]
        _require(len(selected) == origin["count"] and
                 selected == [dict(row, id=prefix + row["id"]) for row in rows],
                 "Collection part differs from template")
    else:
        _require(source == normalized, "Project differs from template")
    if preview is not None:
        rows = _InlineRows(rows)
        rows.proof = preview.origin
    return rows


def _validated(job, sdk, bible, normalized, revision):
    _require(isinstance(revision, str) and revision and sdk.export_revision(job) == revision,
             "Project revision changed")
    rows = _catalog_rows(normalized)
    actual = [(row["id"], row["source"]) for row in sdk._rows(job)]
    _require(actual == [(row["id"], row["text"]) for row in rows], "Inventory differs from source")
    validation = sdk.check(job)
    _require(validation["ok"] and validation["source_fresh"], "Project validation failed")
    accepted = sdk.read_state(job, "translations")["translations"]
    _require(len(accepted) == len(rows) and all(c["ok"] for c in validation["checks"].values()) and
             set(accepted) == set(validation["checks"]) ==
             {row["id"] for row in rows}, "Incomplete project")
    try:
        _path(job / bible.STATE)
    except FileNotFoundError:
        pass
    else:
        bible.require_current_context_locked(job, accepted, text_checks=validation["checks"])
    return {key: item["text"] for key, item in accepted.items()}


def _catalog_layout(raw, origin, rows, external, locale, reference_path, config):
    """Use a separately confirmed catalog only as layout, never as approval."""
    binding = origin.get("reference")
    reference = config.get("reference")
    fmt = origin["format"]
    _require(fmt in {"resx", "json"} and isinstance(binding, dict) and binding.get("format") == fmt
             and isinstance(raw, bytes) and len(raw) <= _LIMIT and _sha(raw) == binding.get("sha256"),
             "Catalog reference does not match the import")
    _require(external.get("reference_locale") == locale and isinstance(reference, dict)
             and reference.get("format") == "json" and Path(reference["path"]) == reference_path,
             "Catalog reference locale mismatch")
    layout = _template_rows(raw, fmt)
    _require({r["id"] for r in layout} == {r["id"] for r in rows}, "Incomplete catalog reference")
    return raw, layout


def _bound_catalog(job, reference_template, origin, rows, record, config, prefix):
    from said.review.files import read_stable_bytes

    locale = config["target_locale"]
    ref_path = job.parent / ("reference-" + locale + ".json")
    external = record["external"]
    layout = _catalog_layout(reference_template, origin, rows, external, locale, ref_path, config)
    ref_data = read_stable_bytes(_path(ref_path), limit=8 << 20)
    _require(_sha(ref_data) == config["reference"]["sha256"], "Stale reference inventory")
    saved = json.loads(ref_data, object_pairs_hook=_unique)
    expected = {prefix + row["id"]: row["text"] for row in layout[1]}
    _require(isinstance(saved, dict) and len(saved) == external.get("matches")
             and {k: v for k, v in saved.items() if k.startswith(prefix)} == expected,
             "Catalog differs from the imported comparison text")
    return layout, ref_path, ref_data


def _bound_resx(job, reference_template, origin, rows, record, config, prefix):
    """Keep the original RESX-only download entry point narrow."""
    _require(origin["format"] == "resx", "Expected RESX")
    return _bound_catalog(job, reference_template, origin, rows, record, config, prefix)


def export(job, template, destination, *, expected_revision: str, part: int | None = None,
           reference_template: bytes | None = None) -> dict:
    """Export a ready job to one new local file. Use text.job.export_revision at review time.

    job is a trusted existing locale workspace. Template and output paths must
    be explicit, absolute and local. No path is taken from the import receipt.
    For paired RESX or JSON, supply the verified target bytes to
    preserve target-side comments, order and formatting. JSON requires this explicit selection.
    """
    from said.core import bible
    from said.review.files import read_stable_bytes
    from said.text import job as sdk

    job = _path(job, directory=True)
    template = _path(template)
    destination = _path(destination, new=True)
    _require(not destination.is_relative_to(job.parent), "Choose a destination outside the workspace")
    with sdk.project_lock(job, "format-export", write_status=False):
        start = _path(job.parent / "start.json")
        source = _path(job.parent / "source.json")
        receipt = read_stable_bytes(start, limit=1 << 20)
        record = json.loads(receipt.decode("utf-8-sig"), object_pairs_hook=_unique)
        origin, prefix = _select(record, part)
        fmt = origin["format"]
        _require(template.suffix.lower() == destination.suffix.lower() == "." + fmt,
                 "Template and destination must match the imported format")
        config = sdk._config(job)
        locale = config["target_locale"]
        _require(job.name == "job-" + locale and locale in record.get("targets", [record["target"]]),
                 "Wrong target locale")
        _require(config["source"]["format"] == "json" and Path(config["source"]["path"]) == source,
                 "Wrong project source")
        normalized = read_stable_bytes(source, limit=8 << 20)
        _require(_sha(normalized) == config["source"]["sha256"], "Stale project source")
        raw = read_stable_bytes(template, limit=_LIMIT)
        rows = _bind(origin, prefix, raw, normalized)
        accepted = _validated(job, sdk, bible, normalized, expected_revision)
        texts = {row["id"]: accepted[prefix + row["id"]] for row in rows}
        if reference_template is not None:
            layout, ref_path, ref_data = _bound_catalog(job, reference_template, origin, rows, record, config, prefix)
            if fmt == "json":
                payload = _render(raw, fmt, rows, texts, locale, json_layout=layout)
            else:
                payload = _render(raw, fmt, rows, texts, locale, resx_layout=layout)
        else:
            payload = _render(raw, fmt, rows, texts, locale)

        def stage(path):
            with _path(path, new=True).open("xb") as stream:
                stream.write(payload)
            _require(read_stable_bytes(_path(path), limit=_LIMIT) == payload, "Staging verification failed")
            _require(sdk._config(job) == config, "Project configuration changed")
            if reference_template is not None:
                _require(read_stable_bytes(_path(ref_path), limit=8 << 20) == ref_data,
                         "Reference inventory changed")
            _require(read_stable_bytes(_path(template), limit=_LIMIT) == raw and
                     read_stable_bytes(_path(start), limit=1 << 20) == receipt and
                     read_stable_bytes(_path(source), limit=8 << 20) == normalized and
                     sdk.export_revision(job) == expected_revision, "Export inputs changed")
            _path(destination, new=True)

        sdk.atomic_new(destination, stage)
        return {"schema": "said.text.format-export.v1", "format": fmt, "part": part,
                "entries": len(rows), "target_locale": locale, "revision": expected_revision,
                "template_sha256": _sha(raw), "source_sha256": _sha(normalized),
                "target_sha256": _sha(payload), "roundtrip": True,
                **({"reference_template_sha256": _sha(reference_template)} if reference_template is not None else {})}
