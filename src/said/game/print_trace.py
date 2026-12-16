"""Fit editable lettering from reduced contours, never storing bitmap data in a draft."""
from __future__ import annotations
from said._display_copy import messages as _said_display_copy

import re

from said.print_studio import check


def japanese_label(text):
    return bool(re.fullmatch(_said_display_copy['japanese.trace_label_2'], text)
                and any(ord(c) > 255 for c in text))


def _label(rgb, mask, row, facts):
    """Match the colour, ink density and bounding box, not individual kana."""
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageColor
    from .print_lettering import lines_mask
    from said.print_studio import _face

    paper = np.array(ImageColor.getrgb(facts["style"]["paper"]), dtype=float)
    ink = np.array(ImageColor.getrgb(facts["style"]["ink"]), dtype=float)
    vector = ink - paper
    check(np.linalg.norm(vector) >= 70 and abs(facts["style"]["angle"]) <= 8)
    # Separate printing from a faint drop shadow on bright paper.
    alpha = ((rgb - paper) @ vector) / (vector @ vector)
    residual = np.max(abs(rgb - paper - alpha[:, :, None] * vector), axis=2)
    core = ((alpha >= .5) & (residual <= 29)).astype("uint8")
    check(core.sum() > .70 * mask.sum())
    check(np.median(np.max(abs(rgb[core > 0] - ink), axis=1)) <= 20)
    x, y, w, h = cv.boundingRect(core)
    check(w > h and h >= 16 and min(x, y, row["w"]-x-w, row["h"]-y-h) >= 1)
    density = core.sum() / (w*h)
    check(.08 <= density <= .55 and w >= 6 * len(row["target"]))
    source = _paths(core, .53)
    # Try a small fixed selection of Latin faces on the actual translation.
    best = None
    for name in ("sans", "bold", "comic-bold", "shout"):
        try:
            path = _face(dict(row, target=row["target"], font=name))
            tile = lines_mask(row["target"], path)
            tile = tile.crop(tile.getbbox())
            stretch = (w/h) / (tile.width/tile.height)
            if not .48 <= stretch <= 1.65:
                continue
            plane = np.asarray(tile.resize((w,h), Image.Resampling.LANCZOS))
            score = abs(float(np.mean(plane))/255 - density) + .09*abs(np.log(stretch))
            if best is None or score < best[0]:
                best = (score, name, plane)
        except (ValueError, OSError):
            continue
    check(best is not None and best[0] <= .20)
    _, family, tile = best
    target = np.zeros_like(core)
    target[y:y+h, x:x+w] = tile
    color = facts["style"]["ink"]
    # Estimate a soft drop shadow only when the original has neutral shading
    # consistently offset from a single chromatic lettering colour.
    def shadow_settings():
        if np.ptp(ink) < 40 or min(paper) < 230:
            return None
        neutral = np.ptp(rgb, axis=2) < 16
        weight = np.where(neutral, 1 - rgb.mean(axis=2) / paper.mean(), 0).clip(0, 1)
        if (weight > .10).sum() < .05 * core.sum():
            return None
        best_match = None
        for radius in (1, 2, 3):
            expanded = cv.dilate(core, np.ones((radius*2+1, radius*2+1), np.uint8))
            blurred = cv.GaussianBlur(expanded.astype("float32"), (9,9), 1.8)
            for dy in (2, 4, 6, 8):
                for dx in (-4, -2, 0, 2, 4):
                    shift = np.float32([[1, 0, dx], [0, 1, dy]])
                    sample = cv.warpAffine(blurred, shift, (row["w"], row["h"]))
                    sample *= 1 - expanded
                    amp = min(.6, (sample*weight).sum() / max(1, (sample*sample).sum()))
                    loss = float(np.sum((sample*amp - weight)**2))
                    if best_match is None or loss < best_match[0]:
                        best_match = (loss, shift, radius, amp)
        if best_match[0] < .45 * np.sum(weight**2):
            return best_match[1:]
        return None

    shadow = shadow_settings()

    def paint(coverage):
        layers = []
        if shadow:
            shift, radius, amplitude = shadow
            visible = (coverage >= 128).astype("uint8")
            expanded = cv.dilate(visible, np.ones((2*radius+1,2*radius+1), np.uint8))
            blurred = cv.GaussianBlur(expanded.astype("float32"), (9,9), 1.8)
            shade = cv.warpAffine(blurred, shift, (row["w"],row["h"])) * (1-expanded)
            layers.append(("Depth", "#000000", Image.fromarray((shade*amplitude*255).astype("uint8"))))
        layers.append(("Ink", color, Image.fromarray(coverage)))
        return layers

    return paint(source), dict(row, trace="contour-1", ink=color, font=family), paint(target)



