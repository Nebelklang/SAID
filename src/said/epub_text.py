"""Map reading order to byte ranges. Export never serializes a chapter DOM."""
from said._display_copy import messages as _said_display_copy

import io
import posixpath
import re
import zipfile
import zlib
from urllib.parse import quote, unquote
from xml.parsers import expat
from xml.sax.saxutils import escape

from said.core.provenance import hash_bytes

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {
    "p",
    "div",
    "section",
    "article",
    "li",
    "pre",
    "blockquote",
    *HEADINGS,
    "tr",
    "td",
    "dt",
    "dd",
    "figcaption",
    "aside",
    "address",
    "header",
    "footer",
    "nav",
}
OMIT = {"script", "style", "svg", "math", "object", "iframe", "template", "noscript"}


SVG_NS = "http://www.w3.org/2000/svg}"
SVG_SKIP = (OMIT - {"svg"}) | {
    "defs",
    "symbol",
    "metadata",
    "title",
    "desc",
    "clippath",
    "mask",
    "pattern",
    "marker",
    "foreignobject",
}


_XML_GAP = re.compile(rb"&#(?:0*(?:32|9|10|13)|x0*(?:20|9|[aAdD]));")


def _text_bounds(chunk, cdata):
    """Retain numeric XML whitespace references with the surrounding markup."""
    left = len(chunk) - len(chunk.lstrip(b" \t\r\n"))
    right = len(chunk.rstrip(b" \t\r\n"))
    if cdata or b"&#" not in chunk:
        return left, right
    # Match each reference once. A suffix search across repeated spaces can
    # become quadratic on a large chapter.
    boundary = None
    prefix = True
    last = 0
    for match in _XML_GAP.finditer(chunk):
        if prefix:
            prefix = not chunk[left : match.start()].strip(b" \t\r\n")
            if prefix:
                left = match.end()
        if boundary is None or chunk[last : match.start()].strip(b" \t\r\n"):
            boundary = match.start()
        last = match.end()
    if boundary is not None and not chunk[last:].strip(b" \t\r\n"):
        right = len(chunk[:boundary].rstrip(b" \t\r\n"))
    left += len(chunk[left:]) - len(chunk[left:].lstrip(b" \t\r\n"))
    return left, right


