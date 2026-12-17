"""Offline page and book editing. No model, source path or archive extraction."""
from said._display_copy import messages as _said_display_copy

import io
import json
import posixpath
import re
import stat
import zipfile
from pathlib import PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from said import epub_text
from said.game import print_fonts
from said.core.provenance import hash_bytes

MIB = 1024**2
MAX_INPUT = 32 * MIB
MAX_PAGES = 120
MAX_PAGE_PIXELS = 80_000_000
MAX_REGIONS = 600
IMAGES = (".jpg", ".jpeg", ".png")
FONTS = {
    "comic": "comic.ttf",
    "comic-bold": "comicbd.ttf",
    "comic-italic": "comici.ttf",
    "shout": "impact.ttf",
    "hand": "segoeprb.ttf",
    "serif": "timesbd.ttf",
    "book": "georgiab.ttf",
    "narrow": "ARIALN.TTF",
    "sans": "arial.ttf",
    "bold": "arialbd.ttf",
    "italic": "ariali.ttf",
    "japanese": "msgothic.ttc",
    "korean": "malgun.ttf",
    "chinese": "msjh.ttc",
}
DIRECTIONS = ("ltr", "rtl", "vertical")


def check(valid, message=_said_display_copy['print_studio.message_1']):
    if not valid:
        raise ValueError(message)


def safe(name):
    check(
        name
        and len(name) <= 240
        and "\\" not in name
        and ":" not in name
        and all(p not in ("", ".", "..") for p in name.split("/"))
        and all(ord(c) >= 32 for c in name),
        "Unsicherer Archivpfad",
    )
    return name


def archive(raw):
    # Bound central directory allocation before ZipFile builds its index.
    check(raw.startswith(b"PK\x03\x04") and raw.count(b"PK\x01\x02") <= 512)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        items = z.infolist()
        check(0 < len(items) <= 512 and sum(i.file_size for i in items) <= 32 * MIB)
        files = {}
        seen = set()
        for i in items:
            key = safe(i.filename.removesuffix("/"))
            mode = stat.S_IFMT(i.external_attr >> 16)
            check(
                i.orig_filename == i.filename
                and key.casefold() not in seen
                and not i.flag_bits & 1
                and mode in (0, stat.S_IFREG, stat.S_IFDIR)
                and i.compress_type in (0, 8)
                and i.file_size <= 12 * MIB
                and epub_text.fits_ratio(i.file_size, i.compress_size),
                _said_display_copy['print_studio.message_19'],
            )
            seen.add(key.casefold())
            if not i.is_dir():
                with z.open(i) as stream:
                    data = stream.read(i.file_size + 1)
                    check(len(data) == i.file_size)
                    files[key] = data
        return files


class BookMarkupError(epub_text.EditorError):
    """Fixed messages safe to display in the local editor."""


class _BookTree(ET.TreeBuilder):
    depth = 0
    count = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        if self.depth > 64 or self.count > 30000:
            raise BookMarkupError(
                _said_display_copy['print_studio.message_20'], "The EPUB exceeds 30,000 XML elements or 64 nesting levels."
            )
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def xml(data):
    if len(data) > MIB:
        raise BookMarkupError(_said_display_copy['print_studio.message_7'], "An XML file in this EPUB exceeds 1 MiB.")
    s = data.decode("utf-8-sig")
    if (
        "\0" in s
        or "<!ENTITY" in s.upper()
        or "<!DOCTYPE" in s.upper().replace("<!DOCTYPE HTML>", "")
    ):
        raise BookMarkupError(_said_display_copy['print_studio.message_8'], "Use a UTF-8 EPUB without a DTD.")
    return ET.fromstring(s, parser=ET.XMLParser(target=_BookTree()))


def epub_structure(files, *, legacy=False):
    check(
        files.get("mimetype") == b"application/epub+zip"
        and "meta-inf/encryption.xml" not in {k.casefold() for k in files},
        _said_display_copy['print_studio.message_2'],
    )
    container = xml(files["META-INF/container.xml"])
    opf = safe(container.find(".//{*}rootfile").attrib["full-path"])
    package = xml(files[opf])
    manifest = {}
    artwork = {}
    references = {"metadata": [opf], "nav": [], "ncx": [], "graphic": []}
    for item in package.findall("./{*}manifest/{*}item"):
        media = item.get("media-type")
        if media not in (
            "application/xhtml+xml",
            "application/x-dtbncx+xml",
            "image/svg+xml",
            "image/png",
            "image/jpeg",
        ):
            continue
        if media.startswith("image/") and (legacy or ":" in item.attrib["href"]):
            continue
        key = item.attrib["id"]
        check(key not in manifest)
        href = unquote(item.attrib["href"].split("#")[0])
        check(not href.startswith("/") and ":" not in href and "\\" not in href)
        path = safe(posixpath.normpath(posixpath.join(posixpath.dirname(opf), href)))
        if media == "image/jpeg":
            if path in files and files[path].startswith(b"\xff\xd8"):
                artwork[path] = hash_bytes(files[path])
            continue
        if media == "image/png":
            if path in files and files[path].startswith(b"\x89PNG\r\n\x1a\n"):
                artwork[path] = hash_bytes(files[path])
            continue
        if media == "application/x-dtbncx+xml":
            references["ncx"].append(path)
        else:
            manifest[key] = path
            if media == "image/svg+xml":
                references["graphic"].append(path)
            if "nav" in item.get("properties", "").split():
                references["nav"].append(path)
    spine = package.find("./{*}spine")
    seen = set()
    paths = []
    for ref in spine.findall("./{*}itemref"):
        path = manifest[ref.attrib["idref"]]
        check(path not in seen)
        seen.add(path)
        paths.append(path)
    return opf, package, paths, artwork, references


