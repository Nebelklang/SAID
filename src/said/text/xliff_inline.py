"""Opt-in import of paired protected XLIFF codes. No XML writer or file access."""
from dataclasses import dataclass, replace
import json
import re
from xml.etree import ElementTree as ET
from xml.parsers import expat

from . import format_export as adapter


_SCHEMA = "said.xliff.empty-codes.v1"
_TOKEN = re.compile(r"\{SAID_PH_[0-9A-F]{2,32}\}")
_PH_BODY = re.compile(rb"\{(?:[A-Za-z_][A-Za-z0-9_]*|[0-9]+)\}(?=</)")
_ID = re.compile(r"[A-Za-z0-9_.-]{1,16}")
_require = adapter._require


@dataclass(frozen=True)
class Preview:
    source: bytes
    references: dict[str, str]
    origin: dict
    placeholders: dict[str, tuple[str, ...]]
    unchanged_keys: tuple[str, ...] = ()

    @property
    def placeholder_ids(self):
        """Original display IDs, in the same order as the protected tokens."""
        return {key: tuple(bytes.fromhex(t[9:-1]).decode("ascii") for t in tags)
                for key, tags in self.placeholders.items()}


@dataclass(frozen=True)
class WorkflowFlag:
    element: str
    attribute: str
    value: str
    line: int
    copy_only: bool = False
    namespace: str | None = None
    block_code: str | None = None


class PairIssue(ValueError):
    """First structural problem, with a safe category and a one-based XML line."""
    def __init__(self, code, line, message):
        super().__init__(message)
        self.code, self.line = code, line


class WorkflowError(ValueError):
    """Stable reason and location. Never interpolate arbitrary XML values."""
    def __init__(self, code, flag, unit_id=None, segment_id=None):
        self.code = code
        self.flag = flag
        self.unit_id = unit_id
        self.segment_id = segment_id
        reason = {
            "approved": "Approved content is locked",
            "locked": "Translation is disabled",
            "protected_state": "Final or reviewed content is locked",
            "unknown_state": "Unsupported workflow status",
            "copy_only": "An additional workflow flag prevents changing this target",
            "language": "Target language mismatch",
            "cannot_copy": "Protected target requires existing text and a declared target language",
            "markup": "Target markup cannot be rewritten",
        }[code]
        super().__init__(f"{reason} ({flag.element}.{flag.attribute}, line {flag.line})")


@dataclass(frozen=True)
class _Scope:
    unit_id: str | None = None
    segment_id: str | None = None
    source_language: str | None = None
    target_language: str | None = None
    xml_language: str | None = None
    flags: tuple[WorkflowFlag, ...] = ()

    def with_fields(self, source, target):
        return replace(target, flags=source.flags + target.flags[len(self.flags):])

    def require_editable(self, *, unchanged=False):
        for flag in self.flags:
            if flag.block_code:
                raise WorkflowError(flag.block_code, flag, self.unit_id, self.segment_id)
        if not unchanged:
            for flag in self.flags:
                if flag.copy_only:
                    code = "markup" if flag.attribute == "#markup" else "copy_only"
                    raise WorkflowError(code, flag, self.unit_id, self.segment_id)


@dataclass(frozen=True)
class UnitReview:
    entry_id: str
    unit_id: str
    segment_id: str | None
    source_text: str
    target_hint: str | None
    source_language: str | None
    target_language: str | None
    source_xml_language: str | None
    target_xml_language: str | None
    work_language: str
    flags: tuple[WorkflowFlag, ...]

    @property
    def edit_blockers(self):
        return tuple(flag for flag in self.flags if flag.copy_only or flag.block_code)

    @property
    def export_reason(self):
        """A hard lock also prohibits exporting an identical accepted target."""
        for flag in self.flags:
            if flag.block_code:
                return str(WorkflowError(flag.block_code, flag, self.unit_id, self.segment_id))
        return None

    @property
    def edit_reason(self):
        """Safe diagnostic before editing. Absence of blockers is not approval."""
        if reason := self.export_reason:
            return reason
        for flag in self.edit_blockers:
            code = "markup" if flag.attribute == "#markup" else "copy_only"
            return str(WorkflowError(code, flag, self.unit_id, self.segment_id))
        return None


_XML_LANGUAGE = "http://www.w3.org/XML/1998/namespace|lang"
_WORKFLOW_PATH = {"xliff", "file", "body", "group", "unit", "trans-unit", "segment", "source", "target"}


