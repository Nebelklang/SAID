"""Inverse-map lettering in a measured projective line frame, with separate repair and placement masks."""

import unicodedata

from .texture_ocr import unwarp


def _equal(left, right):
    def norm(s):
        return " ".join(unicodedata.normalize("NFC", s).split())

    return norm(left) == norm(right)


def _font(text, path):
    import cv2 as cv
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    face = ImageFont.truetype(str(path or "arial.ttf"), 96)
    box = face.getbbox(text)
    if not box or box[2] - box[0] > 32768 or box[3] - box[1] > 384:
        raise ValueError("Unsupported font bounds")
    mask = Image.new("L", (box[2] - box[0], box[3] - box[1]))
    ImageDraw.Draw(mask).text((-box[0], -box[1]), text, font=face, fill=255)
    x, y, w, h = cv.boundingRect(np.asarray(mask))
    if min(w, h) < 1:
        raise ValueError("No glyphs")
    return np.asarray(mask)[y : y + h, x : x + w]


def _mask(size, polygons):
    import cv2 as cv
    import numpy as np

    result = np.zeros(size, np.uint8)
    for poly in polygons:
        cv.fillPoly(result, [np.rint(poly).astype("i")], 1)
    return result.astype(bool)


_CHANNELS = {"red-blue": (0, 2), "green-blue": (1, 2), "red-green": (0, 1)}


def _glyphs(rgb, inside, v, h, contrast_mode=None):
    import cv2 as cv
    import numpy as np

    # Compute the contrast in colour space too (light-blue on blue can have little luma contrast).
    values = rgb[inside, :3].astype("f")
    if len(values) < 10:
        raise ValueError("Insufficient line support")
    background = np.median(values, axis=0)
    diff = np.linalg.norm(rgb[:, :, :3].astype("f") - background, axis=2)
    if contrast_mode:
        first, second = _CHANNELS[contrast_mode]
        delta = rgb[:, :, first].astype("f") - rgb[:, :, second]
        base = np.percentile(delta[inside], 25)
        diff = np.maximum(0, delta - base)
        background = np.median(values[delta[inside] <= base], axis=0)
    sample = np.clip(diff[inside], 0, 255).astype("uint8")
    cut, _ = cv.threshold(sample, 0, 255, cv.THRESH_BINARY | cv.THRESH_OTSU)
    mask = (diff > max(12, cut)) & inside
    n, labels, stats, _ = cv.connectedComponentsWithStats(mask.astype("uint8"))
    selected = []
    for index in range(1, n):
        x, y, w0, h0, area = stats[index]
        if area < max(1, h * h * 0.003):
            continue
        rows = v[y : y + h0, x : x + w0][labels[y : y + h0, x : x + w0] == index]
        if np.max(rows) < 0.14 or np.min(rows) > 0.86:
            continue
        if np.ptp(rows) < 0.12 and area > h * 1.5:
            continue
        selected.append(index)
    core = np.isin(labels, selected)
    if not core.any() or core.sum() > 0.62 * inside.sum():
        raise ValueError("Ambiguous stroke segmentation")
    strong = core & (diff >= np.percentile(diff[core], 75)) if contrast_mode else core
    ink = np.median(rgb[strong, :3], axis=0)
    if np.linalg.norm(ink - background) < 16:
        raise ValueError("Insufficient ink contrast")
    return core, ink, background, diff


def _slant(core, u, v, w, h):
    import cv2 as cv
    import numpy as np

    # Estimate stem direction from the concentration of projected stroke edges.
    if h < 10:
        return 0.0, 0.0
    edge = core & (cv.erode(core.astype("uint8"), np.ones((3, 3), np.uint8)) == 0)
    estimates = []
    for start, end in ((0, 0.55), (0.45, 1)):
        part = edge & (u >= start) & (u < end)
        x = u[part] * w
        y = (v[part] - 0.5) * h
        if len(x) < 20:
            return 0.0, 0.0

        def score(k, x=x, y=y):
            z = x + k * y + h
            j = np.floor(z).astype(int)
            a = np.bincount(j, 1 - (z - j), minlength=w + 2 * h + 2) + np.bincount(
                j + 1, z - j, minlength=w + 2 * h + 2
            )
            return a @ a / (1 + k * k)

        estimates.append(float(max(np.linspace(-0.32, 0.32, 33), key=score)))
    return tuple(estimates)