def _epub_index(
    files,
    *,
    split_pre=True,
    legacy=False,
    annotated=True,
    headings=None,
    image_label=None,
    svg_images=True,
):
    opf, package, paths, artwork, references = epub_structure(files, legacy=legacy)
    spine = package.find("./{*}spine")
    seen = set(paths)
    for path in paths:
        xml(files[path])
    extras = {}
    languages = {} if annotated else None
    document_titles = {} if annotated else None
    missing_languages = (
        {} if annotated and package.get("version", "").startswith("3.") else None
    )
    text, layout, locations = epub_text.index(
        files,
        paths,
        split_pre=split_pre, kind="body" if legacy else "reading",
        extras=extras if annotated else None,
        languages=languages,
        missing_languages=missing_languages,
        headings=headings,
        document_titles=document_titles,
    )
    direction = "rtl" if spine.get("page-progression-direction") == "rtl" else "ltr"
    for role, links in references.items():
        resources = []
        for path in links:
            if path in seen or path not in files:
                continue
            seen.add(path)
            try:
                xml(files[path])
            except (ValueError, ET.ParseError):
                # Preserve unsupported auxiliary documents as opaque resources.
                continue
            resources.append(path)
        _, fields, bindings = epub_text.index(
            files,
            resources,
            kind=role,
            prefix=role + "-",
            extras=extras if role == "nav" and annotated else None,
            languages=languages if role == "nav" else None,
            document_titles=document_titles if role == "nav" else None,
            missing_languages=missing_languages if role == "nav" else None,
        )
        extras.update(fields)
        locations.update(bindings)
    if languages:
        extras.update(languages)
    if missing_languages:
        extras.update(missing_languages)
    if document_titles:
        extras.update(document_titles)
    links = {}
    jpeg = {path for path in artwork if files[path].startswith(b"\xff\xd8")}
    if artwork:
        links = epub_text.image_links(
            files, paths, image_label=image_label, svg_images=svg_images
        )
        for path in jpeg - links.keys():
            artwork.pop(path)
    return text, direction, layout, locations, extras, artwork, opf, links


def epub(files):
    return _epub_index(files)[:2]


def picture(data):
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(data), formats=["PNG", "JPEG"])
    except Image.DecompressionBombError as exc:
        raise ValueError(_said_display_copy['print_studio.message_21']) from exc
    check(
        image.width * image.height <= 10000000
        and max(image.size) <= 8192
        and not getattr(image, "is_animated", False)
        and getattr(image, "n_frames", 1) == 1,
        _said_display_copy['print_studio.message_3'],
    )
    if image.getexif().get(274, 1) in range(2, 9):
        from PIL import ImageOps

        with image:
            return ImageOps.exif_transpose(image)
    return image


def read_document(name, raw, *, svg_images=True):
    check(
        type(name) is str
        and 0 < len(name) <= 180
        and "/" not in name
        and "\\" not in name
        and 0 < len(raw) <= MAX_INPUT
    )
    ext = PurePosixPath(name).suffix.lower()
    direction = "ltr"
    pages = []
    lines = []
    layout = None
    if ext in (".txt", ".epub"):
        if ext == ".epub":
            headings = {}
            content, direction, layout, _, extras, artwork, _, links = _epub_index(
                archive(raw), headings=headings, svg_images=svg_images
            )
        else:
            content = raw.decode("utf-8-sig")
        check(
            (content.strip() or layout == {} and any(p in artwork for p in links))
            and "\0" not in content
            and len(content) <= 500000,
            _said_display_copy['print_studio.message_9'],
        )
        if layout:
            # Keep editable positions aligned with the XML parser's run boundaries.
            lines = ["", "\n"] * max(map(int, layout)) + [""]
            for key, entry in layout.items():
                lines[2 * int(key)] = epub_text.compose(entry["parts"], [])
            check("".join(lines) == content)
        else:
            lines = re.split(r"(\r\n|\r|\n)", content)
        check(len(lines) <= 40001)
    else:
        check(ext in (*IMAGES, ".cbz"), _said_display_copy['print_studio.message_10'])
        files = archive(raw) if ext == ".cbz" else {name: raw}

        def natural(key):
            return [
                part.zfill(240) if part.isdigit() else part.casefold()
                for part in re.split(r"(\d+)", key)
            ]

        pixels = 0
        for key in sorted(files, key=natural):
            if key.lower().endswith(IMAGES):
                with picture(files[key]) as im:
                    pixels += im.width * im.height
                    check(
                        pixels <= MAX_PAGE_PIXELS and len(pages) < MAX_PAGES,
                        _said_display_copy['print_studio.message_24'],
                    )
                    im.load()
                    pages.append((key, files[key]))
        check(pages, _said_display_copy['print_studio.message_11'])
    return {
        **(
            {
                "epub": layout,
                "headings": headings,
                "title_fields": True,
                "supplement": extras,
                "svg_text": True,
                "svg_images": svg_images,
                "annotated": True,
                "artwork": artwork,
                "art_order": list(
                    dict.fromkeys([p for p in links if p in artwork] + list(artwork))
                ),
            }
            if layout is not None
            else {}
        ),
        "name": name,
        "sha256": hash_bytes(raw),
        "direction": direction,
        "lines": lines,
        "pages": [k for k, _ in pages],
        **({"page_sha256": [hash_bytes(data) for _, data in pages]} if pages else {}),
        "cursor": 0,
        "edits": {},
    }, ([(name, raw)] if layout is not None else pages)