def _scope(parent, tag, attrs, line, modern, locale, *, flat=False):
    if tag not in _WORKFLOW_PATH:
        return parent
    unit = attrs.get("id") if tag in {"unit", "trans-unit"} else parent.unit_id
    segment = attrs.get("id") if tag == "segment" else parent.segment_id
    source, target = parent.source_language, parent.target_language
    if modern and tag == "xliff":
        source, target = attrs.get("srcLang"), attrs.get("trgLang")
    elif not modern and tag == "file":
        source, target = attrs.get("source-language"), attrs.get("target-language")
    if (modern and tag == "xliff" or not modern and tag == "file") and not target and not flat:
        attr = "trgLang" if modern else "target-language"
        raise WorkflowError("language", WorkflowFlag(tag, attr, "", line), unit, segment)
    xml_language = attrs.get(_XML_LANGUAGE, parent.xml_language)
    flags = []
    for key, value in attrs.items():
        namespace, _, attr = key.rpartition("|")
        normalized = attr.casefold().replace("-", "").replace("_", "")
        if normalized not in {"approved", "translate", "state", "substate", "statequalifier",
                              "locked", "status", "reviewstatus"}:
            continue
        extra = bool(namespace) or attr not in {"approved", "translate", "state"}
        flag = WorkflowFlag(tag, attr, value, line, extra, namespace or None)
        code = None
        if not extra:
            if attr == "approved" and value != "no":
                code = "approved" if value == "yes" else "unknown_state"
            if attr == "translate" and value != "yes":
                code = "locked" if value == "no" else "unknown_state"
            if attr == "state" and value not in ({"translated"} if tag == "target" else {"initial", "translated"}):
                terminal = value.casefold() in {"final", "reviewed", "signed-off", "approved"}
                code = "protected_state" if terminal else "unknown_state"
        if code and not flat:
            raise WorkflowError(code, flag, unit, segment)
        flags.append(replace(flag, block_code=code) if code else flag)
    _require(len(parent.flags) + len(flags) <= 256, "Too many inherited XLIFF workflow flags")
    if flat:
        # The flat writer checks languages, including missing targets it can insert.
        return _Scope(unit, segment, source, target, xml_language, parent.flags + tuple(flags))
    for attr in ("trgLang", "target-language", "lang", "xml:lang"):
        if attr in {"lang", "xml:lang"} and tag != "target":
            continue
        value = xml_language if attr == "xml:lang" else attrs.get(attr)
        if attr == "xml:lang" and not value and _XML_LANGUAGE not in attrs:
            continue  # An ancestor may have explicitly cleared xml:lang.
        if value is not None and value.replace("_", "-").casefold() != locale.casefold():
            raise WorkflowError("language", WorkflowFlag(tag, attr, value, line), unit, segment)
    return _Scope(unit, segment, source, target, xml_language, parent.flags + tuple(flags))


@dataclass(frozen=True)
class _Pattern:
    tokens: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]
    scope: _Scope
    source_xml_language: str | None

    def require_editable(self):
        self.scope.require_editable()


def _parts(text, tokens):
    _require(tuple(_TOKEN.findall(text)) == tokens and text.count("SAID_PH_") == len(tokens),
             "Missing, reordered or ambiguous XLIFF marker")
    _require(not re.search(r"\{\{SAID_PH_|\{SAID_PH_[0-9A-F]+\}\}", text),
             "Escaped XLIFF marker")
    return _TOKEN.split(text)


