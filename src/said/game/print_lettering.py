"""CPU lettering for user-confirmed comic regions. No model or external files."""
from said._display_copy import messages as _said_display_copy

import io

from .texture_lettering import _font

HEIGHTS = tuple(f"height_{i}" for i in range(5))
STYLE = {
    **{key: (50, 160, 100) for key in HEIGHTS},
    "opacity": (10, 100, 100),
    "angle": (-90, 90, 0),
    "tracking": (0, 40, 0),
    "skew": (-60, 60, 0),
    "bow": (-60, 60, 0),
    "width": (35, 200, 100),
    "scale": (20, 100, 100),
    "stroke": (0, 20, 0),
    "depth_x": (-64, 64, 0),
    "depth_y": (-64, 64, 0),
    "period": (1, 128, 32),
    "taper": (-60, 60, 0),
}


def vertical_glyphs(text, path):
    from unicodedata import normalize

    import numpy as np

    glyphs = []
    for c in normalize("NFC", text):
        g = _font(c, path) if not c.isspace() else np.zeros((48, 1), np.uint8)
        if c in _said_display_copy['japanese.vertical_rotation_2']:
            g = np.rot90(g, -1)
        if c in _said_display_copy['japanese.vertical_punctuation_3']:
            # Use the upper right of a full em for Japanese punctuation.
            g = np.pad(g, ((0, max(0, 90 - g.shape[0])), (max(0, 90 - g.shape[1]), 0)))
        glyphs.append(g)
    return glyphs