def validate(doc):
    from said.game.print_lettering import STYLE
    from said.game.texture_layout import _text

    check(
        doc["direction"] in DIRECTIONS
        and type(doc["cursor"]) is int
        and 0 <= doc["cursor"] < max(len(doc["pages"]), (len(doc["lines"]) + 1) // 2)
    )
    changes = doc["edits"]
    check(isinstance(changes, dict) and len(changes) <= 20000)
    count = 0
    for key, rows in changes.items():
        if "epub" in doc and key in doc.get("supplement", {}):
            values = epub_text.targets(doc["supplement"], key, rows)
            count += sum(map(len, values))
            check(count <= 1000000)
            continue
        check(
            key.isascii() and key.isdecimal() and len(key) <= 5 and str(int(key)) == key
        )
        if "epub" in doc:
            check(key in doc["epub"])
            values = epub_text.targets(doc["epub"], key, rows)
            count += sum(map(len, values))
            check(count <= 1000000)
            continue
        if doc["lines"]:
            check(
                2 * int(key) < len(doc["lines"])
                and isinstance(rows, str)
                and len(rows) <= 500000
                and "\0" not in rows
            )
            continue
        check(
            int(key) < len(doc["pages"]) and isinstance(rows, list) and len(rows) <= 80
        )
        count += len(rows)
        check(count <= MAX_REGIONS)
        for row in rows:
            check(isinstance(row, dict) and row["flow"] in DIRECTIONS)
            check(
                set(row)
                <= set(STYLE)
                | {
                    "x",
                    "y",
                    "w",
                    "h",
                    "ink",
                    "paper",
                    "outline",
                    "edge",
                    "sample",
                    "background",
                    "strokes",
                    "overprint",
                    "cover_ink",
                    "repair_lines",
                    "turns",
                    "ink_end",
                    "ink_split",
                    "inset",
                    "trace",
                    "lighting",
                    "hollow",
                    "shape",
                    "polygon",
                    "flow",
                    "source",
                    "target",
                    "font",
                    "speaker",
                    "recognizer",
                    "confidence",
                }
            )
            if "speaker" in row:
                check(isinstance(row["speaker"], str) and len(row["speaker"]) <= 64
                      and all(c.isprintable() for c in row["speaker"]))
            if "recognizer" in row:
                check(row["recognizer"] in ("pp-ocrv6", "pp-ocrv6-vertical"))
            if "confidence" in row:
                check(
                    type(row["confidence"]) in (int, float)
                    and 0 <= row["confidence"] <= 1
                )
            check(
                row.get("font", "auto") in ("auto", "source", *FONTS, *print_fonts.CATALOG)
                and row.get("shape", "rect") in ("rect", "ellipse", "polygon")
            )
            for field in ("source", "target"):
                if row[field] != "":
                    check(isinstance(row[field], str) and len(row[field]) <= 256)
                    lines = row[field].split("\n")
                    check(
                        len(lines) <= 8
                        and (
                            row["flow"] != "vertical"
                            or field == "source"
                            or len(row[field]) <= 64
                        )
                    )
                    for line in lines:
                        _text(line)
            for k, (lo, hi, default) in STYLE.items():
                value = row.get(k, default)
                check(type(value) is int and lo <= value <= hi)
            check(
                row.get("background", "solid")
                in (
                    "solid",
                    "plate",
                    "overlay",
                    "marks",
                    "strokes",
                    "restore",
                    "color_marks",
                    "pattern",
                )
            )
            check(row.get("sample", "bottom") in ("top", "bottom", "left", "right"))
            if "trace" in row:
                from said.game.print_trace import eligible

                check(row["trace"] in ("contour-1", "contour-2") and eligible(row))
            if "inset" in row:
                check(
                    (
                        (row["inset"] is True and row.get("background") == "plate")
                        or (
                            row["inset"] == "outline-2"
                            and row.get("background") in ("plate", "restore")
                        )
                    )
                    and row.get("shape", "rect") == "rect"
                    and row["flow"] == "ltr"
                    and set(row)
                    <= {
                        "x",
                        "y",
                        "w",
                        "h",
                        "source",
                        "target",
                        "font",
                        "flow",
                        "ink",
                        "paper",
                        "background",
                        "inset",
                        "speaker",
                        "recognizer",
                        "confidence",
                    }
                )
            if "ink_split" in row:
                check(
                    "ink_end" in row
                    and type(row["ink_split"]) is int
                    and 10 <= row["ink_split"] <= 990
                    and 0 < round(row["h"] * row["ink_split"] / 1000) < row["h"]
                )
            if "ink_end" in row:
                check(isinstance(row["ink_end"], str) and not row.get("hollow"))
            for k in ("outline", "edge", "ink_end"):
                check(re.fullmatch("#[0-9a-fA-F]{6}", row.get(k, "#000000")))
            check(
                all(
                    type(row[k]) is int and 0 <= row[k] <= 8192
                    for k in ("x", "y", "w", "h")
                )
                and min(row["w"], row["h"]) >= 4
            )
            if row.get("tracking"):
                from said.game.print_lettering import turn_word

                check(row["flow"] == "ltr")
                turn_word(row["target"])
            if "turns" in row:
                from said.game.print_lettering import validate_turns

                check(row["flow"] == "ltr")
                validate_turns(row["target"], row["turns"])
            if "repair_lines" in row:
                from said.game.print_lettering import validate_repair_lines

                validate_repair_lines(row)
            check(type(row.get("overprint", False)) is bool)
            check(type(row.get("cover_ink", False)) is bool)
            check(type(row.get("lighting", False)) is bool)
            check(type(row.get("hollow", False)) is bool)
            if "strokes" in row or row.get("background") == "strokes":
                pts = row.get("strokes")
                check(
                    isinstance(pts, list)
                    and 1 <= len(pts) <= 96
                    and all(
                        isinstance(point, list)
                        and len(point) == 2
                        and all(
                            type(v) is int and 0 <= v < limit
                            for v, limit in zip(
                                point, (row["w"], row["h"]), strict=True
                            )
                        )
                        for point in pts
                    )
                )
            if row.get("shape") == "polygon":
                from said.game.texture_layout import _polygon

                _polygon(row["polygon"], row["w"], row["h"])
            for k in ("ink", "paper"):
                check(re.fullmatch("#[0-9a-fA-F]{6}", row[k]))


def set_resume(doc, resume):
    line = doc["epub"][str(doc["cursor"])]
    check(
        isinstance(resume, list)
        and len(resume) == 2
        and all(
            type(n) is int and 0 <= n < max(1, size)
            for n, size in zip(
                resume,
                (len(line["parts"]), len(line.get("readings", []))),
                strict=True,
            )
        )
    )
    doc["resume"] = resume


def book(doc):
    lines = doc["lines"].copy()
    for key, text in doc.get("pending", {}).items():
        lines[2 * int(key)] = text
    for key, value in doc["edits"].items():
        if key in doc.get("supplement", {}):
            continue
        if doc.get("epub"):
            value = epub_text.compose(
                doc["epub"][key]["parts"], epub_text.targets(doc["epub"], key, value)
            )
        lines[int(key) * 2] = value
    return "".join(lines)


class MissingGlyph(ValueError):
    """An explicitly selected face cannot display the target."""


def _face(row):
    from PIL import ImageFont

    font = row.get("font", "auto")
    text = row["target"]
    if font in ("auto", "source"):
        font = "sans"
        if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text):
            font = "japanese"
        if re.search(r"[\uac00-\ud7af]", text):
            font = "korean"
    path = print_fonts.resolve(font) if font in print_fonts.CATALOG else FONTS[font]
    face = ImageFont.truetype(path, 96)
    # Reject missing glyphs instead of publishing replacement boxes.
    missing = bytes(face.getmask(chr(0x10FFFF)))
    if any(bytes(face.getmask(c)) == missing for c in set(text) if not c.isspace()):
        raise MissingGlyph(_said_display_copy['print_studio.message_12'])
    return path