def _scan(raw, locale):
    # Reject DTDs and oversized XML structures before inspecting byte offsets.
    text = raw.decode("utf-8-sig")
    _require("\0" not in text, "Invalid XML encoding")
    root = ET.fromstring(text, parser=ET.XMLParser(target=adapter.formats._BoundedTree()))
    version = root.get("version")
    _require(version in {"1.2", "2.0", "2.1", "2.2"}, "Unsupported XLIFF version")
    modern = version != "1.2"
    unit = "unit" if modern else "trans-unit"
    container = "segment" if modern else unit
    allowed = {"ph"} if modern else {"x", "ph"}
    attributes = {"id", "equiv", "disp"} if modern else {"id", "equiv-text"}
    parser = expat.ParserCreate(namespace_separator="|")
    stack, edits, patterns = [], [], []
    scopes = [_Scope()]
    namespace = None
    current = field = None
    seen, segments = set(), set()

    def plain_only(*args):
        _require(field is None, "Comments, CDATA or instructions inside a field")

    def start(name, attrs):
        nonlocal namespace, current, field
        ns, _, tag = name.rpartition("|")
        if not stack:
            namespace = ns
        parent = stack[-1] if stack else ""
        pos = parser.CurrentByteIndex
        scopes.append(_scope(scopes[-1], tag, attrs, parser.CurrentLineNumber, modern, locale))
        if field is not None:
            if not (ns == namespace and tag in allowed and parent == field
                    and set(attrs) <= attributes and _ID.fullmatch(attrs.get("id", ""))):
                raise PairIssue("code",parser.CurrentLineNumber,"Unsupported or unbound XLIFF code")
            end = adapter._tag_end(raw, pos)
            body = None
            if raw[end - 2:end] != b"/>":
                _require(not modern and tag == "ph" and namespace in {
                    "", "urn:oasis:names:tc:xliff:document:1.2"
                }, "Unsupported XLIFF code body")
                # The bounded XML parse already paired the tags. Require one
                # literal ASCII argument immediately followed by its closing tag.
                match = _PH_BODY.match(raw, end)
                _require(match and b"SAID_PH_" not in match.group(), "Invalid literal placeholder")
                body = match.group()
                end = adapter._tag_end(raw, match.end())
            key = attrs["id"]
            if field == "source":
                _require(key not in seen, "Duplicate placeholder ID in unit")
                seen.add(key)
            codes = current[field]["codes"]
            _require(len(codes) < 128 and len(edits) < 40000, "Too many XLIFF codes")
            token = "{SAID_PH_" + key.encode("ascii").hex().upper() + "}"
            codes.append(((tag, body), attrs, token, pos, end))
            edits.append((pos, end, token.encode()))
        else:
            _require(ns == namespace, "Unexpected XLIFF element namespace")
            if tag == "file":
                _require(parent == "xliff", "Unexpected XLIFF file structure")
            if tag == unit:
                _require("file" in stack and (modern or "body" in stack), "Missing XLIFF file or body")
                unit_id = attrs.get("id", "")
                _require(unit_id.strip() and unit_id == unit_id.strip(), "Missing or ambiguous unit ID")
                seen.clear()
                segments.clear()
            if tag == container:
                _require((not modern or parent == unit) and current is None and len(patterns) < 20000,
                         "Unexpected or excessive XLIFF entries")
                key = attrs.get("id", "")
                _require(key.strip() and key == key.strip() and key not in segments, "Missing or duplicate entry ID")
                segments.add(key)
                current = {}
            elif tag in {"source", "target"}:
                _require(current is not None and parent == container and tag not in current,
                         "Missing or ambiguous source/target pair")
                _require((tag == "source") == (not current), "Expected source then target")
                end = adapter._tag_end(raw, pos)
                if raw[end - 2:end] == b"/>":
                    raise PairIssue("pair",parser.CurrentLineNumber,"Missing target pattern")
                field = tag
                current[tag] = {"start": end, "codes": [], "scope": scopes[-1]}
            elif tag in {"alt-trans", "seg-source", "originalData", "ignorable", "x", "ph", "pc", "g"}:
                raise ValueError("Unsupported XLIFF structure")
        stack.append(tag)

    def end(name):
        nonlocal current, field
        tag = stack.pop()
        scope = scopes.pop()
        if tag == field:
            current[field]["end"] = parser.CurrentByteIndex
            field = None
        elif tag == container:
            if set(current) != {"source","target"}:
                raise PairIssue("pair",parser.CurrentLineNumber,"Both fields are required")
            source, target = current["source"]["codes"], current["target"]
            codes = target["codes"]
            _require([c[:2] for c in source] == [c[:2] for c in codes],
                     "Placeholder type, ID, attributes or order differ")
            starts = [target["start"]] + [c[4] for c in codes]
            ends = [c[3] for c in codes] + [target["end"]]
            src = current["source"]["scope"]
            dst = target["scope"]
            patterns.append(_Pattern(tuple(c[2] for c in codes), tuple(zip(starts, ends, strict=True)),
                                     scope.with_fields(src, dst), src.xml_language))
            current = None

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CommentHandler = parser.ProcessingInstructionHandler = parser.StartCdataSectionHandler = plain_only
    parser.Parse(raw, True)
    _require(edits and patterns, "No paired inline fields")
    return adapter._splice(raw, edits), patterns