def chapter(
    raw,
    kind="body",
    *,
    split_pre=True,
    side_text=None,
    language=None,
    headings=None,
    document_titles=None,
):
    """Only turn visible character data into editable slots, preserving original markup."""
    parser = expat.ParserCreate("UTF-8", "}")
    stack = []
    svg = []
    lines = []
    runs = []
    pending = []
    heading_stack = []
    title_chars = []
    title_offset = None
    start = 0
    spacing = ""
    breaks = 0
    cdata = False

    def flush():
        nonlocal spacing
        if not pending:
            return
        text = "".join(pending)
        pending.clear()
        if "pre" not in stack:
            text = re.sub(r"[ \t\r\n]+", " ", text)
        annotation = side_text is not None and "ruby" in stack and "rt" in stack
        if not text.strip(" \t"):
            if annotation:
                return
            spacing += text
            return
        end = parser.CurrentByteIndex
        chunk = raw[start:end]
        left, right = _text_bounds(chunk, cdata)
        if annotation:
            side_text(
                (start + left, start + right, "", text.strip(" \t"), "", "rt", cdata),
                runs[-1][0] if runs else None,
            )
            return
        runs.append(
            (
                start + left,
                start + right,
                spacing + text[: len(text) - len(text.lstrip(" \t"))],
                text.strip(" \t"),
                text[len(text.rstrip(" \t")) :],
                stack[-1],
                cdata,
            )
        )
        spacing = ""

    def boundary(count):
        nonlocal breaks, spacing
        flush()
        if runs:
            lines.append((breaks, runs.copy()))
            runs.clear()
            breaks = 0
        if lines:
            breaks = breaks + 1 if count == 1 else max(breaks, 2)
        spacing = ""

    def visible():
        if side_text is not None and "ruby" in stack and "rp" in stack:
            return False
        if kind == "metadata":
            return (
                len(stack) > 1
                and stack[-2] == "metadata"
                and stack[-1] in ("title", "language")
            )
        if kind == "ncx":
            return len(stack) > 1 and stack[-2] == "navlabel" and stack[-1] == "text"
        if "svg" in stack and kind in ("reading", "graphic"):
            return bool(
                svg
                and svg[-1]
                and "text" in stack
                and not SVG_SKIP.intersection(stack)
                and (stack[0] == "svg" or "body" in stack)
            )
        return kind != "graphic" and "body" in stack and not OMIT.intersection(stack)

    def opening(name, attrs):
        nonlocal title_offset
        flush()
        if title_offset is not None:
            document_titles.append(None)
            title_offset = None
        if (
            document_titles is not None
            and stack == ["html", "head"]
            and name in ("title", "http://www.w3.org/1999/xhtml}title")
        ):
            title_chars.clear()
            title_offset = parser.CurrentByteIndex
        tag = name.rsplit("}", 1)[-1].lower()
        if language is not None and (
            (not stack and tag == "html") or (stack == ["html"] and tag == "body")
        ):
            runs = []
            for key, attr in (
                ("lang", b"lang"),
                ("http://www.w3.org/XML/1998/namespace}lang", b"xml:lang"),
            ):
                if key not in attrs:
                    continue
                span = _attribute_span(raw, parser.CurrentByteIndex, attr)
                if not span or not attrs[key].strip() or len(attrs[key]) > 128:
                    runs = []
                    break
                runs.append((*span, "", attrs[key], "", "language", False))
            if runs:
                language(tag, runs)
            elif (
                not stack
                and name in ("html", "http://www.w3.org/1999/xhtml}html")
                and "lang" not in attrs
                and "http://www.w3.org/XML/1998/namespace}lang" not in attrs
            ):
                # Bind insertion to the parsed opening token, including its
                # original prefix. Comments and attribute literals cannot match.
                token = _TAG.match(raw, parser.CurrentByteIndex)
                if token:
                    language(tag, [(*token.span(), "", "", "", "language", False)])
        if visible():
            if side_text is not None and tag == "img" and attrs.get("alt", "").strip():
                span = _attribute_span(raw, parser.CurrentByteIndex, b"alt")
                if span:
                    side_text((*span, "", attrs["alt"], "", "img-alt", False), None)
            if tag in BLOCKS:
                boundary(2)
            elif tag == "br":
                boundary(1)
        if headings is not None and tag in HEADINGS:
            heading_stack.append(len(lines))
        stack.append(tag)
        svg.append(name.startswith(SVG_NS))
        if tag == "text" and visible() and "svg" in stack:
            boundary(2)

    def closing(name):
        nonlocal title_offset
        flush()
        if title_offset is not None and stack == ["html", "head", "title"]:
            end = parser.CurrentByteIndex
            chunk = raw[title_offset:end]
            text = "".join(title_chars).strip(" \t\n\r")
            if text and len(text) <= 4096 and b"<" not in chunk:
                left, right = _text_bounds(chunk, False)
                left += len(chunk[left:]) - len(chunk[left:].lstrip())
                right = len(chunk[:right].rstrip())
                document_titles.append(
                    (
                        title_offset + left,
                        title_offset + right,
                        "",
                        text,
                        "",
                        "document-title",
                        False,
                    )
                )
            else:
                document_titles.append(None)
            title_offset = None
        if visible() and (stack[-1] in BLOCKS or kind in ("metadata", "ncx")):
            boundary(2)
        if stack[-1] == "text" and "svg" in stack and visible():
            boundary(2)
        if headings is not None and stack[-1] in HEADINGS:
            first = heading_stack.pop()
            # Preserve the individual editor rows, sharing a heading identifier.
            if not heading_stack:
                for line in range(first, len(lines)):
                    headings[line] = first
        stack.pop()
        svg.pop()

    def characters(text):
        nonlocal start, title_offset
        if title_offset is not None and stack == ["html", "head", "title"]:
            if not title_chars:
                title_offset = parser.CurrentByteIndex
            title_chars.append(text)
            return
        if visible():
            if split_pre and "pre" in stack and text == "\n":
                boundary(1)
                return
            if not pending:
                start = parser.CurrentByteIndex
            pending.append(text)

    def section(value):
        nonlocal cdata, title_offset
        if title_offset is not None:
            document_titles.append(None)
            title_offset = None
        flush()
        cdata = value

    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    parser.CharacterDataHandler = characters
    parser.CommentHandler = lambda *_: flush()
    parser.ProcessingInstructionHandler = lambda *_: flush()
    parser.StartCdataSectionHandler = lambda: section(True)
    parser.EndCdataSectionHandler = lambda: section(False)
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as exc:
        raise ValueError("Invalid EPUB chapter") from exc
    boundary(2)
    return lines