def _pixel_check(original, result, occupied):
    """Compare native RGBA strips, including RGB under transparent pixels."""
    import numpy as np

    check(original.size == result.size)
    changed = outside = 0
    for top in range(0, original.height, 256):
        bottom = min(top + 256, original.height)
        crop = (0, top, original.width, bottom)
        a = np.asarray(original.crop(crop).convert("RGBA"))
        b = np.asarray(result.crop(crop).convert("RGBA"))
        diff = np.any(a != b, axis=2)
        changed += int(diff.sum())
        outside += int(np.count_nonzero(diff & ~occupied[top:bottom]))
    check(outside == 0, _said_display_copy['print_studio.message_4'])
    return {"changed": changed, "outside": outside, "selected": int(occupied.sum())}


class RegionOverlap(ValueError):
    pass


def _claim(occupied, row, *, reserve=True):
    """Use exactly the same rasterized mask for placement checks and export."""
    import numpy as np

    x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
    check(
        all(type(n) is int for n in (x, y, w, h))
        and min(x, y) >= 0
        and min(w, h) >= 4
        and x + w <= occupied.shape[1]
        and y + h <= occupied.shape[0],
        _said_display_copy['print_studio.message_5'],
    )
    mask = _stencil(row)
    area = occupied[y : y + h, x : x + w]
    selection = np.asarray(mask) > 0 if mask is not None else True
    if np.any(area & selection):
        raise RegionOverlap(_said_display_copy['print_studio.message_13'])
    if reserve:
        area |= selection
    return mask


def overlap_index(size, rows, index, box):
    import numpy as np

    w, h = size
    check(
        0 < w * h <= 10000000
        and type(index) is int
        and 0 <= index < len(rows)
        and isinstance(box, dict)
        and set(box) == {"x", "y", "w", "h"}
    )
    occupied = np.zeros((h, w), bool)
    _claim(occupied, {**rows[index], **box})
    if rows[index]["target"]:
        for i, row in enumerate(rows):
            if i == index or not row["target"]:
                continue
            try:
                _claim(occupied, row, reserve=False)
            except RegionOverlap:
                return i
    return None


