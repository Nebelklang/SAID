"""Static reading copy. No book markup, links or stylesheet reaches the browser."""
from said._display_copy import messages as _said_display_copy

import posixpath
import re
from base64 import b64encode
from urllib.parse import unquote

from said import print_studio as studio
from said.epub_text import LANGUAGE, OMIT, SVG_NS, SVG_SKIP, svg_image_attribute

TAGS = {
    "article",
    "section",
    "aside",
    "header",
    "footer",
    "main",
    "div",
    "span",
    "p",
    "pre",
    "code",
    "blockquote",
    "figure",
    "figcaption",
    "em",
    "strong",
    "i",
    "b",
    "u",
    "s",
    "small",
    "sup",
    "sub",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "li",
    "dl",
    "dt",
    "dd",
    "ruby",
    "rb",
    "rt",
    "rp",
    "br",
    "wbr",
    "hr",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
}
PROPERTIES = {
    "color",
    "background-color",
    "font-weight",
    "font-style",
    "font-family",
    "font-size",
    "line-height",
    "text-align",
    "text-indent",
    "letter-spacing",
    "text-decoration",
    "writing-mode",
    "margin",
    "margin-left",
    "margin-right",
    "margin-top",
    "margin-bottom",
    "padding",
    "padding-left",
    "padding-right",
    "padding-top",
    "padding-bottom",
    "border-top",
    "border-left",
    "border-bottom",
    "border-right",
}


def local(path, ref):
    ref = unquote(ref)
    if not ref or ref.startswith("/") or any(ch in ref for ch in ":\\?#"):
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(path), ref))


def _styles(root, path, files, notes):
    try:
        import tinycss2 as css
    except ImportError:
        notes.add(
            _said_display_copy['epub_reader.message_1']
        )
        return lambda *_: {}

    def declarations(tokens):
        result = {}
        for d in css.parse_declaration_list(
            tokens, skip_whitespace=True, skip_comments=True
        ):
            if d.type != "declaration":
                continue
            name = d.lower_name
            if name == "background":
                name = "background-color"
            if name not in PROPERTIES or len(d.value) > 30:
                continue
            value = css.serialize(d.value).strip()
            if not re.fullmatch(r"[a-zA-Z0-9.,#% -]{1,90}", value):
                continue
            if name == "font-family":
                value = next(
                    (
                        v.strip()
                        for v in value.split(",")
                        if v.strip().lower()
                        in {"serif", "sans-serif", "monospace", "georgia", "arial"}
                    ),
                    "serif",
                )
            if not value.startswith("#") and any(
                float(n) > 1000 for n in re.findall(r"\d+(?:\.\d+)?", value)
            ):
                continue
            result[name] = value
        return result

    table = {}
    remaining = 131072
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "style":
            raw = (node.text or "").encode()
        elif (
            tag == "link"
            and "stylesheet" in node.get("rel", "").split()
            and "alternate" not in node.get("rel", "").split()
        ):
            raw = files.get(local(path, node.get("href", "")), b"")
        else:
            continue
        if not raw or len(raw) > remaining:
            notes.add(_said_display_copy['epub_reader.message_2'])
            continue
        remaining -= len(raw)
        try:
            rules = css.parse_stylesheet(
                raw.decode("utf-8-sig"), skip_whitespace=True, skip_comments=True
            )
            for rule in rules:
                if rule.type != "qualified-rule" or len(rule.prelude) > 64:
                    continue
                props = declarations(rule.content)
                for selector in css.serialize(rule.prelude).split(","):
                    key = selector.strip()
                    if (
                        len(table) < 1024
                        and re.fullmatch(r"(?:[a-z][a-z0-9]*)?(?:[.#][\w-]+)?", key)
                        and key
                    ):
                        table.setdefault(key, {}).update(props)
        except (UnicodeError, RecursionError, ValueError):
            notes.add(_said_display_copy['epub_reader.message_7'])

    def values(node, tag):
        result = dict(table.get(tag, {}))
        for name in node.get("class", "").split()[:16]:
            result.update(table.get("." + name, {}))
            result.update(table.get(tag + "." + name, {}))
        identifier = node.get("id", "")
        if identifier:
            result.update(table.get("#" + identifier, {}))
            result.update(table.get(tag + "#" + identifier, {}))
        style = node.get("style", "")
        if 0 < len(style) < 2048:
            try:
                result.update(declarations(style))
            except (RecursionError, ValueError):
                notes.add(_said_display_copy['epub_reader.message_12'])
        return result

    return values