def index(
    files,
    paths,
    *,
    kind="body",
    prefix="",
    split_pre=True,
    extras=None,
    languages=None,
    missing_languages=None,
    headings=None,
    document_titles=None,
):
    layout = {}
    locations = {}
    content = []
    number = 0
    total = 0
    notes = {}

    def register_language(tag, runs):
        # Keep identifiers separate from the existing alt and ruby numbering.
        missing = not runs[0][3]
        fields = missing_languages if missing else languages
        if fields is None:
            return
        if len(fields) >= 1000:
            raise ValueError("Too many language fields")
        key = ("lang-add-" if missing else "lang-") + str(len(fields))
        values = [] if missing else [r[3] for r in runs]
        fields[key] = {
            "path": path,
            "scope": tag,
            "languages": values,
            "parts": [list(runs[0][2:6])],
        }
        locations[key] = (path, runs)

    def collect(run, anchor):
        nonlocal total
        tag = run[5]
        total += len(run[3])
        if len(extras) >= 10000 or total > 500000:
            raise TextLimitError("Too many annotations")
        key = ("ruby-" if tag == "rt" else "alt-") + str(len(extras))
        extras[key] = {"path": path, "parts": [list(run[2:6])]}
        locations[key] = (path, [run])
        if anchor is not None:
            notes.setdefault(anchor, []).append(key)

    for path in paths:
        notes.clear()
        titles = {} if headings is not None else None
        starts = {}
        head = [] if document_titles is not None else None
        for i, (gap, runs) in enumerate(
            chapter(
                files[path],
                kind,
                split_pre=split_pre,
                side_text=collect if extras is not None else None,
                language=register_language if languages is not None else None,
                headings=titles,
                document_titles=head,
            )
        ):
            if content:
                gap = gap if i else 2
                content.append("\n" * gap)
                number += gap
            parts = [
                [before, value, after, tag]
                for _, _, before, value, after, tag, _ in runs
            ]
            parts[0][0] = parts[-1][2] = ""
            text = compose(parts, [])
            total += len(text)
            # Ruby-heavy paragraphs have short fragments. Keep one logical
            # paragraph and page through its fields in the editor.
            if total > 500000 or number > 20000 or len(parts) > 1024:
                raise TextLimitError("EPUB text limit")
            key = prefix + str(number)
            if titles and i in titles:
                headings[key] = starts.setdefault(titles[i], key)
            layout[key] = {"path": path, "parts": parts}
            readings = [k for run in runs for k in notes.get(run[0], ())]
            if readings:
                layout[key]["readings"] = readings
            locations[key] = (path, runs)
            content.append(text)
        if head and len(head) == 1 and head[0] is not None:
            key = "document-title-" + str(len(document_titles))
            document_titles[key] = {"path": path, "parts": [list(head[0][2:6])]}
            locations[key] = (path, head)
    return "".join(content), layout, locations


def compose(parts, changes):
    return "".join(
        before + ((changes[i] if changes else "") or text) + after
        for i, (before, text, after, _) in enumerate(parts)
    )