def _columns_mask(target, path):
    import numpy as np
    from PIL import Image

    columns = target.split("\n")
    if (
        len(target) > 64
        or len(columns) > 8
        or any(not part.strip() for part in columns)
    ):
        raise ValueError("Invalid vertical text")
    masks = []
    for part in reversed(columns):
        glyphs = vertical_glyphs(part, path)
        width = max(g.shape[1] for g in glyphs)
        masks.append(
            np.vstack(
                [
                    np.pad(
                        g,
                        (
                            (3, 3),
                            ((width - g.shape[1]) // 2, (width - g.shape[1] + 1) // 2),
                        ),
                    )
                    for g in glyphs
                ]
            )
        )
    if len(masks) == 1:
        return Image.fromarray(masks[0])
    height = max(m.shape[0] for m in masks)
    width = sum(m.shape[1] for m in masks) + 16 * (len(masks) - 1)
    if height * width > 8000000:
        raise ValueError("Text block too large")
    result = Image.new("L", (width, height))
    x = 0
    top_aligned = any(
        "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" for c in target
    )
    for m in masks:
        result.paste(
            Image.fromarray(m), (x, 0 if top_aligned else (height - m.shape[0]) // 2)
        )
        x += m.shape[1] + 16
    return result


def turn_word(target):
    from unicodedata import name, normalize

    word = normalize("NFC", target)
    if not 2 <= len(word) <= 16 or not all(
        c in "!?.,…-–'’0123456789" or (c.isalpha() and name(c, "").startswith("LATIN "))
        for c in word
    ):
        raise ValueError("Choose one short Latin word")
    return word


def validate_turns(target, turns):
    word = turn_word(target)
    if (
        not isinstance(turns, list)
        or len(turns) != len(word)
        or any(type(n) is not int or abs(n) > 24 for n in turns)
    ):
        raise ValueError("Invalid character angles")
    return word


def _turned_word(word, path, turns, tracking):
    """Rotate each letter on the original baseline and fit adjacent silhouettes."""
    import numpy as np
    from PIL import Image, ImageFont

    face = ImageFont.truetype(str(path), 96)
    tiles = []
    for c, angle in zip(word, turns, strict=True):
        glyph = Image.fromarray(_font(c, path))
        _, top, _, bottom = face.getbbox(c, anchor="ls")
        if angle:
            glyph = glyph.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
            glyph = glyph.crop(glyph.getbbox())
        tiles.append((glyph, round((top + bottom - glyph.height) / 2)))
    first = min(y for _, y in tiles)
    height = max(y + g.height for g, y in tiles) - first
    gap = 5 + round(96 * tracking / 100)
    width = sum(g.width + gap for g, _ in tiles)
    if width * height > 2000000:
        raise ValueError("Word too large")
    canvas = np.zeros((height, width), np.uint8)
    edge = np.full(height, -gap, dtype=int)
    advance = 0
    for glyph, y in tiles:
        pixels = np.asarray(glyph)
        top = y - first
        scan = slice(top, top + glyph.height)
        ink = pixels > 0
        used = ink.any(axis=1)
        left = ink.argmax(axis=1)
        right = glyph.width - 1 - ink[:, ::-1].argmax(axis=1)
        x = max(advance, int((edge[scan][used] + gap - left[used]).max()))
        area = canvas[scan, x : x + glyph.width]
        np.maximum(area, pixels, out=area)
        edge[scan][used] = x + right[used]
        advance = x + round(glyph.width * 0.68) + gap - 5
    out = Image.fromarray(canvas)
    return out.crop(out.getbbox())


def lines_mask(target, path, *, vertical=False, turns=None, tracking=0):
    from PIL import Image, ImageDraw, ImageFont

    if type(tracking) is not int or not 0 <= tracking <= STYLE["tracking"][1]:
        raise ValueError("Invalid tracking")
    if tracking and turns is None:
        turns = [0] * len(turn_word(target))
    if turns is not None:
        word = validate_turns(target, turns)
        if vertical:
            raise ValueError("Horizontal lettering required")
        if tracking or any(turns):
            return _turned_word(word, path, turns, tracking)
    if vertical:
        return _columns_mask(target, path)
    if "\n" not in target:
        return Image.fromarray(_font(target, path))
    face = ImageFont.truetype(path, 96)
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    box = probe.multiline_textbbox(
        (0, 0), target, font=face, align="center", spacing=12
    )
    from math import ceil

    size = ceil(box[2] - box[0]), ceil(box[3] - box[1])
    if min(size) < 1 or size[0] * size[1] > 8000000:
        raise ValueError("Text block too large")
    alpha = Image.new("L", size)
    ImageDraw.Draw(alpha).multiline_text(
        (-box[0], -box[1]), target, font=face, fill=255, align="center", spacing=12
    )
    return alpha


def warp(alpha, row):
    """Use normalized line coordinates for bowed, slanted and tapered text."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    heights = [row.get(k, 100) for k in HEIGHTS]
    variable = any(value != 100 for value in heights)
    if not variable and not any(
        row.get(k, default) != default
        for k, (_, _, default) in STYLE.items()
        if k in ("angle", "skew", "bow", "taper", "width")
    ):
        return alpha
    alpha.thumbnail((2048, 1536), Image.Resampling.LANCZOS)
    w = max(2, round(alpha.width * row.get("width", 100) / 100))
    h = alpha.height
    pad = round(h * abs(row.get("skew", 0)) / 100) + 2
    border = round(h * (abs(row.get("bow", 0)) + abs(row.get("taper", 0))) / 100) + 2
    if variable:
        # Maximum linear taper is 1.6 times the normal height.
        border += round(h * max(0, max(heights) - 100) * 0.008)
        pad = max(pad, round((h / 2 + border) * abs(row.get("skew", 0)) / 100) + 2)
        knots = np.linspace(0, 1, len(heights))
    size = w + 2 * pad, h + 2 * border
    if size[0] * size[1] > 10000000:
        raise ValueError("Warp too large")
    # Process strips to bound the working arrays for large lettering.
    out = np.zeros(size[::-1], np.uint8)
    source = np.asarray(alpha)
    x = np.arange(size[0], dtype=np.float32)[None, :] - pad
    for first in range(0, size[1], 128):
        y = (
            np.arange(first, min(first + 128, size[1]), dtype=np.float32)[:, None]
            - border
        )
        u = (x + (y - h / 2) * row.get("skew", 0) / 100) / w
        center = h * (0.5 - 4 * u * (1 - u) * row.get("bow", 0) / 100)
        magnification = 1 + (2 * u.clip(0, 1) - 1) * row.get("taper", 0) / 100
        if variable:
            magnification *= np.interp(u, knots, heights).astype(np.float32) / 100
        v = (y - center) / magnification + h / 2
        out[first : first + 128] = cv.remap(source, u * alpha.width, v, cv.INTER_CUBIC)
    transformed = Image.fromarray(out)
    transformed = transformed.crop(transformed.getbbox())
    if row.get("angle"):
        transformed = transformed.rotate(
            row["angle"], resample=Image.Resampling.BICUBIC, expand=True
        )
    return transformed.crop(transformed.getbbox())


def outline_mask(face, stroke):
    import cv2 as cv

    diameter = 2 * stroke + 1
    return cv.dilate(
        face, cv.getStructuringElement(cv.MORPH_ELLIPSE, (diameter, diameter))
    )


def depth_mask(face, dx, dy):
    import cv2 as cv
    import numpy as np

    anchor = (max(0, dx), max(0, dy))
    line = np.zeros((abs(dy) + 1, abs(dx) + 1), np.uint8)
    cv.line(line, anchor, (max(0, -dx), max(0, -dy)), 1)
    return cv.dilate(face, line, anchor=anchor)


def inks(alpha, row, box_scale):
    """Return registered masks in paint order, outline first."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageOps

    alpha = warp(alpha, row)
    hollow = row.get("hollow", False)
    stroke = max(1 if hollow else 0, row.get("stroke", 0))
    w, h = row["w"], row["h"]
    factor = box_scale * row.get("scale", 100) / 100
    # Reserve room for the entire swept edge before scaling the face.
    dx, dy = row.get("depth_x", 0), row.get("depth_y", 0)
    size_ratio = (
        min(
            (w - 2 - 2 * stroke - abs(dx)) / alpha.width,
            (h - 2 - 2 * stroke - abs(dy)) / alpha.height,
        )
        * factor
    )
    size = round(alpha.width * size_ratio), round(alpha.height * size_ratio)
    if min(size) < 2:
        raise ValueError(_said_display_copy['game.print_lettering.message_4'])
    alpha = alpha.resize(size, Image.Resampling.LANCZOS)
    if stroke or dx or dy:
        alpha = ImageOps.expand(
            alpha,
            (
                stroke + max(-dx, 0),
                stroke + max(-dy, 0),
                stroke + max(dx, 0),
                stroke + max(dy, 0),
            ),
        )
        face = np.asarray(alpha)
        outline = row.get("outline", "#000000")
        if stroke:
            face = outline_mask(face, stroke)
        if dx or dy:
            swept = depth_mask(face, dx, dy)
            if hollow:
                swept = cv.subtract(swept, np.asarray(alpha))
            yield "Depth", row.get("edge", outline), Image.fromarray(swept)
        if hollow:
            # Leave the restored paper visible inside outlined glyphs.
            alpha = Image.fromarray(cv.subtract(face, np.asarray(alpha)))
        elif stroke:
            yield "Outline", outline, Image.fromarray(face)
    if row.get("opacity", 100) != 100:
        alpha = alpha.point(lambda x: round(x * row["opacity"] / 100))
    yield "Ink", row["ink"], alpha


def color_ramp(start, end, height, split=None):
    """Match the measured vertical axis of the edit box even for warped text."""
    import numpy as np

    if split is not None:
        cut = round(height * split / 1000)
        return np.where(np.arange(height)[:, None] < cut, start, end).astype(np.uint8)
    return np.linspace(start, end, height).round().astype(np.uint8)


def ink_lighting(patch, row, stencil=None):
    """Estimate a smooth opacity field from local ink contrast, never copy glyphs."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    if patch.width * patch.height > 1_000_000 or patch.getextrema()[3] != (255, 255):
        raise ValueError("Needs a small opaque sample")
    paper = np.asarray(ImageColor.getrgb(row["paper"]), np.float32)
    direction = np.asarray(ImageColor.getrgb(row["ink"]), np.float32) - paper
    energy = float(direction @ direction)
    if energy < 3 * 48**2:
        raise ValueError("Low contrast")
    strength = np.clip(
        (np.asarray(patch.convert("RGB"), np.float32) - paper) @ direction / energy,
        0,
        1,
    )
    if stencil is not None:
        strength[np.asarray(stencil) == 0] = 0
    if np.count_nonzero(strength > 0.4) < 12:
        raise ValueError("No matching source ink")
    # Local peaks suppress antialiasing. Normalize by evidence so whitespace
    # between the source glyphs does not cut holes in a different translation.
    unit = max(1, min(10, round(min(patch.size) / 20)))
    peak = cv.dilate(strength, np.ones((unit * 2 + 1, unit * 2 + 1), np.uint8))
    evidence = (peak > 0.08).astype("float32")

    def smooth(a):
        return cv.GaussianBlur(
            a,
            (0, 0),
            min(20, max(3, patch.width / 30)),
            sigmaY=min(20, max(3, patch.height / 15)),
        )

    weight = smooth(evidence)
    field = np.where(
        weight > 0.12, smooth(peak * evidence) / np.maximum(weight, 0.001), 1
    )
    return Image.fromarray(np.rint(np.clip(field, 0.25, 1) * 255).astype("uint8"))


def pattern_periods(original, row):
    """Rank offsets on both flanks of the lettering without reading the lettering."""
    import numpy as np

    x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
    side = row.get("sample", "bottom")
    vertical = side in ("top", "bottom")
    left = max(0, x - 24)
    right = min(original.width, x + w + 24)
    top = max(0, y - 24)
    bottom = min(original.height, y + h + 24)
    boxes = (
        [(left, y, x, y + h), (x + w, y, right, y + h)]
        if vertical
        else [(x, top, x + w, y), (x, y + h, x + w, bottom)]
    )
    strips = [np.asarray(original.crop(box).convert("L"), np.int16) for box in boxes]
    profile = (
        np.concatenate(strips, axis=1) if vertical else np.concatenate(strips, axis=0).T
    )
    reach = {
        "top": y,
        "bottom": original.height - y - h,
        "left": x,
        "right": original.width - x - w,
    }[side]
    if reach < 1 or profile.shape[1] < 4 or len(profile) < 12 or profile.std() < 5:
        return []
    # A panel edge can have the correct pitch but contaminate the repeated
    # strip. Stop suggestions before a large cross-strip brightness step.
    sample = np.asarray(_sample_strip(original, row, min(reach, 128)).convert("L"))
    levels = sample.mean(axis=1 if vertical else 0)
    if side in ("left", "top"):
        levels = levels[::-1]
    delta = np.abs(levels - np.median(levels[:6]))
    jumps = np.flatnonzero(delta > max(72, 4 * float(np.median(delta[:6]))))
    if len(jumps):
        reach = min(reach, int(jumps[0]))
    errors = []
    for p in range(1, min(128, reach, len(profile) // 2) + 1):
        err = float(np.abs(profile[p:] - profile[:-p]).mean())
        errors.append((err, p))
    if not errors:
        return []
    baseline = float(np.median([e for e, _ in errors]))
    best = min(errors)[0]
    return [
        p
        for e, p in sorted(errors)
        if e + 1 < baseline * 0.8 and e <= max(4, best * 1.8)
    ][:5]


def _sample_strip(original, row, p):
    x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
    side = row.get("sample", "bottom")
    if w * h > 4_000_000 or not 1 <= p <= 128:
        raise ValueError("Pattern limit")
    boxes = {
        "top": (x, y - p, x + w, y),
        "bottom": (x, y + h, x + w, y + h + p),
        "left": (x - p, y, x, y + h),
        "right": (x + w, y, x + w + p, y + h),
    }
    box = boxes[side]
    if min(box) < 0 or box[2] > original.width or box[3] > original.height:
        raise ValueError("Sample outside page")
    strip = original.crop(box).convert("RGBA")
    if strip.getextrema()[3] != (255, 255):
        raise ValueError("Pattern requires opaque source")
    return strip


def pattern_fill(original, row):
    """Repeat an adjacent native strip, without sampling any previous edits."""
    import numpy as np
    from PIL import Image

    w, h = row["w"], row["h"]
    side = row.get("sample", "bottom")
    p = row.get("period", 32)
    strip = _sample_strip(original, row, p)
    axis = 0 if side in ("top", "bottom") else 1
    length = (h, w)[axis]
    offset = 0 if side in ("top", "left") else -length
    return Image.fromarray(
        np.take(np.asarray(strip), (np.arange(length) + offset) % p, axis=axis)
    )


def _edge_labels(labels, stencil=None):
    """Include components cut at either the rectangular crop or a free mask."""
    import numpy as np

    if stencil is None:
        return np.unique(
            np.concatenate(([0], labels[0], labels[-1], labels[:, 0], labels[:, -1]))
        )
    import cv2 as cv

    inside = (np.asarray(stencil) > 0).astype("uint8")
    core = cv.erode(
        inside, np.ones((3, 3), np.uint8), borderType=cv.BORDER_CONSTANT, borderValue=0
    )
    return np.unique(np.append(labels[inside > core], 0))


def _paper_ink(rgb, paper):
    """Apply the same paper contrast threshold to selection and review."""
    import numpy as np

    return np.abs(np.asarray(rgb, np.int16) - paper).max(axis=2) > 48


def stroke_mask(
    patch,
    color,
    points=None,
    *,
    toggle=None,
    stencil=None,
    expand=True,
    report=None,
    interior=False,
):
    """Select connected ink at explicit local pixels, with an optional size proposal."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    w, h = patch.size
    if type(interior) is not bool or (
        interior and (points is not None or toggle is not None)
    ):
        raise ValueError("Choose automatic or manual strokes")
    if w * h > 1_000_000 or patch.convert("RGBA").getextrema()[3] != (255, 255):
        raise ValueError("Choose a small opaque area")
    paper = np.asarray(ImageColor.getrgb(color), np.int16)
    ink = _paper_ink(patch.convert("RGB"), paper)
    if stencil is not None:
        ink &= np.asarray(stencil) > 0
    # A paper colour mismatch can label the complete panel as a single mark.
    area = w * h if stencil is None else int(np.count_nonzero(stencil))
    dense = bool(area and np.count_nonzero(ink) >= 0.85 * area)
    if report is not None:
        report["dense"] = dense
    if dense and points is None and toggle is None:
        return Image.new("L", patch.size), []
    count, labels, stats, _ = cv.connectedComponentsWithStats(ink.astype("uint8"))

    def label(point):
        if (
            not isinstance(point, list)
            or len(point) != 2
            or not all(
                type(p) is int and 0 <= p < limit
                for p, limit in zip(point, (w, h), strict=True)
            )
        ):
            raise ValueError("Invalid stroke coordinate")
        return int(labels[point[1], point[0]])

    border = _edge_labels(labels, stencil) if interior or report is not None else None
    if points is None and interior:
        ids = np.setdiff1d(np.arange(1, count), border)
        sizes = stats[ids, cv.CC_STAT_AREA]
        limit = max(5, int(sizes.max(initial=0) * 0.05))
        chosen = {
            int(i): None
            for i in ids[np.argsort(-sizes)[:96]]
            if stats[i, cv.CC_STAT_AREA] >= limit
        }
    elif points is None:
        # Keep thin shading and small specks out of the first proposal.
        areas = stats[1:, cv.CC_STAT_AREA]
        limit = max(8, int(areas.max(initial=0) * 0.065))
        ids = np.flatnonzero(areas >= limit) + 1
        tall = ids[stats[ids, cv.CC_STAT_HEIGHT] >= h * 0.43]
        if len(tall):
            ids = tall
        else:
            # Several short lines or upright kana: keep interior strokes and
            # punctuation, discarding panel borders cut by the selection.
            x, y, width, height, _ = stats[1:].T
            contained = (x > 0) & (y > 0) & (x + width < w) & (y + height < h)
            ids = (
                np.flatnonzero(
                    contained & (areas >= max(5, int(areas.max(initial=0) * 0.05)))
                )
                + 1
            )
        ids = ids[np.argsort(-areas[ids - 1])[:96]]
        # Outlined glyphs can contain disconnected islands of dark ink.
        if len(ids):
            silhouette = np.isin(labels, ids).astype(np.uint8)
            cv.drawContours(
                silhouette,
                cv.findContours(silhouette, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[
                    0
                ],
                -1,
                1,
                -1,
            )
            ids = np.union1d(ids, np.unique(labels[silhouette > 0]))
            ids = ids[ids != 0][:96]
        chosen = {int(i): None for i in ids}
    else:
        if not isinstance(points, list) or len(points) > 96:
            raise ValueError("Too many selected strokes")
        chosen = {label(p): p for p in points}
        if 0 in chosen:
            raise ValueError("Stroke anchor no longer matches the original")
    if toggle is not None:
        k = label(toggle)
        if k in chosen:
            chosen.pop(k)
        elif k and len(chosen) < 96:
            chosen[k] = toggle
    if any(v is None for v in chosen.values()):
        first = np.full(count, w * h, dtype=np.int32)
        np.minimum.at(first, labels.ravel(), np.arange(w * h, dtype=np.int32))
        for k in chosen:
            chosen[k] = [int(first[k] % w), int(first[k] // w)]
    selected = np.zeros(count, dtype=np.uint8)
    selected[list(chosen)] = 1
    if report is not None:
        report.update(
            edge_count=int(len(border) - 1),
            edge_selected=int(selected[border].sum()),
            interior=interior,
        )
    if not expand:
        return Image.fromarray(selected[labels] * 255), list(chosen.values())
    mask = cv.dilate(selected[labels], np.ones((3, 3), np.uint8))
    mask[ink & (selected[labels] == 0)] = 0
    if stencil is not None:
        mask[np.asarray(stencil) == 0] = 0
    return Image.fromarray(mask * 255), list(chosen.values())


def source_style(patch, paper, source, area=None):
    """Estimate the lettering family from local stroke contrast on light paper."""
    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    # Calibration is for Japanese lettering. A low contrast Latin sans face
    # can have the same stroke histogram as a hand-lettered kana caption.
    if not any("\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" for c in source):
        return "auto"
    if patch.width * patch.height > 1_000_000 or min(ImageColor.getrgb(paper)) < 205:
        return "auto"
    try:
        inside = np.asarray(isolated_marks(patch, paper)) > 127
    except ValueError:
        return "auto"
    if area is not None:
        inside &= np.asarray(area) > 127
    ink = inside & (np.asarray(patch.convert("L")) < 165)
    if not .003 < ink.mean() < .38:
        return "auto"
    # Local maxima measure stroke radii without counting the thin edges twice.
    radii = cv.distanceTransform(ink.astype("uint8"), cv.DIST_L2, 5)
    peaks = radii[ink & (radii == cv.dilate(radii, np.ones((3, 3), "uint8")))]
    if peaks.size < 40:
        return "auto"
    normal = np.percentile(peaks, 80)
    if normal < 2:
        return "auto"
    fine = np.mean(peaks <= .59 * normal)
    if fine >= .22:
        return "serif"
    if fine <= .06 and np.percentile(peaks, 95) <= 1.35 * normal:
        return "comic"
    return "auto"


def isolated_marks(patch, color):
    """Keep connected panel borders and bubble geometry that touch the selection."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    if patch.width * patch.height > 4_000_000:
        raise ValueError("Region too large")
    rgb = np.asarray(patch.convert("RGB"))
    paper = np.asarray(ImageColor.getrgb(color), dtype=np.int16)
    delta = np.abs(rgb.astype(np.int16) - paper).max(axis=2)
    _, labels = cv.connectedComponents((delta > 48).astype("uint8"))
    border = _edge_labels(labels)
    inside = ~np.isin(labels, border)
    if not inside.any():
        raise ValueError("No isolated marks")
    mask = cv.dilate(inside.astype("uint8"), np.ones((3, 3), np.uint8))
    mask[(labels != 0) & ~inside] = 0
    return Image.fromarray(mask * 255)


def validate_repair_lines(row):
    lines = row.get("repair_lines")
    if lines is None and "repair_lines" not in row:
        return
    if (
        not isinstance(lines, list)
        or not 1 <= len(lines) <= 8
        or row["w"] * row["h"] > 250000
        or max(row["w"], row["h"]) > 1600
    ):
        raise ValueError("Invalid line selection")
    for line in lines:
        if (
            not isinstance(line, list)
            or len(line) != 5
            or not all(type(n) is int for n in line)
        ):
            raise ValueError("Invalid line")
        x, y, u, v, size = line
        if not (
            1 <= size <= 8
            and (x, y) != (u, v)
            and 0 <= min(x, u) <= max(x, u) < row["w"]
            and 0 <= min(y, v) <= max(y, v) < row["h"]
        ):
            raise ValueError("Invalid endpoints")


def reconnect_lines(source, patch, row):
    """Continue confirmed straight strokes without expanding the repair alpha."""
    from PIL import Image, ImageColor, ImageDraw

    validate_repair_lines(row)
    paper = ImageColor.getrgb(row["paper"])
    coverage = patch.getchannel("A")
    result = patch.convert("RGB")
    pixels = source.convert("RGBA")
    for x, y, u, v, width in row["repair_lines"]:
        a, b = pixels.getpixel((x, y)), pixels.getpixel((u, v))
        if (
            min(a[3], b[3]) != 255
            or max(abs(a[i] - b[i]) for i in range(3)) > 48
            or min(max(abs(c[i] - paper[i]) for i in range(3)) for c in (a, b)) <= 48
        ):
            raise ValueError("Choose two matching ink pixels")
        ink = tuple((a[i] + b[i] + 1) // 2 for i in range(3))
        if x == u or y == v:
            # Cover both end pixels completely. For even widths use the
            # first of the two centre pixels as the selected coordinate.
            lo, hi = (width - 1) // 2, width // 2
            box = (
                (min(x, u), y - lo, max(x, u), y + hi)
                if y == v
                else (x - lo, min(y, v), x + hi, max(y, v))
            )
            ImageDraw.Draw(result).rectangle(box, fill=ink)
            continue
        mask = Image.new("L", (patch.width * 3, patch.height * 3))
        ImageDraw.Draw(mask).line(
            [(3 * x + 1, 3 * y + 1), (3 * u + 1, 3 * v + 1)], fill=255, width=3 * width
        )
        result.paste(
            ink, (0, 0, *patch.size), mask.resize(patch.size, Image.Resampling.BOX)
        )
    result.putalpha(coverage)
    return result


def restore_colored_marks(crop, stencil, ink):
    """Repair saturated lettering with a light outline on an illustrated page."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    if crop.width * crop.height > 1000000:
        raise ValueError("Region too large")
    rgb = np.asarray(crop.convert("RGB"))
    allowed = np.asarray(stencil)>0 if stencil is not None else np.ones(rgb.shape[:2],bool)
    hue = cv.cvtColor(rgb,cv.COLOR_RGB2HSV)
    color = cv.cvtColor(np.uint8([[ImageColor.getrgb(ink)]]),cv.COLOR_RGB2HSV)[0,0]
    if color[1]<80:
        raise ValueError("Select saturated lettering ink")
    diff = np.abs(hue[:,:,0].astype(int)-int(color[0]))
    sat = hue[:,:,1].astype(int)
    value = hue[:,:,2].astype(int)
    # Light reflections dilute saturation, shadows increase it.
    chroma = sat * value / 255
    core = ((np.minimum(diff,180-diff)<=10) & (chroma>110) &
            (sat>max(90,int(color[1])-78)) & allowed)
    radius = max(2,min(7,round(min(rgb.shape[:2])*.044)))
    def grow(mask,n):
        return cv.dilate(mask.astype("uint8"),cv.getStructuringElement(cv.MORPH_ELLIPSE,(2*n+1,2*n+1)))>0
    count,labels,stats,_ = cv.connectedComponentsWithStats(core.astype("uint8"))
    light = rgb.min(axis=2)>175
    adjacent = grow(light,2)
    mask = np.zeros_like(core)
    for i in np.argsort(stats[1:,4])[::-1][:100]+1:
        if stats[i,4]<5:
            break
        component = labels==i
        if np.count_nonzero(component & adjacent)>=stats[i,4]*.12:
            mask |= component
    border = grow(mask,radius) & (rgb.min(axis=2)>145)
    erase = grow(mask|border,2) & allowed
    if not mask.any() or erase.sum()>.65*allowed.sum():
        raise ValueError("Uncertain lettering mask")
    alpha = erase.astype("uint8")*255
    repaired = cv.inpaint(rgb,alpha,3,cv.INPAINT_TELEA)
    return Image.fromarray(np.dstack((repaired,alpha)))


def restore_paper(crop, stencil):
    """Repair contrasting print on fairly even paper using local neighbourhoods."""
    import cv2 as cv
    import numpy as np

    if crop.width * crop.height > 2_000_000 or crop.getextrema()[3] != (255, 255):
        raise ValueError("Needs a small opaque region")
    rgb = np.asarray(crop.convert("RGB"))
    allowed = (
        np.ones(rgb.shape[:2], bool) if stencil is None else np.asarray(stencil) > 0
    )
    paper = np.median(rgb[allowed], axis=0).astype(np.int16)
    distance = np.abs(rgb.astype(np.int16) - paper).max(axis=2)
    threshold = max(
        32, min(100, round(float(np.percentile(distance[allowed], 95)) * 0.30))
    )
    marks = (distance > threshold) & allowed
    if not marks.any() or marks.sum() > 0.45 * allowed.sum():
        raise ValueError("Unclear paper colour")
    mask = cv.dilate(marks.astype("uint8"), np.ones((3, 3), np.uint8))
    # Do not let decoration outside an irregular mask bleed into the fill.
    source = rgb.copy()
    source[~allowed] = paper
    if mask[allowed].mean() > 0.93:
        raise ValueError("No paper sample")
    return repair_masked(source, mask, mask * allowed)


def repair_masked(source, hidden, replace):
    """Exclude retained letters from the samples but write only the requested mask."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    clean = cv.inpaint(source, hidden.astype(np.uint8), 3, cv.INPAINT_NS)
    result = Image.fromarray(clean)
    result.putalpha(Image.fromarray(replace.astype(np.uint8) * 255))
    return result


def _cover_removed(layers, protected, removed, dx, dy, patch):
    """Prefer nearby positions that cover more of the actual erased strokes."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    h,w = protected.shape
    alpha = layers[0][2]
    base = (w-alpha.width)//2+dx, (h-alpha.height)//2+dy
    protected = np.ascontiguousarray(protected != 0, dtype=np.uint8)
    field = np.ascontiguousarray(removed,dtype=np.uint8)
    if field.shape != (h,w) or w*h>1_000_000 or field.sum()<16:
        return layers,dx,dy

    rgb = np.asarray(patch.convert("RGB"))
    paper = np.median(rgb[removed],axis=0).astype(np.int16)
    retained = ((np.abs(rgb.astype(np.int16)-paper).max(axis=2)>48) & ~removed)
    def coverage(stack):
        # A white border on white paper contributes no visible lettering.
        visible = np.zeros((stack[0][2].height,stack[0][2].width),np.float32)
        for _,color,layer in stack:
            opacity = np.asarray(layer,dtype=np.float32)/255
            contrast = int(np.abs(np.asarray(ImageColor.getrgb(color))-paper).max())
            visible += opacity*(contrast-visible)
        return visible.astype(np.uint8)

    def loss(stack,x,y):
        width,height = stack[0][2].size
        part = np.s_[y:y+height,x:x+width]
        original = rgb[part].astype(np.float32)
        out = original.copy()
        for _,color,layer in stack:
            out += (np.asarray(layer,dtype=np.float32)[:,:,None]/255)*(np.asarray(ImageColor.getrgb(color),np.float32)-out)
        changed = np.abs(out-original).max(axis=2)>32
        dark = (original.mean(axis=2)<100) & ~removed[part]
        return np.array([np.count_nonzero(changed & retained[part]),np.count_nonzero(changed & dark)])

    x,y = base
    start = coverage(layers)
    baseline = float((field[y:y+alpha.height,x:x+alpha.width]*start.astype(np.float32)).sum())
    budget = loss(layers,x,y)
    best = baseline+max(255.,baseline*.015)
    result = layers,dx,dy
    # Keep aspect ratio and registration of the shadow, outline and fill.
    for percent in (100,104,108,96):
        width,height = [max(1,round(v*percent/100)) for v in alpha.size]
        if width>w or height>h:
            continue
        stack = layers if percent==100 else [
            (kind,color,a.resize((width,height),Image.Resampling.LANCZOS))
            for kind,color,a in layers]
        ink = coverage(stack)
        opaque = np.maximum.reduce([np.asarray(a) for _,_,a in stack])>0
        opaque = opaque.astype(np.uint8)
        cx,cy = (w-width)//2+dx,(h-height)//2+dy
        rx,ry = min(48,w//8),min(24,h//8)
        left,right = max(0,cx-rx),min(w,cx+width+rx)
        top,bottom = max(0,cy-ry),min(h,cy+height+ry)
        if right-left<width or bottom-top<height:
            continue
        bounds = np.s_[top:bottom,left:right]
        score = cv.matchTemplate(field[bounds],ink,cv.TM_CCORR)
        hits = cv.matchTemplate(protected[bounds],opaque,cv.TM_CCORR)
        yy,xx = np.ogrid[:score.shape[0],:score.shape[1]]
        penalty = ((xx+left-cx)/max(rx,1))**2 + ((yy+top-cy)/max(ry,1))**2
        score -= max(baseline,255.)*(.04*penalty+.003*abs(percent-100))
        score[hits>.5] = -1
        for _ in range(12):
            iy,ix = np.unravel_index(score.argmax(),score.shape)
            px,py = int(ix)+left,int(iy)+top
            if score[iy,ix]<=best:
                break
            if (not np.any(opaque & protected[py:py+height,px:px+width])
                    and np.all(loss(stack,px,py)<=budget)):
                best = score[iy,ix]
                result = stack,px-(w-width)//2,py-(h-height)//2
                break
            score[iy,ix] = -1
    return result


def fit_marks(patch, color, layers, stencil=None, removed=None):
    """Shrink the complete ink stack if any glyph would touch retained artwork."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor

    protected = np.zeros((patch.height, patch.width), np.uint8)
    if color:
        delta = np.abs(
            np.asarray(patch.convert("RGB")).astype(np.int16)
            - np.asarray(ImageColor.getrgb(color), np.int16)
        ).max(axis=2)
        protected = cv.dilate((delta > 48).astype("uint8"), np.ones((5, 5), np.uint8))
    if stencil is not None:
        protected[np.asarray(stencil) == 0] = 1
    if not protected.any() and removed is None:
        return layers, 0, 0
    alpha = layers[0][2]
    for percentage in range(100, 39, -4):
        size = tuple(max(1, round(v * percentage / 100)) for v in alpha.size)
        left = (patch.width - size[0]) // 2
        top = (patch.height - size[1]) // 2
        area = protected[top : top + size[1], left : left + size[0]]
        scaled = alpha.resize(size, Image.Resampling.LANCZOS)
        mask = (np.asarray(scaled) > 0).astype("uint8")
        dx = dy = 0
        if np.any(mask & area):
            # For asymmetric bubbles find the closest exact, collision-free placement.
            if patch.width * patch.height > 1000000:
                continue
            cost = cv.matchTemplate(protected, mask, cv.TM_CCORR)
            yy, xx = np.where(cost < 0.5)
            if not len(xx):
                continue
            best = np.argmin((xx - left) ** 2 + (yy - top) ** 2)
            dx, dy = int(xx[best] - left), int(yy[best] - top)
            area = protected[
                top + dy : top + dy + size[1], left + dx : left + dx + size[0]
            ]
        if not np.any(mask & area):
            stack = [(name,c,a.resize(size,Image.Resampling.LANCZOS)) for name,c,a in layers]
            if removed is not None:
                return _cover_removed(stack,protected,removed,dx,dy,patch)
            return stack,dx,dy
    raise ValueError(_said_display_copy['game.print_lettering.message_1'])


def psd(original, layers, composite):
    from psd_tools import PSDImage
    from psd_tools.psd import PSD

    if original.getextrema()[3] != (255, 255):
        raise ValueError("PSD needs opaque artwork")
    doc = PSDImage.new("RGB", original.size)
    doc.create_pixel_layer(original.convert("RGB"), "Original")
    for title, patch, x, y in layers:
        doc.create_pixel_layer(patch, title, left=x, top=y)
    out = io.BytesIO()
    doc.save(out)
    # The library composites in floating point. Bind the merged image to
    # SAID's approved 8-bit result without flattening any layer or mask.
    del doc
    out.seek(0)
    record = PSD.read(out)
    if record.header.depth != 8 or record.header.channels != 3:
        raise ValueError("Unexpected PSD channel layout")
    planes = [composite.getchannel(k).tobytes() for k in "RGB"]
    record.image_data.set_data(planes, record.header)
    out.seek(0)
    record.write(out)
    return out.getvalue()[: out.tell()]