def reanchor_strokes(page, row, box):
    """Reuse selected marks only when their original absolute coverage is unchanged."""
    from said.game.print_lettering import stroke_mask

    if not row.get("strokes"):
        return None
    moved = {**row, **box}
    points = [
        [u + row["x"] - moved["x"], v + row["y"] - moved["y"]]
        for u, v in row["strokes"]
    ]
    if any(not (0 <= u < moved["w"] and 0 <= v < moved["h"]) for u, v in points):
        return None

    def coverage(region, anchors):
        x, y, w, h = (region[k] for k in ("x", "y", "w", "h"))
        if w * h > 1_000_000 or x + w > page.width or y + h > page.height:
            return None
        patch = page.crop((x, y, x + w, y + h)).convert("RGBA")
        marks, _ = stroke_mask(
            patch, region["paper"], anchors, stencil=_stencil(region)
        )
        bounds = marks.getbbox()
        if not bounds:
            return None
        # The repair mask includes the one-pixel fringe and explicitly
        # excludes every unselected ink pixel. For this same source and paper,
        # exact equality also guarantees the dark/light core is unchanged.
        return (
            x + bounds[0],
            y + bounds[1],
            x + bounds[2],
            y + bounds[3],
            marks.crop(bounds).tobytes(),
        )

    try:
        before = coverage(row, row["strokes"])
        if before is not None and before == coverage(moved, points):
            return points
    except ValueError:
        # A clipped anchor or a newly transparent crop requires a new selection.
        pass
    return None


def _stencil(row):
    from PIL import Image

    w, h = row["w"], row["h"]
    mask_area = None
    if row.get("shape") == "ellipse":
        from PIL import ImageDraw

        mask_area = Image.new("L", (w, h))
        ImageDraw.Draw(mask_area).ellipse((0, 0, w - 1, h - 1), fill=255)
    elif row.get("shape") == "polygon":
        from PIL import ImageDraw

        from said.game.texture_layout import _polygon

        polygon = _polygon(row["polygon"], w, h)
        mask_area = Image.new("L", (w, h))
        ImageDraw.Draw(mask_area).polygon([tuple(pt) for pt in polygon], fill=255)
    return mask_area