def eligible(row):
    from .print_autofit import MAX_FIT_PIXELS

    return (
        row["flow"] == "ltr" and row.get("shape", "rect") == "rect"
        and row.get("background", "solid") in ("solid", "restore")
        and row["w"] * row["h"] <= MAX_FIT_PIXELS and max(row["w"], row["h"]) <= 1400
        and not any(row.get(k) for k in (
            "turns", "tracking", "inset", "repair_lines", "ink_end", "lighting",
            "depth_x", "depth_y", "type_band", "print_finish",
        ))
        and row.get("opacity", 100) == 100
        and (re.fullmatch(r"[A-Za-z0-9]{2,16}[!?]?", row["source"]) or japanese_label(row["source"]))
        and re.fullmatch(_said_display_copy['latin.trace_label_1'], row["target"])
        and len(row["target"]) <= 24
    )


def _paths(mask, sigma=0.48, *, fine=False):
    """Trace polygons with holes, then paint their silhouettes on a blank plane."""
    import cv2 as cv
    import numpy as np

    # Sample the boundary at subpixel resolution; use fewer vertices on long edges.
    plane = cv.resize(mask.astype("float32"), None, fx=3, fy=3, interpolation=cv.INTER_CUBIC)
    # Keep the older transfer path bit-stable for reopened projects. Finer
    # polygons are only a candidate, tested against the same source crop.
    threshold, epsilon = (.56, .62) if fine else (.5, 1.35)
    contours = cv.findContours((plane >= threshold).astype("uint8"), cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]
    check(0 < len(contours) <= 96)
    paths = [cv.approxPolyDP(c, epsilon, True) for c in contours if cv.contourArea(c) >= 18]
    check(paths and sum(map(len, paths)) < 3200)
    layer = np.zeros(plane.shape, np.uint8)
    cv.drawContours(layer, paths, -1, 255, cv.FILLED)
    layer = cv.resize(layer, (mask.shape[1],mask.shape[0]), interpolation=cv.INTER_AREA)
    return cv.GaussianBlur(layer, (5, 5), sigma)