def _repeated_marks(contrast, inside, forbid, h):
    """Only allow cover of small isolated repeated marks outside the original line."""
    import cv2 as cv
    import numpy as np

    n, labels, stats, _ = cv.connectedComponentsWithStats(contrast.astype("uint8"))
    candidates = []
    for i in range(1, n):
        x, y, w0, h0, area = stats[i]
        if not (
            max(3, 0.014 * h * h) <= area <= 0.15 * h * h
            and max(w0, h0) <= 0.48 * h
            and min(w0, h0) >= 0.6 * max(w0, h0)
            and area >= 0.4 * w0 * h0
        ):
            continue
        tile = np.s_[y : y + h0, x : x + w0]
        if inside[tile].any() or forbid[tile].any():
            continue
        candidates.append(i)
    return (
        np.isin(labels, candidates) if len(candidates) >= 3 else np.zeros_like(contrast)
    )


def _contrast_readings(reader, rgb, quad, size, bow, contrast, start=0.0, end=1.0):
    import cv2 as cv
    import numpy as np

    w, h = size
    if w > 512 or h > 64:
        raise ValueError("Contrast reading requires a small line")
    first, second = _CHANNELS[contrast]
    for scale in (2, 3):
        tile = unwarp(rgb, quad, (w * scale, h * scale), bow, start, end)
        delta = tile[:, :, first].astype("f") - tile[:, :, second]
        low, high = np.percentile(delta, [10, 95])
        if high - low < 8:
            yield "", 0.0
            continue
        gray = np.clip(255 - (delta - low) * 255 / (high - low), 0, 255).astype("uint8")
        yield reader.recognize(cv.cvtColor(gray, cv.COLOR_GRAY2RGB))


def _read_line(reader, rgb, quad, size, bow, contrast, start=0.0, end=1.0):
    if not contrast:
        return reader.recognize(unwarp(rgb, quad, size, bow, start, end))
    readings = list(_contrast_readings(reader, rgb, quad, size, bow, contrast, start, end))
    if not _equal(readings[0][0], readings[1][0]):
        return "", 0.0
    return readings[0][0], min(score for _, score in readings)