def render(
    data, rows, *, svg=False, psd=False, plate=None, report=None, layer="composite"
):
    import numpy as np
    from PIL import Image, ImageColor

    from said.game.print_lettering import inks, lines_mask
    from said.game.print_lettering import psd as save_psd
    from said.game.texture_svg import Lettering

    check(
        layer in ("composite", "repair", "lettering")
        and (layer == "composite" or not (svg or psd))
    )

    with picture(data) as original:
        image = original.convert("RGBA")
    base = (
        image.copy()
        if svg
        or psd
        or any(r.get("background") == "pattern" or r.get("repair_lines") for r in rows)
        else None
    )
    layers = []
    clean = None
    if plate is not None:
        with picture(plate) as reference:
            check(reference.size == image.size)
            clean = reference.convert("RGBA")
    repair = Image.new("RGBA", image.size) if svg else None
    lettering = Lettering() if svg else None
    ink_only = Image.new("RGBA", image.size) if layer == "lettering" else None
    occupied = np.zeros((image.height, image.width), bool)
    permitted = np.zeros_like(occupied)
    number = 0
    if report is not None:
        report["ink_coverage"] = 0
    for row in rows:
        x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
        check(
            x + w <= image.width and y + h <= image.height,
            _said_display_copy['print_studio.message_14'],
        )
        target = row["target"]
        if not target:
            continue
        box = (x, y, x + w, y + h)
        number += 1
        mask_area = _claim(occupied, row)
        allowed = permitted[y : y + h, x : x + w]
        method = row.get("background", "solid")
        sample = image.crop(box) if row.get("font") == "source" and w*h <= 1_000_000 else None
        inset = inset_repair = None
        if row.get("inset"):
            from said.game.print_changes import outlined_layers

            mask_area, inset, inset_repair = outlined_layers(image.crop(box), row)
        elif row.get("trace") and layer != "repair":
            from said.game.print_trace import derive

            _, _, inset = derive(image.crop(box), row)
            check(inset is not None)
        lighting = None
        if layer != "repair" and row.get("lighting"):
            from said.game.print_lettering import ink_lighting

            lighting = ink_lighting(image.crop(box), row, mask_area)
        aim = (row.get("cover_ink") and method in ("marks","strokes","restore","color_marks","plate")
               and layer!="repair" and not row.get("lighting") and not row.get("ink_end") and inset is None and w*h<=1_000_000)
        before = np.asarray(image.crop(box).convert("RGB")) if aim else None
        if method != "overlay":
            if inset_repair is not None:
                patch = inset_repair
            elif method == "pattern":
                from said.game.print_lettering import pattern_fill

                patch = pattern_fill(base, row)
            elif method == "color_marks":
                from said.game.print_lettering import restore_colored_marks

                patch = restore_colored_marks(image.crop(box), mask_area, row["ink"])
            elif method == "restore":
                from said.game.print_lettering import restore_paper

                patch = restore_paper(image.crop(box), mask_area)
            elif method == "plate":
                check(clean is not None, _said_display_copy['print_studio.message_25'])
                patch = clean.crop(box)
                check(patch.getextrema()[3] == (255, 255))
            else:
                patch = Image.new("RGBA", (w, h), row["paper"])
            if method == "strokes":
                from said.game.print_lettering import stroke_mask

                marks, _ = stroke_mask(
                    image.crop(box), row["paper"], row["strokes"], stencil=mask_area
                )
                patch.putalpha(marks)
            elif method == "marks":
                from PIL import ImageChops

                from said.game.print_lettering import isolated_marks

                marks = isolated_marks(image.crop(box), row["paper"])
                patch.putalpha(
                    ImageChops.multiply(marks, mask_area) if mask_area else marks
                )
            elif mask_area is not None and method not in ("restore","color_marks"):
                patch.putalpha(mask_area)
            if row.get("repair_lines") and method in (
                "solid",
                "marks",
                "strokes",
                "restore",
            ):
                from said.game.print_lettering import reconnect_lines

                patch = reconnect_lines(base.crop(box), patch, row)
            if ink_only is None:
                allowed |= np.asarray(patch.getchannel("A")) > 0
            image.alpha_composite(patch, (x, y))
            if psd:
                layers.append((f"{number:02} Repair", patch, x, y))
            if svg:
                repair.alpha_composite(patch, (x, y))
        if layer == "repair":
            continue
        if inset is not None:
            painted = inset
        else:
            face_row = row
            if sample is not None and all(
                ord(c) < 0x250 or not c.isalpha() for c in target
            ):
                from said.game.print_lettering import source_style
                family = source_style(sample, row["paper"], row.get("source",""), mask_area)
                face_row = {**row, "font": family}
            try:
                path = _face(face_row)
            except (OSError, MissingGlyph):
                if face_row is row:
                    raise
                path = _face(row)
            alpha = lines_mask(
                target,
                path,
                vertical=row["flow"] == "vertical",
                turns=row.get("turns"),
                tracking=row.get("tracking", 0),
            )
            painted = list(
                inks(alpha, row, 0.68 if row.get("shape") == "ellipse" else 1)
            )
        dx = dy = 0
        protect = method == "marks" or (
            method == "strokes" and not row.get("overprint")
        )
        if inset is None and (protect or mask_area is not None or aim):
            from said.game.print_lettering import fit_marks

            repaired = image.crop(box)
            removed = None
            if aim:
                delta = np.abs(before.astype(np.int16)-np.asarray(repaired.convert("RGB")))
                removed = delta.max(axis=2)>32
            painted, dx, dy = fit_marks(
                repaired, row["paper"] if protect else None, painted, mask_area, removed,
            )
        for kind, color, coverage in painted:
            left = x + (w - coverage.width) // 2 + dx
            top = y + (h - coverage.height) // 2 + dy
            if lighting is not None and kind == "Ink":
                from PIL import ImageChops

                sx, sy = left - x, top - y
                coverage = ImageChops.multiply(
                    coverage,
                    lighting.crop((sx, sy, sx + coverage.width, sy + coverage.height)),
                )
            if report is not None and kind == "Ink":
                report["ink_coverage"] += int(np.asarray(coverage).sum())
            ink = ImageColor.getrgb(color)
            if kind == "Ink" and "ink_end" in row:
                from said.game.print_lettering import color_ramp

                ramp = color_ramp(
                    ink, ImageColor.getrgb(row["ink_end"]), h, row.get("ink_split")
                )
                patch = (
                    Image.fromarray(ramp[top - y : top - y + coverage.height, None, :])
                    .resize(coverage.size, Image.Resampling.NEAREST)
                    .convert("RGBA")
                )
            else:
                patch = Image.new("RGBA", coverage.size, ink)
            patch.putalpha(coverage)
            permitted[top : top + coverage.height, left : left + coverage.width] |= (
                np.asarray(coverage) > 0
            )
            (ink_only if ink_only is not None else image).alpha_composite(
                patch, (left, top)
            )
            if psd:
                layers.append((f"{number:02} {kind}", patch, left, top))
            if svg:
                lettering.add(
                    target,
                    (
                        slice(top, top + coverage.height),
                        slice(left, left + coverage.width),
                    ),
                    np.asarray(coverage),
                    np.asarray(patch)[:, :, :3],
                )
    if psd or svg:
        # Validate the composite used to construct the layers, not a third-party reader.
        stats = _pixel_check(base, image, permitted & occupied)
        if report is not None:
            report.update(stats, stage="composite")
    if psd:
        return save_psd(base, layers, image)
    out = io.BytesIO()
    output = repair if svg else ink_only if ink_only is not None else image
    output.save(out, "PNG")
    encoded = out.getvalue()
    if svg:
        document = lettering.document(base, encoded)
        count = lettering.verify(document, image)
        if report is not None:
            report.update(
                stage="decoded-svg", lettering_layers=count, sha256=hash_bytes(document)
            )
        return document
    with picture(encoded) as result:
        if ink_only is not None:
            stats = _pixel_check(
                Image.new("RGBA", image.size), result, permitted & occupied
            )
        else:
            with picture(data) as original:
                stats = _pixel_check(original, result, permitted & occupied)
    if report is not None:
        report.update(
            stats, stage="decoded-png", layer=layer, sha256=hash_bytes(encoded)
        )
    return encoded


def recover_text(doc, old):
    """Migrate text-only drafts only when source identity and reading order agree."""
    check(
        doc.get("epub")
        and not doc["edits"]
        and not old.get("epub")
        and old["name"].lower().endswith(".epub")
        and old["sha256"] == doc["sha256"]
    )
    source = [(i, s) for i, s in enumerate(old["lines"][::2]) if s.strip()]
    current = [(int(k), doc["lines"][int(k) * 2]) for k in doc["epub"]]
    check([s for i, s in source] == [s for i, s in current])
    mapping = {i: j for (i, _), (j, _) in zip(source, current, strict=True)}
    pending = {}
    for key, text in old["edits"].items():
        check(int(key) in mapping)
        slot = str(mapping[int(key)])
        if len(doc["epub"][slot]["parts"]) == 1:
            doc["edits"][slot] = [text]
        else:
            pending[slot] = text
    doc.update(
        pending=pending,
        bible=old["bible"],
        direction=old["direction"],
        cursor=int(next(iter(pending), mapping.get(old["cursor"], 0))),
    )
    validate(doc)