def _inspect(raw, fmt, target_locale, *, declarations=None):
    _require(isinstance(raw, bytes) and 0 < len(raw) <= 4 << 20 and isinstance(fmt, str) and fmt in {"xlf", "xliff"},
             "Expected a bounded XLIFF file")
    _require(isinstance(target_locale, str) and
             re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", target_locale), "Invalid target locale")
    try:
        masked, patterns = _scan(raw, target_locale)
    except (ET.ParseError, expat.ExpatError, LookupError) as exc:
        raise ValueError("Invalid inline XLIFF") from exc
    # Feed the exact same plain reader and language/workflow guards as a
    # normal project. No XML tree is serialized, even for this projection.
    source, refs = adapter.formats.convert_with_references(masked, fmt, declarations=declarations)
    rows = json.loads(source)
    _require(len(rows) == len(patterns), "Unexpected inline structure")
    count = len(rows)
    checked = adapter._xml(masked, fmt, [""] * count, target_locale, unchanged=range(count))
    _require(checked == masked, "Incomplete XLIFF language declaration")
    markers = {}
    for row, pattern in zip(rows, patterns, strict=True):
        key = row["id"]
        _require(key in refs and not adapter.formats._UNSAFE.search(row["text"]),
                 "Empty or unsafe XLIFF field")
        _require(any(part.strip() for part in _parts(row["text"], pattern.tokens)), "No translatable source")
        _parts(refs[key], pattern.tokens)
        markers[key] = pattern.tokens
    origin = {"format": fmt, "sha256": adapter._sha(raw), "xliff_inline": {
        "schema": _SCHEMA, "target_locale": target_locale, "source_sha256": adapter._sha(source)}}
    return Preview(source, refs, origin, markers), patterns


def read_declared(raw: bytes, fmt: str, *, declarations=None) -> Preview:
    """Discover one declared target, then require the same validated inline projection."""
    from said.core.project import canonical_locale

    _require(isinstance(raw, bytes) and 0 < len(raw) <= 4 << 20 and fmt in {"xlf", "xliff"},
             "Expected a bounded XLIFF file")
    try:
        root = ET.fromstring(raw.decode("utf-8-sig"), parser=ET.XMLParser(target=adapter.formats._BoundedTree()))
    except (ET.ParseError, LookupError) as exc:
        raise ValueError("Invalid inline XLIFF") from exc
    if root.get("version") == "1.2":
        codes = [item.get("target-language", "") for item in root if item.tag.rpartition("}")[2] == "file"]
    else:
        codes = [root.get("trgLang", "")]
    _require(codes and all(codes), "Expected an explicit target")
    langs = {canonical_locale(code) for code in codes}
    _require(len(langs) == 1, "Conflicting target languages")
    return read(raw, fmt, target_locale=langs.pop(), declarations=declarations)


def codes(source):
    return [{"id":bytes.fromhex(t[9:-1]).decode("ascii"), "marker":t}
            for t in _TOKEN.findall(source)]


def check_wording(source, text):
    """Use the exporter's exact marker constraints during local editing."""
    parts = _parts(text, tuple(_TOKEN.findall(source)))
    _require(any(part.strip() for part in parts), "Missing translated wording")


def read(raw: bytes, fmt: str, *, target_locale: str, declarations=None) -> Preview:
    """Return normal source bytes, unapproved hints and binding for an explicit import."""
    preview, patterns = _inspect(raw, fmt, target_locale, declarations=declarations)
    hints = {k: v for k, v in preview.references.items()
             if any(part.strip() for part in _parts(v, preview.placeholders[k]))}
    unchanged_keys = tuple(key for key, pattern in zip(preview.placeholders, patterns, strict=True)
                           if any(flag.copy_only for flag in pattern.scope.flags))
    return Preview(preview.source, hints, preview.origin, preview.placeholders, unchanged_keys)


def review_units(raw: bytes, fmt: str, *, target_locale: str, unit_ids=None) -> tuple[UnitReview, ...]:
    """Inspect the entire template first. Selection only filters the returned view."""
    preview, patterns = _inspect(raw, fmt, target_locale)
    selected = _selection(unit_ids, (p.scope.unit_id for p in patterns))
    items = []
    for row, pattern in zip(json.loads(preview.source), patterns, strict=True):
        scope = pattern.scope
        if selected is not None and scope.unit_id not in selected:
            continue
        key = row["id"]
        target = preview.references[key]
        hint = target if any(t.strip() for t in _parts(target, pattern.tokens)) else None
        items.append(UnitReview(key, scope.unit_id, scope.segment_id, row["text"], hint,
                                scope.source_language, scope.target_language, pattern.source_xml_language,
                                scope.xml_language, target_locale, scope.flags))
    return tuple(items)


def _selection(unit_ids, known):
    selected = None
    if unit_ids is not None:
        _require(isinstance(unit_ids, (list, tuple, set, frozenset)) and unit_ids
                 and all(isinstance(k, str) and k for k in unit_ids), "Expected explicit XLIFF unit IDs")
        selected = set(unit_ids)
        _require(selected <= set(known), "Unknown XLIFF unit ID")
    return selected