def _pixel_line(image, row, barrier, decor, reader):
    """Keep regular two-colour cell runs at their original pixel pitch."""
    import numpy as np

    q = np.asarray(row["quad"])
    x, y = np.rint(q.min(0)).astype(int)
    right, bottom = np.rint(q.max(0)).astype(int)
    if (row["bow"] or not np.allclose(q, [[x, y], [right, y], [right, bottom], [x, bottom]], atol=1e-4, rtol=0)
            or not 1 <= bottom - y <= 32 or not 1 <= right - x <= 1024
            or x < 0 or y < 0 or right > image.shape[1] or bottom > image.shape[0]):
        raise ValueError("Expected an upright pixel strip")
    sl = np.s_[y:bottom, x:right]
    strip = image[sl]
    if (strip[:, :, 3] != 255).any() or barrier[sl].any() or decor[sl].any():
        raise ValueError("Pixel strip crosses protected content")
    paper = strip[0, 0]
    mask = (strip != paper).any(axis=2)
    if not mask.any() or mask[0].any() or mask[-1].any() or mask[:, [0, -1]].any():
        raise ValueError("Missing pixel margins")
    ink = strip[mask][0]
    if not (strip[mask] == ink).all():
        raise ValueError("Expected exactly two colours")
    source, target = row["source"], row["target"]
    cols = np.flatnonzero(np.diff(np.r_[False, mask.any(axis=0), False])).reshape(-1, 2)
    if len(cols) < 2 or len(cols) != len(source) or any(c.isspace() for c in source + target):
        raise ValueError("Ambiguous pixel cells")
    width = int(cols[0, 1] - cols[0, 0])
    pitch = int(cols[1, 0] - cols[0, 0])
    if not (np.diff(cols[:, 0]) == pitch).all() or not (cols[:, 1] - cols[:, 0] == width).all():
        raise ValueError("Unequal pixel cells")
    top, end = np.flatnonzero(mask.any(axis=1))[[0, -1]]
    end += 1
    glyphs = {}
    for ch, (a, b) in zip(source, cols, strict=True):
        cell = mask[top:end, a:b]
        if not np.array_equal(glyphs.setdefault(ch, cell), cell):
            raise ValueError("Inconsistent original character")
    extra = row["pixel_glyphs"]
    if set(extra) != set(target) - set(source):
        raise ValueError("Supply only missing pixel characters")
    for ch, rows in extra.items():
        if (not isinstance(rows, list) or len(rows) != end - top
                or any(not isinstance(s, str) or len(s) != width or set(s) - {"#", "."} for s in rows)
                or not any("#" in s for s in rows)):
            raise ValueError("Invalid local pixel character")
        glyphs[ch] = np.array([[c == "#" for c in s] for s in rows])
    length = (len(target) - 1) * pitch + width
    left = int((cols[0, 0] + cols[-1, 1] - length) // 2)
    pad = max(1, width // 2)
    if min(left, cols[0, 0]) < pad or max(left + length, cols[-1, 1]) + pad > strip.shape[1]:
        raise ValueError("Insufficient pixel strip width")
    original, confidence = reader.recognize(strip[:, cols[0, 0]-pad:cols[-1, 1]+pad])
    row.update(verified_source=original, source_score=confidence)
    if not _equal(original, source) or confidence < 0.6:
        raise ValueError("Source reading uncertain")
    alpha = np.zeros(mask.shape, dtype=np.uint8)
    for index, ch in enumerate(target):
        a = left + index * pitch
        alpha[top:end, a:a+width] = glyphs[ch] * 255
    clean = strip.copy()
    clean[mask] = paper
    preview = clean.copy()
    preview[alpha > 0] = ink
    observed, score = reader.recognize(preview[:, left-pad:left+length+pad])
    row.update(observed=observed, read_score=score, repair_pixels=int(mask.sum()),
               text_pixels=int(np.count_nonzero(alpha)), cell_pitch=pitch)
    if not _equal(observed, target) or score < 0.6:
        raise ValueError("Rendered text could not be verified")
    return sl, mask, clean, alpha, ink[:3]


def _line(image, row, barrier, decor, reader, font):
    import cv2 as cv
    import numpy as np

    if "pixel_glyphs" in row:
        return _pixel_line(image, row, barrier, decor, reader)
    q = np.float32(row["quad"])
    bow = row["bow"]
    w, h = [
        round((np.linalg.norm(q[i] - q[0]) + np.linalg.norm(q[2] - q[j])) / 2)
        for i, j in [(1, 3), (3, 1)]
    ]
    if not (4 <= w <= 4096 and 3 <= h <= 1024) or not cv.isContourConvex(q):
        raise ValueError("Invalid line frame")
    contrast_mode = row.get("contrast")
    original, confidence = _read_line(reader, image, q, (w, h), bow, contrast_mode)
    row["verified_source"] = original
    row["source_score"] = confidence
    if not _equal(original, row["source"]) or confidence < 0.6:
        raise ValueError("Source reading uncertain")
    m = cv.getPerspectiveTransform(q, np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]))
    if not np.isfinite(m).all():
        raise ValueError("Invalid projection")
    # Bound computations to a local window, including available side space.
    lo = np.maximum(0, np.floor(q.min(0) - w - h).astype(int))
    hi = np.minimum(image.shape[1::-1], np.ceil(q.max(0) + w + h).astype(int))
    x0, y0 = lo
    x1, y1 = hi
    if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) > 6000000:
        raise ValueError("Oversized line window")
    sl = np.s_[y0:y1, x0:x1]
    source = image[sl]
    yy, xx = np.mgrid[y0:y1, x0:x1]

    def coords(x, y):
        u, v = cv.perspectiveTransform(np.dstack((x, y)).astype("f"), m).transpose(
            2, 0, 1
        )
        return u, v - 4 * bow * u * (1 - u)

    u, v = coords(xx, yy)
    inside = (u >= 0) & (u < 1) & (v >= 0) & (v < 1)
    forbid = barrier[sl] | (source[:, :, 3] != 255)
    core, ink, ground, diff = _glyphs(source, inside, v, h, contrast_mode)
    if (core & forbid).any():
        raise ValueError("Source intersects protected content")
    core &= ~decor[sl]
    if not core.any():
        raise ValueError("No editable strokes")
    strokes = core
    # On a flat key or panel the native colour is exact. On textured surfaces restrict
    # the repair to stroke support and a connected antialias fringe.
    flat = not contrast_mode and (
        np.percentile(diff[inside & ~core], 90) < 3 if (inside & ~core).any() else False
    )
    fringe = cv.dilate(core.astype("uint8"), np.ones((3, 3), np.uint8)) > 0
    projection = (
        (source[:, :, :3].astype("f") - ground)
        @ (ink - ground)
        / np.sum((ink - ground) ** 2)
    )
    support = (inside & (diff > 10)) if contrast_mode else (projection > 0.15)
    repair = core | (fringe & support & ~decor[sl] & ~forbid)
    clean = source.copy()
    if flat:
        # A recognition quad can cut through caps and descenders. Follow only
        # connected pixels on the background-to-ink ramp, including faint edges.
        ramp = (projection > 0) & (projection <= 1.05) & (diff > 0)
        for channel in range(3):
            estimate = ground[channel] + projection * (ink[channel] - ground[channel])
            ramp &= np.abs(source[:, :, channel] - estimate) <= 2
        _, labels = cv.connectedComponents((ramp | core).astype("uint8"))
        attached = np.isin(labels, np.unique(labels[core]))
        margin = max(2, 0.2 * h)
        envelope = (u >= -margin / w) & (u <= 1 + margin / w) & (v >= -margin / h) & (v <= 1 + margin / h)
        if (attached & (~envelope | forbid | decor[sl])).any():
            raise ValueError("Text extends into protected content or adjoining artwork")
        repair |= attached
        strokes = core | (attached & (projection >= 0.5))
        clean[repair, :3] = ground
    else:
        clean[repair, :3] = cv.inpaint(
            source[:, :, :3],
            repair.astype("uint8"),
            max(1, min(4, h // 6)),
            cv.INPAINT_NS,
        )[repair]
    remaining, score = _read_line(reader, clean, q - lo.astype("f"), (w, h), bow, None)
    if score >= 0.6 and _equal(remaining, original):
        raise ValueError("Original still readable after repair")
    if contrast_mode:
        readings = _contrast_readings(reader, clean, q - lo.astype("f"), (w, h), bow, contrast_mode)
        if any(score >= 0.6 and _equal(text, original) for text, score in readings):
            raise ValueError("Original still readable after repair")
    ink = np.rint(ink)
    glyph = _font(row["target"], font)
    original_glyph = _font(row["source"], font)
    natural = (glyph.shape[1] / glyph.shape[0]) / (
        original_glyph.shape[1] / original_glyph.shape[0]
    )
    # Do not project beyond the line if it would warp the baseline back on itself.
    room = list(row.get("space", [1, 1]))
    contrast = diff > max(25, 0.65 * np.linalg.norm(ink - ground))
    marks = decor[sl]
    if "space" not in row:
        marks = marks | _repeated_marks(contrast, inside, forbid, h)
    obstacles = contrast & ~marks
    inverse = np.linalg.inv(m)
    for i, sign in enumerate((-1, 1)):
        room[i] = min(room[i], 1 if abs(bow) < 0.06 else 0.25)
        for distance in range(1, 1 + int(w * room[i])):
            x = (distance / w) * sign + i
            y = np.linspace(0.1, 0.9, min(16, h), dtype="f")
            pts = cv.perspectiveTransform(
                np.float32([[[x, float(t + 4 * bow * x * (1 - x))] for t in y]]),
                inverse,
            )[0]
            ix, iy = np.rint(pts - lo).astype(int).T
            if (
                (
                    (ix < 0)
                    | (iy < 0)
                    | (ix >= source.shape[1])
                    | (iy >= source.shape[0])
                ).any()
                or forbid[iy, ix].any()
                or np.mean(obstacles[iy, ix]) > 0.25
            ):
                room[i] = (distance - 1) / w
                break
    row["room"] = [round(float(t), 4) for t in room]
    available = 1 + sum(room)
    width = min(max(0.35, natural), available)
    if width < 0.65 * natural:
        raise ValueError("Insufficient safe lettering space")
    center = float(np.clip(0.5, width / 2 - room[0], 1 + room[1] - width / 2))
    lower, upper = np.percentile(v[strokes], [1, 99])
    height = max(1 / h, upper - lower + 1 / h)
    mid = (lower + upper) / 2
    l, r = _slant(core, u, v, w, h)
    if "lean" in row:
        l = r = row["lean"]
    row["stem_offsets"] = [round(l, 3), round(r, 3)]
    # Supersample alpha only, not the underlying artwork.
    for factor in (1.0, 0.92, 1.08):
        extent = min(width * factor, available)
        left = float(np.clip(center - extent / 2, -room[0], 1 + room[1] - extent))
        mask = np.zeros(core.shape, np.float32)
        for dy in (-0.375, -0.125, 0.125, 0.375):
            for dx in (-0.375, -0.125, 0.125, 0.375):
                a, b = coords(xx + dx, yy + dy)
                lean = l + (r - l) * np.clip((a - 0.25) * 2, 0, 1)
                gx = (a - left + (b - mid) * lean * h / w) / extent
                gy = (b - mid) / height + 0.5
                mask += cv.remap(
                    glyph,
                    (gx * glyph.shape[1] - 0.5).astype("f"),
                    (gy * glyph.shape[0] - 0.5).astype("f"),
                    cv.INTER_LINEAR,
                ).astype("f")
        alpha = np.rint(mask / 16).astype("uint8")
        # A subpixel fringe can reach a high-contrast neighbour just outside
        # the OCR quad. Keep that artwork unchanged. A stroke still blocks.
        conflict = (alpha > 0) & ~inside & obstacles & ~repair
        if (
            not alpha.any()
            or ((alpha > 0) & forbid).any()
            or (conflict & (alpha >= 64)).any()
            or np.count_nonzero(conflict) > max(1, np.count_nonzero(alpha) // 200)
            or any(t.any() for t in (alpha[0], alpha[-1], alpha[:, 0], alpha[:, -1]))
        ):
            continue
        alpha[conflict] = 0
        dst = clean.copy()
        blend = alpha[:, :, None] / 255.0
        dst[:, :, :3] = np.rint(ink * blend + clean[:, :, :3] * (1 - blend))
        pad = min(0.12, h / w * 0.25)
        observed, score = _read_line(
            reader, dst, q - lo.astype("f"), (w, h), bow, contrast_mode, left - pad, left + extent + pad
        )
        row["observed"] = observed
        if _equal(observed, row["target"]) and score >= 0.6:
            row.update(
                covered_decoration_pixels=int(((alpha > 0) & marks).sum()),
                preserved_edge_pixels=int(conflict.sum()),
                read_score=score,
                extent=[round(float(left), 4), round(float(left + extent), 4)],
                repair_pixels=int(repair.sum()),
                text_pixels=int(np.count_nonzero(alpha)),
            )
            return sl, repair, clean, alpha, ink
    raise ValueError("Rendered text could not be verified")


def render(image, lines, regions, reader, font, *, lettering=None):
    import cv2 as cv
    import numpy as np

    size = image.shape[:2]
    protect = _mask(size, regions["protect"])
    decor = _mask(size, regions["decoration"])
    repair = np.zeros_like(image)
    text = np.zeros_like(image)
    occupied = np.zeros(size, bool)
    failed = False
    for row in lines:
        if not row["target"]:
            continue
        other = _mask(size, [r["quad"] for r in lines if r is not row])
        try:
            sl, area, clean, a, color = _line(
                image, row, protect | other | occupied, decor, reader, font
            )
        except (ValueError, cv.error) as error:
            row["review"] = (
                str(error)
                if isinstance(error, ValueError)
                else "Image operation failed"
            )
            failed = True
            continue
        repair[sl][area] = clean[area]
        text[sl][a > 0, :3] = color
        text[sl][:, :, 3] = np.maximum(text[sl][:, :, 3], a)
        if lettering is not None:
            lettering.add(row["target"], sl, a, text[sl])
        occupied[sl] |= area | (a > 0)
    if failed:
        return None
    return repair, text