LANGUAGE = re.compile(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*")


def targets(layout, key, value):
    parts = layout[key]["parts"]
    values = value if isinstance(value, list) else [value]
    if len(parts) != len(values) or any(
        not isinstance(s, str)
        or len(s) > 500000
        or re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", s)
        for s in values
    ):
        raise ValueError("Invalid EPUB translation")
    for part, target in zip(parts, values, strict=True):
        if (
            part[3] == "document-title"
            and target
            and (not target.strip() or len(target) > 4096)
        ):
            raise ValueError("Invalid document title")
        if part[3] == "language" and target and not LANGUAGE.fullmatch(target):
            raise ValueError("Invalid language tag")
    return values


def _word_edge(text):
    from unicodedata import name

    return text.isalpha() and name(text, "").startswith("LATIN ")


def spacing_hints(parts, values):
    """Offer reversible, local suggestions for newly joined Latin words only."""
    excluded = {"sup", "sub", "pre", "code", "rt", "rp", "ruby", "rb", "text", "tspan"}
    inline = {"em", "strong", "b", "i", "a", "u", "s"}
    for i in range(1, len(parts)):
        _, original_left, after, left_tag = parts[i - 1]
        before, original_right, _, right_tag = parts[i]
        if after or before or left_tag in excluded or right_tag in excluded:
            continue
        left = values[i - 1] or original_left
        right = values[i] or original_right
        if not (_word_edge(left[-1]) and _word_edge(right[0])):
            continue
        if _word_edge(original_left[-1]) and _word_edge(original_right[0]):
            continue
        space = next(
            (
                c
                for c in (original_left[-1], original_right[0])
                if c in ("\u00a0", "\u202f")
            ),
            " ",
        )
        # Keep the new separator outside emphasis or a link where possible.
        append = right_tag in inline and left_tag not in inline
        yield {
            "boundary": i,
            "slot": i - 1 if append else i,
            "append": append,
            "space": space,
            "left": left[-32:],
            "right": right[:32],
        }


def spacing_review(doc, start=0):
    """Paginate only changed reading passages, never edit a draft during review."""
    if type(start) is not int or not 0 <= start <= 500000:
        raise ValueError("Invalid offset")
    items = []
    total = 0
    for key, line in doc["epub"].items():
        if key not in doc["edits"] or key in doc.get("pending", {}):
            continue
        values = targets(doc["epub"], key, doc["edits"][key])
        for hint in spacing_hints(line["parts"], values):
            if start <= total < start + 12:
                items.append({**hint, "cursor": int(key), "path": line["path"]})
            total += 1
    return {"items": items, "total": total}


class TextLimitError(ValueError):
    """Valid exported content that is too long to open in the editor."""


class EditorError(ValueError):
    """Fixed UI copy only. Do not include source content in browser errors."""

    def __init__(self, message, english):
        super().__init__(message)
        self.english = english


class ParagraphError(EditorError):
    """Report a marker position without disclosing any book content."""


def phrase_slots(parts):
    """Return marked runs if each plain fragment has unambiguous boundaries."""
    if not 2 <= len(parts) <= 17:
        return []
    marks = []
    plain = {
        "p",
        "span",
        "div",
        "li",
        "blockquote",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "figcaption",
    }
    for i, (_, _, _, tag) in enumerate(parts):
        if tag in {"em", "strong", "i", "b", "u", "s", "a"}:
            marks.append(i)
        elif tag not in plain or (i and parts[i - 1][3] in plain):
            return []
    return marks if len(marks) <= 8 else []


def _phrase_range(sentence, source, selection, number):
    if selection is None:
        start = sentence.find(source)
        if start < 0 or sentence.find(source, start + 1) >= 0:
            raise ParagraphError(f"Textteil {number} im Zielsatz markieren.", f"Select the words for part {number} in the translated sentence.")
        end = start + len(source)
        if (start and _word_edge(sentence[start - 1]) and _word_edge(source[0])) or (
            end < len(sentence) and _word_edge(source[-1]) and _word_edge(sentence[end])
        ):
            raise ParagraphError(
                f"{_said_display_copy['epub_text.message_8']}{number}{_said_display_copy['epub_text.message_9']}", f"Check the word boundary and select part {number}."
            )
        return start, end
    if not (
        isinstance(selection, list)
        and len(selection) == 2
        and all(type(n) is int for n in selection)
        and 0 <= selection[0] < selection[1] <= len(sentence)
    ):
        raise ParagraphError(f"Textteil {number} im Zielsatz markieren.", f"Select the words for part {number} in the translated sentence.")
    return selection


def align_phrase(doc, sentence, selection=None):
    """Keep marked runs in XML order and preserve every intervening gap."""
    from said.text.protection import SENTINEL

    parts = doc["epub"][str(doc["cursor"])]["parts"]
    marks = phrase_slots(parts)
    if (
        not marks
        or not isinstance(sentence, str)
        or not 1 <= len(sentence) <= 500000
        or any(c in sentence for c in "⟦⟧")
    ):
        raise ParagraphError(_said_display_copy['epub_text.message_1'], "Use the numbered fields for this paragraph.")
    if selection is None:
        selection = [None] * len(marks)
    elif len(marks) == 1:
        selection = [selection]
    if not isinstance(selection, list) or len(selection) != len(marks):
        raise ParagraphError(_said_display_copy['epub_text.message_2'], "Check the selection for each marked phrase.")
    values = []
    position = 0
    for index, chosen in zip(marks, selection, strict=True):
        start, end = _phrase_range(sentence, parts[index][1], chosen, index + 1)
        if start < position:
            raise ParagraphError(
                f"{_said_display_copy['epub_text.message_10']}{index + 1}{_said_display_copy['epub_text.message_11']}", f"Check the order and overlap at part {index + 1}."
            )
        gap = parts[index - 1][2] + parts[index][0] if index else ""
        if len(values) < index:
            if not sentence[position:start].endswith(gap):
                raise ParagraphError(
                    f"{_said_display_copy['epub_text.message_18']}{index + 1}{_said_display_copy['epub_text.message_19']}", f"Match the original spacing before part {index + 1}."
                )
            values.append(sentence[position : start - len(gap)])
        elif sentence[position:start] != gap:
            raise ParagraphError(
                f"{_said_display_copy['epub_text.message_20']}{index + 1}{_said_display_copy['epub_text.message_21']}", f"No free text field precedes part {index + 1}."
            )
        values.append(sentence[start:end])
        position = end
        if index + 1 < len(parts) and index + 1 not in marks:
            gap = parts[index][2] + parts[index + 1][0]
            if not sentence.startswith(gap, end):
                raise ParagraphError(
                    f"{_said_display_copy['epub_text.message_22']}{index + 1}{_said_display_copy['epub_text.message_23']}", f"Match the original spacing after part {index + 1}."
                )
            position += len(gap)
    if len(values) < len(parts):
        values.append(sentence[position:])
    elif position != len(sentence):
        raise ParagraphError(
            _said_display_copy['epub_text.message_12'], "No free text field follows the last selection."
        )
    draft = "".join(SENTINEL.format(i + 1) + v for i, v in enumerate(values))
    review = paragraph(doc, draft)
    if review["preview"] != sentence:
        raise ParagraphError(_said_display_copy['epub_text.message_3'], "Text mismatch. Check the selections manually.")
    return {"draft": draft, **review}


def paragraph(doc, draft=None):
    """Offer one numbered paragraph and validate a revision without applying it."""
    from said.text.protection import SENTINEL

    key = str(doc["cursor"])
    layout = doc["epub"]
    parts = layout[key]["parts"]
    previous = targets(layout, key, doc["edits"].get(key, [""] * len(parts)))
    visible = [old or part[1] for part, old in zip(parts, previous, strict=True)]
    if any("⟦" in text or "⟧" in text for text in visible):
        raise ParagraphError(
            _said_display_copy['epub_text.message_4'], "The text contains marker characters. Edit the individual fields instead."
        )
    markers = [SENTINEL.format(i + 1) for i in range(len(parts))]
    if draft is None:
        slots = phrase_slots(parts)
        return {
            "draft": "".join(
                mark + text for mark, text in zip(markers, visible, strict=True)
            ),
            "source": compose(parts, []),
            "phrase": slots[0] if len(slots) == 1 else None,
            "phrases": slots,
        }
    if not isinstance(draft, str) or len(draft) > 1050000:
        raise ValueError("Invalid passage length")
    # XML slot positions are fixed. Generic text placeholders can move, but
    # these markers must each occur exactly once and in the original order.
    chunks = re.split(r"(⟦[0-9]{1,4}⟧)", draft, maxsplit=len(parts) + 1)
    if chunks[0]:
        raise ParagraphError(_said_display_copy['epub_text.message_5'], "Start the paragraph with ⟦1⟧.")
    actual = chunks[1::2]
    for i, expected in enumerate(markers):
        if i >= len(actual) or actual[i] != expected:
            raise ParagraphError(
                f"{_said_display_copy['epub_text.message_13']}{i + 1}{_said_display_copy['epub_text.message_14']}{expected}{_said_display_copy['epub_text.message_15']}", f"Keep all markers in order. Expected {expected} at position {i + 1}."
            )
    if len(actual) > len(markers):
        raise ParagraphError(f"{_said_display_copy['epub_text.message_6']}{markers[-1]}{_said_display_copy['epub_text.message_7']}", f"Extra marker after {markers[-1]}.")
    values = []
    for i, text in enumerate(chunks[2::2]):
        if not text.strip() or "⟦" in text or "⟧" in text:
            raise ParagraphError(
                f"{_said_display_copy['epub_text.message_16']}{markers[i]}{_said_display_copy['epub_text.message_17']}", f"Add text at {markers[i]} and check the brackets."
            )
        if text == visible[i]:
            values.append(previous[i])
        else:
            values.append("" if text == parts[i][1] else text)
    targets(layout, key, values)
    return {
        "values": values,
        "preview": compose(parts, values),
        "spacing": list(spacing_hints(parts, values))[:12],
        "changed": sum(a != b for a, b in zip(values, previous, strict=True)),
    }


_TAG = re.compile(rb"<[^\s/>]+")
_ATTR = re.compile(rb"""\s+([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _attribute_span(raw, start, key, *, outer=False):
    match = _TAG.match(raw, start)
    while match:
        match = _ATTR.match(raw, match.end())
        if match and (
            match[1] == key
            or (
                key == b":href"
                and match[1].endswith(key)
                and not match[1].startswith(b"xmlns:")
            )
        ):
            return (
                match.span() if outer else match.span(2 if match[2] is not None else 3)
            )
    return None


XLINK_HREF = "http://www.w3.org/1999/xlink}href"


def svg_image_attribute(attrs, *, element=False):
    """Only one unambiguous regular or XLink href. Never resolve other namespaces."""
    xlink = ("{" if element else "") + XLINK_HREF
    keys = [key for key in attrs if key == "href" or key.endswith("}href")]
    return keys[0] if len(keys) == 1 and keys[0] in ("href", xlink) else None


def image_links(files, paths, *, image_label=None, svg_images=True):
    """Locate direct local raster references in validated reading documents."""
    links = {}

    def collect(path):
        raw = files[path]
        parser = expat.ParserCreate("UTF-8", "}")
        local = []
        unsupported = False
        stack = []

        def start(name, attrs):
            nonlocal unsupported
            tag = name.rsplit("}", 1)[-1]
            if tag == "base" or "http://www.w3.org/XML/1998/namespace}base" in attrs:
                unsupported = True
            in_svg, skip = stack[-1] if stack else (False, False)
            in_svg = in_svg or name == SVG_NS + "svg"
            skip = skip or tag.lower() in SVG_SKIP
            stack.append((in_svg, skip))
            if tag == "img" and "src" in attrs and "srcset" not in attrs:
                key, attribute = "src", b"src"
            elif svg_images and in_svg and not skip and name == SVG_NS + "image":
                key = svg_image_attribute(attrs)
                if key is None:
                    return
                attribute = b"href" if key == "href" else b":href"
            else:
                return
            src = unquote(attrs[key])
            if not src or src.startswith("/") or any(c in src for c in ":\\?#"):
                return
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), src))
            if target not in files:
                return
            span = _attribute_span(raw, parser.CurrentByteIndex, attribute)
            if span:
                local.append((target, span))
                if image_label is not None:
                    image_label(
                        target,
                        path,
                        span,
                        attrs.get("alt" if key == "src" else "aria-label", ""),
                    )

        parser.StartElementHandler = start
        parser.EndElementHandler = lambda name: stack.pop()
        parser.Parse(raw, True)
        if not unsupported:
            for target, span in local:
                links.setdefault(target, []).append((path, span))

    for path in paths:
        collect(path)
    return links


def cover_binding(raw, opf):
    """Match one raster manifest item to every declared library cover slot."""
    parser = expat.ParserCreate("UTF-8", "}")
    stack = []
    items = {}
    modern = []
    legacy = []
    unsafe = False

    def start(name, attrs):
        nonlocal unsafe
        tag = name.rsplit("}", 1)[-1]
        if "http://www.w3.org/XML/1998/namespace}base" in attrs:
            unsafe = True
        if stack == ["package", "manifest"] and tag == "item":
            key = attrs.get("id", "")
            if not key or key in items:
                unsafe = True
            items[key] = attrs
            props = attrs.get("properties", "").split()
            if "cover-image" in props:
                if props != ["cover-image"]:
                    unsafe = True
                modern.append(
                    (
                        key,
                        _attribute_span(
                            raw, parser.CurrentByteIndex, b"properties", outer=True
                        ),
                    )
                )
        if (
            stack == ["package", "metadata"]
            and tag == "meta"
            and attrs.get("name") == "cover"
        ):
            legacy.append(
                (
                    attrs.get("content", ""),
                    _attribute_span(raw, parser.CurrentByteIndex, b"content"),
                )
            )
        stack.append(tag)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: stack.pop()
    parser.Parse(raw, True)
    fields = modern + legacy
    if (
        unsafe
        or len(modern) > 1
        or len(legacy) > 1
        or len({key for key, _ in fields}) != 1
        or any(not span for _, span in fields)
    ):
        return None
    item = items.get(fields[0][0], {})
    href = unquote(item.get("href", ""))
    if (
        item.get("media-type") not in ("image/png", "image/jpeg")
        or not href
        or href.startswith("/")
        or any(ch in href for ch in ":\\?#")
    ):
        return None
    return {
        "path": posixpath.normpath(posixpath.join(posixpath.dirname(opf), href)),
        "property": modern[0][1] if modern else None,
        "meta": legacy[0][1] if legacy else None,
    }


def link_pngs(files, opf, links, replacements, *, cover=None):
    """Keep the original resource and redirect only the selected direct img slots."""
    patches = {}
    if cover is not None and cover not in replacements:
        raise ValueError("Invalid library cover choice")
    if not replacements:
        return patches
    raw = files[opf]
    parser = expat.ParserCreate("UTF-8", "}")
    ids = set()
    additions = []
    position = None
    namespace = ""

    def opening(name, attrs):
        if "id" in attrs:
            ids.add(attrs["id"])

    def closing(name):
        nonlocal position, namespace
        if name.rsplit("}", 1)[-1] == "manifest":
            if position is not None:
                raise ValueError("Ambiguous manifest")
            position = parser.CurrentByteIndex
            if "}" in name:
                if name != "http://www.idpf.org/2007/opf}manifest":
                    raise ValueError("Unsupported manifest namespace")
                namespace = ' xmlns="http://www.idpf.org/2007/opf"'

    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    parser.Parse(raw, True)
    if position is None or raw[position : position + 2] != b"</":
        raise ValueError("Missing manifest")
    names = {s.casefold() for s in files}
    for path, data in replacements.items():
        if not links.get(path):
            raise ValueError("Unsupported artwork reference")
        # A reimport can already carry a previous edition for another occurrence.
        stem = "said-" + hash_bytes(path.encode())[:24]
        for number in range(513):
            key = stem if not number else f"{stem}-{number}"
            filename = key + ".png"
            target = posixpath.join(posixpath.dirname(opf), filename)
            if key not in ids and target.casefold() not in names:
                break
        else:
            raise ValueError("No free image identifier")
        ids.add(key)
        names.add(target.casefold())
        files[target] = data
        prop = ""
        if path == cover:
            binding = cover_binding(raw, opf)
            if not binding or binding["path"] != path:
                raise ValueError("Ambiguous library cover")
            if binding["property"]:
                patches.setdefault(opf, []).append((*binding["property"], b""))
                prop = ' properties="cover-image"'
            if binding["meta"]:
                patches.setdefault(opf, []).append((*binding["meta"], key.encode()))
        additions.append(
            f'<item{namespace} id="{key}" href="{filename}" media-type="image/png"{prop}/>'
        )
        for chapter_path, (start, end) in links[path]:
            href = quote(
                posixpath.relpath(target, posixpath.dirname(chapter_path) or ".")
            )
            patches.setdefault(chapter_path, []).append(
                (start, end, href.encode("ascii"))
            )
    patches.setdefault(opf, []).append(
        (position, position + 1, ("".join(additions) + "<").encode())
    )
    return patches


def fits_ratio(size, packed):
    return size <= max(65536, 100 * packed)


def member_method(data):
    """Use stored bytes if normal raw DEFLATE would trip the reader's ratio limit."""
    size = len(data)
    if fits_ratio(size, 0):
        return zipfile.ZIP_DEFLATED
    stream = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
    packed = 0
    # Stop probing as soon as the compressed prefix alone is sufficient.
    for offset in range(0, size, 65536):
        packed += len(stream.compress(data[offset : offset + 65536]))
        if fits_ratio(size, packed):
            return zipfile.ZIP_DEFLATED
    return (
        zipfile.ZIP_DEFLATED
        if fits_ratio(size, packed + len(stream.flush()))
        else zipfile.ZIP_STORED
    )


def write(files, locations, edits, validate_xml, *, patches=None):
    if any(n.casefold() == "meta-inf/signatures.xml" for n in files):
        raise ValueError("Signed publication")
    patches = patches or {}
    for key, values in edits.items():
        path, runs = locations[key]
        if key.startswith("lang-"):
            # XHTML lang and xml:lang must change together for this element.
            values = values * len(runs)
        for (start, end, _, source, _, tag, cdata), text in zip(
            runs, values, strict=True
        ):
            if not text or source == text:
                continue
            data = text.replace("]]>", "]]]]><![CDATA[>") if cdata else escape(text)
            if key.startswith("lang-add-"):
                if not LANGUAGE.fullmatch(text):
                    raise ValueError("Invalid language tag")
                data = (
                    files[path][start:end].decode("utf-8")
                    + f' lang="{text}" xml:lang="{text}"'
                )
            if tag == "img-alt":
                data = escape(
                    text,
                    {
                        '"': "&quot;",
                        "'": "&apos;",
                        "\n": "&#10;",
                        "\r": "&#13;",
                        "\t": "&#9;",
                    },
                )
            patches.setdefault(path, []).append((start, end, data.encode("utf-8")))
    for path, changes in patches.items():
        original = files[path]
        result = bytearray()
        position = 0
        for start, end, replacement in sorted(changes):
            if not position <= start < end <= len(original):
                raise ValueError("Invalid EPUB text range")
            result.extend(original[position:start])
            result.extend(replacement)
            position = end
        result.extend(original[position:])
        files[path] = bytes(result)
        validate_xml(files[path])
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(
            "mimetype", files["mimetype"], compress_type=zipfile.ZIP_STORED
        )
        for path, raw in files.items():
            if path != "mimetype":
                archive.writestr(path, raw, compress_type=member_method(raw))
    return output.getvalue()