def _cells(mask, word, hollow):
    """Cut at gaps or thin bridges. In hollow titles prefer enclosed character faces."""
    import cv2 as cv
    import numpy as np

    x, y, w, h = cv.boundingRect(mask)
    check(w >= 5 * len(word) and h >= 12)
    projection = mask.sum(axis=0)
    if hollow:
        stats = cv.connectedComponentsWithStats(1 - mask)[2][1:]
        boxes = sorted((int(i), int(a)) for i, j, a, b, size in stats
                       if i > 0 and b >= 0.6 * h and size >= 0.035 * h * h)
        check(len(boxes) == len(word))
        cuts = [(i + a + k) // 2 for (i, a), (k, _) in zip(boxes, boxes[1:])]
    else:
        # Keep punctuation together with its dot. Require a clear valley per letter.
        weights = [0.41 if c in "ilI!1" else 1.24 if c in "MWmw" else 1 for c in word]
        unit = w / sum(weights)
        cuts = []
        for expected in x + unit * np.cumsum(weights[:-1]):
            lo = max((cuts[-1] if cuts else x) + 3, round(expected - unit * 0.38))
            hi = min(x + w - 3, round(expected + unit * 0.38))
            check(hi >= lo)
            i = min(range(lo, hi + 1), key=lambda k: projection[k] + abs(k - expected) * 0.18)
            check(projection[i] <= 0.21 * h)
            cuts.append(i)
    bounds = [x, *cuts, x + w]
    cells = []
    for lo, hi in zip(bounds, bounds[1:]):
        check(hi > lo)
        a, b, c, d = cv.boundingRect(mask[:, lo:hi])
        check(c >= 3 and d >= 0.44 * h)
        cells.append((lo + a, b, c, d))
    return cells


def _layout(face, cells, row, rounded):
    import cv2 as cv
    import numpy as np
    from PIL import Image
    from said.print_studio import _face
    from .print_lettering import lines_mask

    src, dst = row["source"], row["target"]
    glyphs = []
    same = len(src) == len(dst) and " " not in dst
    top = min(b for a, b, w, h in cells)
    bottom = max(b + h for a, b, w, h in cells)
    height = bottom - top
    lower = [h for c, (_, _, _, h) in zip(src, cells) if c in "aceimnorsuvwxy"]
    xheight = int(np.median(lower)) if lower else round(height * .74)
    typical = np.median([w for _, _, w, _ in cells])
    hollow = row.get("hollow", False)
    for i, letter in enumerate(dst):
        if letter == " ":
            glyphs.append((None, typical * .72, 0))
            continue
        if letter in src:
            j = min((k for k, s in enumerate(src) if s == letter), key=lambda k: abs(i-k))
            x, y, w, h = cells[j]
            tile = face[y:y+h, x:x+w]
            glyphs.append((tile, w, y))
            continue
        family = "comic-bold" if rounded else row.get("font", "auto")
        glyph = lines_mask(letter, _face(dict(row, target=letter, font=family)))
        glyph = glyph.crop(glyph.getbbox())
        h = xheight if letter in "acegmnorsuvwxz" else height
        ratio = glyph.width / glyph.height
        w = round(np.clip(h * ratio, typical * .28, typical * (1.05 if hollow else 1.25)))
        if hollow:
            # Stroke after fitting to retain open counters even in a condensed title.
            tile = np.asarray(glyph)
        else:
            tile = np.asarray(glyph.resize((w, h), Image.Resampling.LANCZOS))
        glyphs.append((tile, w, bottom - h))
    canvas = np.zeros_like(face)
    if same:
        slots = [(a, w) for a, _, w, _ in cells]
        # Fit each run of substitutions between the two preserved neighbours.
        # Stretch a narrow i by its natural advance, never to the full old slot.
        fixed = [-1] + [i for i in range(len(src)) if src[i] == dst[i]] + [len(src)]
        for a, b in zip(fixed, fixed[1:]):
            if b <= a + 1:
                continue
            left = cells[a+1][0]
            right = cells[b-1][0] + cells[b-1][2]
            gap = max(2, round(height * .07))
            widths = [v for _, v, _ in glyphs[a+1:b]]
            scale = min(1.22, (right-left-gap*(len(widths)-1)) / sum(widths))
            pos = left + (right-left-scale*sum(widths)-gap*(len(widths)-1))/2
            for i, size in enumerate(widths, a+1):
                slots[i] = round(pos), round(size*scale)
                pos += size*scale+gap
    else:
        left, _, width, _ = cv.boundingRect((face > 127).astype("uint8"))
        gap = max(1, round(width * .09 / len(dst)))
        scale = (width - (len(dst)-1)*gap) / sum(w for _, w, _ in glyphs)
        slots = []
        pos = float(left)
        for _, w, _ in glyphs:
            slots.append((round(pos), round(pos + scale*w) - round(pos)))
            pos += scale*w + gap
    for i, ((tile, _, y), (x, w)) in enumerate(zip(glyphs, slots, strict=True)):
        if tile is None:
            continue
        letter = dst[i]
        check(w >= 4)
        if hollow and letter not in src:
            glyph = cv.resize(tile, (w, height), interpolation=cv.INTER_AREA)
            thickness = max(1, min(3, row.get("stroke", 2)))
            glyph = cv.dilate(glyph, np.ones((3, 4), np.uint8))
            tile = cv.subtract(glyph, cv.erode(glyph, np.ones((3, 3), np.uint8),
                               iterations=thickness, borderType=cv.BORDER_CONSTANT, borderValue=0))
        elif tile.shape[1] != w:
            tile = cv.resize(tile, (w, tile.shape[0]), interpolation=cv.INTER_AREA)
        check(int((tile > 100).sum()) >= 5)
        canvas[y:y+len(tile), x:x+w] = tile
    return canvas


def derive(crop, row, *, fine=False):
    """Return a source proof made of flat ink layers and a deterministic target plan."""
    import cv2 as cv
    import numpy as np
    from PIL import Image
    from .print_analysis import _measurement, _png, _rgb
    from .print_changes import _outlined_cells, outlined_layers

    check(eligible(row) and crop.size == (row["w"], row["h"]))
    fine = fine or row.get("trace") == "contour-2"
    local = dict(row, x=0, y=0)
    facts, mask, _ = _measurement(_png(crop.convert("RGBA")), local, match_source=False)
    check(not facts["uncertain"] and 0.03 < mask.mean() < 0.58)
    rgb = np.asarray(crop.convert("RGB"))
    check(crop.convert("RGBA").getextrema()[3] == (255,255))
    if japanese_label(row["source"]):
        return _label(rgb, mask, row, facts)
    outline = facts["style"].get("stroke") and not row.get("hollow")
    if outline:
        _, cells, _, _ = _outlined_cells(rgb, row["source"])
        light = np.any(cells, axis=0)
        check(row.get("background") == "restore")
        selection = {k: row[k] for k in ("x", "y", "w", "h", "flow", "source", "target", "font", "ink", "paper", "background") if k in row}
        selection.update(inset="outline-2", ink="#ffffff")
        # Validate separability, paper and the protected original letters.
        outlined_layers(crop.convert("RGBA"), selection)
        layers = [("Outline", "#000000", Image.fromarray(_paths(mask, .64 if fine else .72, fine=fine))),
                  ("Ink", "#ffffff", Image.fromarray(_paths(light, .66 if fine else .74, fine=fine)))]
        return layers, selection, None
    cells = _cells(mask, row["source"], bool(row.get("hollow")))
    tone = np.median(rgb[mask > 0], axis=0)
    check(np.median(abs(rgb[mask > 0] - tone).max(axis=1)) <= 20)
    color = _rgb(tone.astype("uint8"))
    face = _paths(mask, .4 if fine and not row.get("hollow") else .48, fine=fine)
    # Detect a darker stroke inside a distinct coloured stroke. Two concentric
    # distance bands must be homogeneous; reject ordinary antialiasing.
    distance = cv.distanceTransform(mask, cv.DIST_L2, 5)
    radius = np.percentile(distance[mask > 0], 95)
    core = distance >= max(4, radius * .78)
    rim = (distance >= 1.4) & (distance < radius * .48)
    center = None
    if core.sum() >= 40 and rim.sum() >= 40:
        inner = np.median(rgb[core], axis=0)
        outer = np.median(rgb[rim], axis=0)
        if (np.max(outer - inner) > 32 and np.max(np.std(rgb[core], axis=0)) < 18
                and np.max(np.std(rgb[rim], axis=0)) < 18):
            center = _rgb(inner.astype("uint8"))
            color = _rgb(outer.astype("uint8"))

    def paint(alpha):
        if not center:
            return [("Ink", color, Image.fromarray(alpha))]
        depth = cv.distanceTransform((alpha >= 128).astype("uint8"), cv.DIST_L2, 5)
        strength = np.clip(depth - 0.68 * radius + .5, 0, 1)
        core_layer = cv.GaussianBlur((255 * strength).astype("uint8"), (3, 3), .6)
        return [("Outline", color, Image.fromarray(alpha)), ("Ink", center, Image.fromarray(core_layer))]

    layers = paint(face)
    painted = paint(_layout(face, cells, row, center is not None))
    return layers, dict(row, trace="contour-2" if fine else "contour-1", ink=color), painted