def _frame(node):
    """Only numeric geometry for a static, local raster stack. Never send SVG markup."""
    if node.tag != "{" + SVG_NS + "svg" or not 1 <= len(node) <= 14:
        return None

    def number(value):
        if (
            not value
            or len(value) > 24
            or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value)
        ):
            raise ValueError
        v = float(value)
        if abs(v) > 100000:
            raise ValueError
        return v

    def rect(values):
        x, y, w, h = map(number, values)
        if min(w, h) < 1 or max(w, h) > 20000:
            raise ValueError
        return [x, y, w, h]

    def length(value, total):
        if value.endswith("%"):
            return str(total * number(value[:-1]) / 100)
        return value.removesuffix("px")

    def label(child):
        # Only single, directly positioned text runs. No book-provided font files.
        permitted = {
            "id",
            "x",
            "y",
            "fill",
            "font-weight",
            "font-family",
            "font-size",
            "text-anchor",
            "writing-mode",
            "lang",
            "{http://www.w3.org/XML/1998/namespace}lang",
        }
        if (
            len(child)
            or not set(child.attrib) <= permitted
            or not child.text
            or len(child.text) > 160
        ):
            raise ValueError
        text = re.sub(r"[ \t\r\n]+", " ", child.text).strip()
        size = number(child.get("font-size", "16").removesuffix("px"))
        anchor = child.get("text-anchor", "start")
        color = child.get("fill", "#000000")
        weight = child.get("font-weight", "normal")
        family = child.get("font-family", "serif")
        mode = child.get("writing-mode", "horizontal-tb")
        if (
            not text
            or not 1 <= size <= 256
            or anchor not in ("start", "middle", "end")
            or weight not in ("normal", "bold", "400", "700")
            or family not in ("serif", "sans-serif", "monospace")
            or mode not in ("horizontal-tb", "vertical-rl", "vertical-lr")
            or not re.fullmatch(
                r"#[a-fA-F0-9]{3}(?:[a-fA-F0-9]{3})?|black|white", color
            )
        ):
            raise ValueError
        return {
            "tag": "label",
            "text": text,
            "x": number(child.get("x", "0").removesuffix("px")),
            "y": number(child.get("y", "0").removesuffix("px")),
            "size": size,
            "color": color,
            "family": family,
            "weight": weight,
            "anchor": anchor,
            "vertical": mode != "horizontal-tb",
        }

    try:
        box = node.get("viewBox", "")
        if len(box) > 120:
            return None
        bounds = rect(re.split(r"[\s,]+", box.strip()))
        items = []
        for child in node:
            if child.tag in ("{" + SVG_NS + "title", "{" + SVG_NS + "desc"):
                continue
            if child.tag == "{" + SVG_NS + "text":
                if any(
                    k in node.attrib
                    for k in (
                        "fill",
                        "font-weight",
                        "font-family",
                        "font-size",
                        "text-anchor",
                        "writing-mode",
                        "direction",
                        "stroke",
                    )
                ):
                    return None
                items.append(label(child))
                continue
            if (
                child.tag != "{" + SVG_NS + "image"
                or len(child)
                or not svg_image_attribute(child.attrib, element=True)
                or child.get("preserveAspectRatio", "xMidYMid meet").strip()
                not in ("none", "xMidYMid", "xMidYMid meet")
            ):
                return None
            extent = rect(
                [
                    length(child.get(key, default), total)
                    for key, default, total in (
                        ("x", "0", bounds[2]),
                        ("y", "0", bounds[3]),
                        ("width", "", bounds[2]),
                        ("height", "", bounds[3]),
                    )
                ]
            )
            items.append(
                {
                    "box": extent,
                    "stretch": child.get("preserveAspectRatio", "").strip() == "none",
                }
            )
        if not items or any(
            key in child.attrib
            for child in [node, *node]
            for key in (
                "style",
                "transform",
                "clip-path",
                "mask",
                "filter",
                "display",
                "hidden",
                "opacity",
                "visibility",
                "class",
            )
        ):
            return None
        return {"bounds": bounds, "items": items}
    except ValueError:
        return None