def check_plate(source, reference):
    check(len(reference) <= 12 * MIB)
    with picture(reference) as clean, picture(source) as original:
        check(
            clean.size == original.size, _said_display_copy['print_studio.message_15']
        )
        clean.load()


def original_page(doc, fetch, index):
    source = fetch(index)
    if "page_sha256" in doc:
        pins = doc["page_sha256"]
        check(isinstance(pins, list) and len(pins) == len(doc["pages"]))
        expected = pins[index]
    elif doc["name"].lower().endswith(".cbz"):
        # Older archives kept only a digest of the complete container.
        with picture(source) as image:
            image.load()
        return source
    else:
        expected = doc["sha256"]
    check(hash_bytes(source) == expected, _said_display_copy['print_studio.message_6'])
    return source


def page_assets(doc, fetch, index):
    source = original_page(doc, fetch, index)
    plate = fetch(-1 - index) if str(index) in doc.get("plates", {}) else None
    if plate is not None:
        check(hash_bytes(plate) == doc["plates"][str(index)])
    return source, plate


def page_parts(doc, fetch):
    validate(doc)
    check(doc["pages"])
    return _page_parts(doc, fetch, doc["cursor"])


def _page_parts(doc, fetch, index):
    original, plate = page_assets(doc, fetch, index)
    check(len(original) <= 12 * MIB)
    if plate is not None:
        check_plate(original, plate)
    manifest = {
        "schema": "said.print.page.v1",
        "direction": doc["direction"],
        "sha256": hash_bytes(original),
        "plate": hash_bytes(plate) if plate else None,
        "regions": doc["edits"].get(str(index), []),
        "credit": doc.get("credit", ""),
    }
    meta = json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode()
    check(len(meta) <= MIB)
    return meta, original, plate


def pack_page(doc, fetch):
    """Portable, editable single-page project. No local paths or workspace IDs."""
    meta, original, plate = page_parts(doc, fetch)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("page.json", meta)
        z.writestr("original", original)
        if plate:
            z.writestr("plate", plate)
    check(out.tell() <= MAX_INPUT)
    return out.getvalue()


def check_project_input(name, raw):
    check(
        type(name) is str
        and name
        and 0 < len(raw) <= MAX_INPUT
        and len(name) <= 180
        and "/" not in name
        and "\\" not in name
    )


def unpack_page(name, raw):
    check_project_input(name, raw)
    files = archive(raw)
    check(
        set(files) in ({"page.json", "original"}, {"page.json", "original", "plate"})
        and len(files["page.json"]) <= MIB
    )
    return read_page_parts(
        name, files["page.json"], files["original"], files.get("plate")
    )


def read_page_parts(name, meta, original, plate):
    check(len(meta) <= MIB)
    manifest = json.loads(meta.decode())
    check(
        manifest["schema"] == "said.print.page.v1"
        and manifest["sha256"] == hash_bytes(original)
        and manifest["plate"] == (hash_bytes(plate) if plate else None)
    )
    credit = manifest.get("credit", "")
    check(type(credit) is str and len(credit) <= 4096)
    doc, pages = read_document(
        "original.png" if original.startswith(b"\x89PNG") else "original.jpg", original
    )
    doc.update(
        name=name,
        direction=manifest["direction"],
        edits={"0": manifest["regions"]},
        credit=credit,
    )
    validate(doc)
    with picture(original) as page:
        check(
            all(
                r["x"] + r["w"] <= page.width and r["y"] + r["h"] <= page.height
                for r in doc["edits"]["0"]
            )
        )
    if plate:
        check_plate(original, plate)
        doc["plates"] = {"0": manifest["plate"]}
    return doc, pages, plate


def _image_slots(path, links):
    # Bind choices to exact original src spans, even within the same chapter.
    for chapter, (start, end) in links.get(path, ()):
        token = hash_bytes(f"{path}\0{chapter}\0{start}\0{end}".encode())
        yield token, (chapter, (start, end))


def image_uses(doc, raw, path):
    """Report only direct, local reading-order image references."""
    check(path in doc.get("artwork", {}) and hash_bytes(raw) == doc["sha256"])
    files = archive(raw)
    descriptions = {}

    def label(target, chapter, span, alt):
        if target == path and len(descriptions) < 512:
            descriptions[chapter, span] = " ".join(alt[:180].split())

    *_, opf, links = _epub_index(
        files,
        legacy=not doc.get("svg_text"),
        annotated=doc.get("annotated", False),
        image_label=label,
        svg_images=doc.get("svg_images", False),
    )
    total = len(links.get(path, ()))
    slots = []
    if total <= 512:
        for token, (chapter, span) in _image_slots(path, links):
            slots.append(
                {
                    "id": token,
                    "chapter": chapter,
                    "description": descriptions.get((chapter, span), ""),
                }
            )
    current = doc.get("replacements", {}).get(path, {})
    binding = epub_text.cover_binding(files[opf], opf)
    return {
        "items": slots,
        "total": total,
        "selected": current.get("uses"),
        "cover": bool(binding and binding["path"] == path),
        "cover_selected": current.get("cover", False),
        "jpeg": files[path].startswith(b"\xff\xd8"),
    }