def _label_lines(doc, path, root, original):
    """Match complete runs by chapter order, even when two labels read the same."""
    from said.epub_text import compose

    elements = [n for n in root.iter() if n.tag.rsplit("}", 1)[-1] == "text"]
    if not elements or any(len(n) or n.tag != "{" + SVG_NS + "text" for n in elements):
        return {}
    rows = sorted(
        (int(k), v["parts"])
        for k, v in doc["epub"].items()
        if v["path"] == path and any(p[3] == "text" for p in v["parts"])
    )
    if len(rows) != len(elements):
        return {}
    mapping = {}
    for node, (index, parts) in zip(elements, rows, strict=True):
        changes = [] if original else doc["edits"].get(str(index), [])
        if (
            len(parts) != 1
            or compose(parts, changes).strip() != (node.text or "").strip()
        ):
            return {}
        mapping[node] = index
    return mapping


def chapter_view(doc, fetch, *, original=False, position=None):
    """Use only the current chapter, anchored to the stored upload and revision."""
    current = doc["epub"].get(str(doc["cursor"]), {}).get("path")
    raw = fetch(0) if original else studio.export(doc, fetch)[1]
    if original:
        studio.check(studio.hash_bytes(raw) == doc["sha256"])
    files = studio.archive(raw)
    _, _, paths, _, _ = studio.epub_structure(files)
    if position is None:
        position = paths.index(current) if current in paths else 0
    studio.check(type(position) is int and 0 <= position < len(paths))
    path = paths[position]
    root = studio.xml(files[path])
    label_lines = _label_lines(doc, path, root, original)
    notes = set()
    images = {}
    used = {}
    pixels = 0
    size = 0
    nodes = 0
    style_budget = 2_000_000
    image_count = 0
    frame_budget = 8_000_000
    labels_left = 256
    safe_base = root.find(".//{*}base") is None and not any(
        "{http://www.w3.org/XML/1998/namespace}base" in e.attrib for e in root.iter()
    )
    styles = _styles(root, path, files if safe_base else {}, notes)

    def image(ref):
        nonlocal pixels, size, image_count
        image_count += 1
        if image_count > 12:
            return None
        name = local(path, ref) if safe_base else None
        if name in used:
            key, cost = used[name]
            if pixels + cost > 16_000_000:
                return None
            pixels += cost
            return key
        data = files.get(name, b"")
        if not data or len(images) >= 12:
            return None
        try:
            with studio.picture(data) as photo:
                if (
                    pixels + photo.width * photo.height > 16_000_000
                    or size + len(data) > 12 * studio.MIB
                ):
                    return None
                photo.load()
                key = str(len(images))
                images[key] = b64encode(data).decode("ascii")
                used[name] = (key, photo.width * photo.height)
                pixels += photo.width * photo.height
                size += len(data)
                return key
        except ImportError:
            notes.add(_said_display_copy['epub_reader.message_8'])
            return None
        except (OSError, ValueError):
            return None

    def language(node):
        xml_lang = node.get("{http://www.w3.org/XML/1998/namespace}lang")
        plain = node.get("lang")
        if (
            xml_lang is not None
            and plain is not None
            and xml_lang.lower() != plain.lower()
        ):
            notes.add(_said_display_copy['epub_reader.message_3'])
        value = xml_lang if xml_lang is not None else plain
        if value and (len(value) > 128 or not LANGUAGE.fullmatch(value)):
            notes.add(_said_display_copy['epub_reader.message_4'])
            return ""
        return value

    def visit(node, in_svg=False):
        nonlocal nodes, style_budget, frame_budget, labels_left
        nodes += 1
        studio.check(nodes <= 30000)
        tag = node.tag.rsplit("}", 1)[-1].lower()
        frame = None
        if tag == "svg":
            in_svg = True
            frame = _frame(node)
            if frame:
                w, h = frame["bounds"][2:]
                cost = min(1600, int(w) + 1) * min(1600, int(h) + 1)
                labels = sum(i.get("tag") == "label" for i in frame["items"])
                if cost > frame_budget or labels > labels_left:
                    frame = None
                else:
                    frame_budget -= cost
                    labels_left -= labels
            if frame is None:
                notes.add(
                    _said_display_copy['epub_reader.message_9']
                )
        if tag in (SVG_SKIP if in_svg else OMIT) or "hidden" in node.attrib:
            return None
        kind = (
            tag if tag in TAGS else "div" if tag in ("body", "svg", "text") else "span"
        )
        props = styles(node, tag) if style_budget > 0 else {}
        style_budget -= sum(len(k) + len(v) + 6 for k, v in props.items())
        if style_budget < 0:
            notes.add(_said_display_copy['epub_reader.message_5'])
        result = {"tag": kind, "style": props}
        if node in label_lines:
            result["line"] = label_lines[node]
        code = language(node)
        if code is not None:
            result["lang"] = code
        if node.get("dir") in ("ltr", "rtl", "auto"):
            result["dir"] = node.get("dir")
        vector_image = in_svg and node.tag == "{" + SVG_NS + "image"
        if tag == "img" or vector_image:
            attr = (
                svg_image_attribute(node.attrib, element=True)
                if vector_image
                else "src"
            )
            key = image(node.get(attr, "")) if attr else None
            if key is None:
                notes.add(_said_display_copy['epub_reader.message_10'])
            return {
                **result,
                "tag": "image",
                "key": key,
                "alt": node.get("aria-label" if vector_image else "alt", "")[:500],
            }
        if frame:
            result["tag"] = "frame"
            result["bounds"] = frame["bounds"]
            children = [
                visit(child, True)
                for child in node
                if child.tag in ("{" + SVG_NS + "image", "{" + SVG_NS + "text")
            ]
            if any(
                not child or (child["tag"] == "image" and child.get("key") is None)
                for child in children
            ):
                result["tag"] = "div"
                result["children"] = [c for c in children if c]
                notes.add(_said_display_copy['epub_reader.message_11'])
                return result
            for child, geometry in zip(children, frame["items"], strict=True):
                if geometry.get("tag") == "label":
                    notes.add(_said_display_copy['epub_reader.message_13'])
                    if geometry["vertical"]:
                        notes.add("Vertikale Zeichen stehen einzeln aufrecht.")
                child.update(geometry)
            result["children"] = children
            notes.add(
                _said_display_copy['epub_reader.message_6']
            )
            return result
        if tag == "a":
            result["link"] = True
        children = []
        if node.text:
            children.append(node.text)
        for child in node:
            item = visit(child, in_svg)
            if item:
                children.append(item)
            if child.tail:
                children.append(child.tail)
        result["children"] = children
        return result

    body = root.find(".//{*}body")
    if body is None:
        studio.check(root.tag.rsplit("}", 1)[-1] == "svg")
        body = root
    tree = visit(body)
    if tree and body is not root:
        if "lang" not in tree:
            tree["lang"] = language(root) or ""
        if "dir" not in tree and root.get("dir") in ("ltr", "rtl", "auto"):
            tree["dir"] = root.get("dir")
    return {
        "path": path,
        "tree": tree,
        "images": images,
        "notes": sorted(notes),
        "position": position,
        "cursor": doc["cursor"],
        "count": len(paths),
        "active": path == current,
    }