def illustration(doc, raw, path):
    """Open one local manifest image via the ordinary single-page editor."""
    check(
        "epub" in doc
        and path in doc.get("artwork", {})
        and hash_bytes(raw) == doc["sha256"]
    )
    source = archive(raw)[path]
    check(hash_bytes(source) == doc["artwork"][path])
    title = PurePosixPath(path).stem[:125] + (
        ".jpg" if source.startswith(b"\xff\xd8") else ".png"
    )
    child, pages = read_document(title, source)
    child["direction"] = doc["direction"]
    return child, pages


def export(doc, fetch, *, svg=False, plain_text=False, psd=False, report=None):
    validate(doc)
    if "epub" in doc and not plain_text:
        check(not doc.get("pending"), _said_display_copy['print_studio.message_16'])
        raw = fetch(0)
        check(hash_bytes(raw) == doc["sha256"], _said_display_copy['print_studio.message_17'])
        files = archive(raw)
        # Before the navigation fields were added, each pre block occupied one slot.
        # Reconstruct the original offsets before comparing the complete saved layout.
        text, _, layout, locations, extras, artwork, opf, links = _epub_index(
            files,
            split_pre="supplement" in doc,
            legacy=not doc.get("svg_text"),
            annotated=doc.get("annotated", False),
            svg_images=doc.get("svg_images", False),
        )
        check(text == "".join(doc["lines"]) and layout == doc["epub"])
        layout.update(extras)
        edits = {k: epub_text.targets(layout, k, v) for k, v in doc["edits"].items()}
        converted = {}
        cover = None
        for path, replacement in doc.get("replacements", {}).items():
            check(path in artwork and artwork[path] == doc["artwork"][path])
            data = fetch(list(artwork).index(path) + 1)
            check(hash_bytes(data) == replacement["sha256"])
            with picture(files[path]) as before, picture(data) as after:
                check(after.format == "PNG" and before.size == after.size)
            if "uses" in replacement:
                uses = replacement["uses"]
                check(
                    isinstance(uses, list)
                    and 0 < len(uses) <= len(links.get(path, ())) <= 512
                    and all(isinstance(t, str) and len(t) == 64 for t in uses)
                    and len(set(uses)) == len(uses)
                )
                wanted = set(uses)
                chosen = [
                    slot for token, slot in _image_slots(path, links) if token in wanted
                ]
                check(len(chosen) == len(uses), _said_display_copy['print_studio.message_23'])
                links[path] = chosen
                converted[path] = data
            elif before.format == "JPEG":
                converted[path] = data
            else:
                files[path] = data
            if "cover" in replacement:
                check(replacement["cover"] is True and cover is None)
                cover = path
        patches = epub_text.link_pngs(files, opf, links, converted, cover=cover)
        output = epub_text.write(files, locations, edits, xml, patches=patches)
        check(len(output) <= MAX_INPUT, _said_display_copy['print_studio.message_18'])
        try:
            read_document("export.epub", output)
        except epub_text.TextLimitError:
            if report is None:
                raise
            report.update(stage="epub-reimport", readable=False)
        else:
            if report is not None:
                report.update(stage="epub-reimport", readable=True)
        return "epub", output
    if doc["lines"]:
        return "txt", book(doc).encode()

    def page(i):
        source, plate = page_assets(doc, fetch, i)
        rows = doc["edits"].get(str(i), [])
        stats = None if svg or psd else {}
        payload = render(
            source,
            rows,
            svg=svg,
            psd=psd,
            plate=plate,
            report=report if svg else stats,
        )
        # Preserve preview pixels and untouched originals, including pages in CBZ.
        if stats and stats["changed"]:
            from said.core.png_mark import mark_png

            from said.game.print_lettering import STYLE

            # Store a bounded table, including default parameters, without text or file paths.
            active = [row for row in rows if row["target"]]
            columns = ["x", "y", "w", "h", "font", "flow", "shape", *STYLE]
            values = [[r["x"], r["y"], r["w"], r["h"], r.get("font", "auto"), r["flow"],
                       r.get("shape", "rect"),
                       *(r.get(k, default) for k, (_, _, default) in STYLE.items())] for r in active]
            payload = mark_png(
                payload, {"workflow": "print", "workflow_version": 1, "models": [],
                          "regions": len(active), "plate": plate is not None,
                          "columns": columns, "parameters": values},
                metadata_only=True,
            )
        return payload

    if psd:
        return "psd", page(doc["cursor"])
    if svg or not doc["name"].lower().endswith((".cbz", ".saidcomic")):
        return ("svg" if svg else "png"), page(doc["cursor"])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for i in range(len(doc["pages"])):
            rows = doc["edits"].get(str(i), [])
            if any(row["target"] for row in rows):
                payload, ext = page(i), "png"
            else:
                # The input was decoded on import. Preserve untouched pages,
                # including JPEG compression and the source colour profile.
                payload = original_page(doc, fetch, i)
                ext = "jpg" if payload.startswith(b"\xff\xd8") else "png"
            z.writestr(f"{i + 1:04}.{ext}", payload)
            check(out.tell() <= 48 * MIB, _said_display_copy['print_studio.message_22'])
    return "cbz", out.getvalue()
