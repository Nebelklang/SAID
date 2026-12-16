"""Proof small edits to a printed title without re-typesetting unchanged letters."""
from said._display_copy import messages as _said_display_copy

import re
from base64 import b64encode
from itertools import pairwise

from said import print_studio as studio

from .print_analysis import _box, _png, _rgb, _ring_width
from .print_lettering import lines_mask
from .texture_lettering import _glyphs


def _outlined_cells(rgb, text):
    """Separate enclosed light faces even where their dark outlines touch."""
    import cv2 as cv
    import numpy as np

    gray = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
    _, labels, stats, _ = cv.connectedComponentsWithStats((gray > 132).astype(np.uint8))
    height, width = gray.shape
    cells = []
    for i, (x, y, w, h, area) in enumerate(stats):
        if not i or min(x, y) <= 0 or x + w >= width or y + h >= height or area < 32:
            continue
        if h < height * 0.045 or w < 4:
            continue
        region = labels[y : y + h, x : x + w] == i
        bright = rgb[y : y + h, x : x + w][region].min(axis=1) > 248
        if bright.mean() < 0.28:
            continue
        cells.append((x, labels == i))
        studio.check(len(cells) <= len(text) + 1)
    parts = [m for _, m in sorted(cells, key=lambda item: item[0])]
    if text.endswith("!") and len(parts) == len(text) + 1:
        bounds = [cv.boundingRect(m.astype(np.uint8)) for m in parts[-2:]]
        (x, y, w, h), (u, v, a, b) = bounds
        studio.check(min(x + w, u + a) > max(x, u) and (y + h <= v or v + b <= y))
        parts[-2:] = [parts[-2] | parts[-1]]
    studio.check(len(parts) == len(text))
    yy, xx = np.indices(gray.shape, dtype=np.float32)
    coords = [(yy[m], xx[m]) for m in parts]

    # Choose the shear that separates neighboring faces in reading order.
    def spacing(s):
        spans = [
            (float((x + s * y).min()), float((x + s * y).max())) for y, x in coords
        ]
        gaps = [b[0] - a[1] for a, b in pairwise(spans)]
        return min(gaps), -abs(s), s

    ranks = [spacing(i / 100) for i in range(-50, 51, 2)]
    gap = max(ranks)[0]
    slant = min((s for g, _, s in ranks if g >= 0.90 * gap), key=abs)
    studio.check(gap >= 2)

    def baseline(t):
        values = [float((y + t * x).max()) for y, x in coords]
        return float(np.ptp(values)), abs(t), t

    spread, _, slope = min(baseline(i / 100) for i in range(-80, 81))
    studio.check(spread < height * 0.1 and abs(slant * slope) < 0.45)
    return gray, parts, xx + slant * yy, yy + slope * xx


def _outline_radii(parts, dark):
    import cv2 as cv
    import numpy as np

    core = np.any(parts, axis=0)
    binary = core.astype("uint8")

    def score(rx, ry):
        kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE, (rx * 2 + 1, ry * 2 + 1))
        ring = (cv.dilate(binary, kernel) > 0) & ~core
        return float((ring & dark).sum() / max(1, (ring | dark).sum())), rx, ry

    best = max(score(i, i) for i in range(1, 17))
    for _ in range(2):
        best = max(score(i, best[2]) for i in range(1, 17))
        best = max(score(best[1], j) for j in range(1, 21))
    studio.check(best[0] >= 0.75)
    return best[1:]


def _inset_changes(source, target):
    if (
        re.fullmatch("[A-Z]{3,10}!?", source)
        and re.fullmatch("[A-Z]{3,10}!?", target)
        and source.endswith("!") == target.endswith("!")
    ):
        return _letter_changes(source.rstrip("!"), target.rstrip("!"), None)
    return []


def line_effects(row, reading):
    """Only offer partial readings with a verified exclusion. Never pick by score."""
    from said.text.print_translation import effect_options

    source = reading["source"]
    partial = reading.get("partial")
    words = [] if partial and not reading.get("guard") else effect_options(source)
    inset = []
    if (
        not partial
        and row["flow"] == "ltr"
        and row.get("shape", "rect") == "rect"
        and row.get("background", "solid") in ("solid", "plate", "restore")
        and not row.get("repair_lines")
        and not row.get("strokes")
        and row["w"] * row["h"] <= 250000
    ):
        inset = [word for word in words if _inset_changes(source, word)]
    return {"words": words, "inset": inset}


def _replacement_span(source,target):
    """Keep both ends and the punctuation anchored when a middle changes length."""
    if (len(source)==len(target) or source.endswith("!")!=target.endswith("!")
            or not all(re.fullmatch("[A-Z]{3,10}!?",s) for s in (source,target))):
        return None
    a,b = source.rstrip("!"),target.rstrip("!")
    start = 0
    while start < min(len(a),len(b))-1 and a[start]==b[start]:
        start += 1
    end = 0
    while end < min(len(a),len(b))-start-1 and a[-1-end]==b[-1-end]:
        end += 1
    left,right = len(a)-start-end,len(b)-start-end
    if not start or not end or max(left,right)>4 or max(left,right)>2*min(left,right):
        return None
    return start,len(a)-end,b[start:len(b)-end]


def outlined_layers(crop, row):
    """Repair only changed slots and reuse matching faces from this same line."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    source, target = row["source"], row["target"]
    studio.check(
        row["flow"] == "ltr"
        and row.get("background") in ("plate", "restore")
        and row.get("shape", "rect") == "rect"
    )
    changes = _inset_changes(source, target)
    span = _replacement_span(source,target)
    studio.check(
        (changes or span) and crop.width * crop.height <= 250000 and max(crop.size) <= 1600
    )
    studio.check(crop.getextrema()[3] == (255, 255))
    gray, parts, u, v = _outlined_cells(np.asarray(crop.convert("RGB")), source)
    rx, ry = _outline_radii(parts, gray <= 132)
    changed = set(range(span[0],span[1])) if span else {i for i, _, _ in changes}
    untouched = np.any([m for i, m in enumerate(parts) if i not in changed], axis=0)
    removed = np.any([parts[i] for i in changed], axis=0)

    def dilate(m, x, y):
        return cv.dilate(
            m.astype(np.uint8),
            cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * x + 1, 2 * y + 1)),
        )

    keep = dilate(untouched, rx, ry) > 0
    # Rebuild counters from the clean plate too. Otherwise the inner outline
    # of a closed character can leave faint isolated pixels inside its hole.
    silhouettes = np.zeros_like(gray)
    contours, _ = cv.findContours(
        removed.astype(np.uint8), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
    )
    cv.drawContours(silhouettes, contours, -1, 1, cv.FILLED)
    # Keep the original footprint when reopening earlier plate projects.
    margin = (4, 5) if row.get("inset") is True and not span else (6, 8)
    if span:
        # Split touching outlines by distance to their respective glyphs.
        # Keep ties and a one-pixel safety band on the retained side.
        margin = (7, 7)
        def distance(face):
            return cv.distanceTransform((~face).astype(np.uint8), cv.DIST_L2, 5)

        retained = distance(untouched)
        minimum = max(2, round(.6 * min(rx, ry)))
        keep = (retained <= minimum) | (
            (dilate(untouched, rx + 3, ry + 3) > 0)
            & (distance(removed) + 1 >= retained)
        )
    erase = (dilate(silhouettes, rx + margin[0], ry + margin[1]) > 0) & ~keep
    repair = None
    if row["background"] == "restore":
        from .print_lettering import repair_masked

        rgb = np.asarray(crop.convert("RGB"))
        hidden = (dilate(untouched | removed, rx + margin[0], ry + margin[1]) > 0) | (gray < 210)
        visible = rgb[~hidden]
        studio.check(len(visible) >= gray.size * 0.4)
        low, high = np.percentile(visible, [5, 95], axis=0)
        studio.check(low.min() >= 170 and (high - low).max() <= 50)
        # A broad gradient may be inferred. Refuse sharp texture and panel lines.
        local = cv.absdiff(gray, cv.GaussianBlur(gray, (5, 5), 1))
        studio.check(np.percentile(local[~hidden], 98) <= 6)
        studio.check(not np.any(erase[[0, -1]]) and not np.any(erase[:, [0, -1]]))
        repair = repair_masked(rgb, hidden, erase)
    ink = np.zeros_like(gray)
    slots = [(span[0],None,span[2])] if span else changes
    for i, _, letter in slots:
        cell = removed if span else parts[i]
        left, right = float(u[cell].min()), float(u[cell].max())
        top, bottom = float(v[cell].min()), float(v[cell].max())
        studio.check(min(right - left, bottom - top) > 10)
        if not span and letter in source:
            donor = parts[
                min(
                    (j for j, c in enumerate(source) if c == letter),
                    key=lambda j: abs(j - i),
                )
            ]
            dx = round(
                (left + right - float(u[donor].min()) - float(u[donor].max())) / 2
            )
            dy = bottom - float(v[donor].max())
            # Translate the existing face in image coordinates, aligned at the baseline.
            sy = float(v[0, 1] - v[0, 0])
            sx = float(u[1, 0] - u[0, 0])
            tx = (dx - sx * dy) / (1 - sx * sy)
            ty = dy - sy * tx
            alpha = np.where(dilate(donor, 1, 1) > 0, gray, 0).astype(np.uint8)
            face = cv.warpAffine(
                alpha, np.array([[1.0, 0, round(tx)], [0.0, 1.0, round(ty)]]), crop.size
            )
        else:
            layer = lines_mask(letter, studio._face({**row, "target": letter}))
            glyph = np.asarray(layer.crop(layer.getbbox()))
            pad = min(3, (right - left) * 0.05)
            face = cv.remap(
                glyph,
                (u - left - pad) * glyph.shape[1] / (right - left - 2 * pad),
                (v - top) * glyph.shape[0] / (bottom - top),
                cv.INTER_CUBIC,
            )
        studio.check(face.any() and not np.any((face > 100) & (ink > 100)))
        ink = np.maximum(ink, face)
    edge = cv.GaussianBlur(dilate(ink, rx, ry), (5, 5), 0.9)
    ink = cv.GaussianBlur(ink, (5, 5), 0.65)
    studio.check(
        not np.any((ink > 0) & keep)
        and not np.any((edge > 16) & untouched)
        and not edge[[0, -1]].any()
        and not edge[:, [0, -1]].any()
    )
    edge[keep] = 0
    ink[keep] = 0
    return (
        Image.fromarray(erase.astype(np.uint8) * 255),
        [
            ("Outline", "#000000", Image.fromarray(edge)),
            ("Ink", "#ffffff", Image.fromarray(ink)),
        ],
        repair,
    )


def compare_inset(doc, fetch, index, target, protect=None):
    """Offer one intact line with a verified partial replacement, never a new page."""
    page = doc["cursor"]
    rows = doc["edits"].get(str(page), [])
    studio.check(
        type(index) is int and 0 <= index < len(rows) and isinstance(target, str)
    )
    row = rows[index]
    result = {"choices": []}
    if (
        row.get("background", "solid") == "solid"
        and not row.get("repair_lines")
        and not row.get("strokes")
    ):
        row = {**row, "background": "restore"}
    original = row["source"]
    if (
        (row.get("background") == "plate" and str(page) not in doc.get("plates", {}))
        or row.get("shape", "rect") != "rect"
        or row.get("background") not in ("plate", "restore")
        or row["flow"] != "ltr"
        or protect
        or not original
        or not target
        or len(target) > 11
    ):
        return result
    raw = studio.original_page(doc, fetch, page)
    plate = None
    if row["background"] == "plate":
        plate = fetch(-1 - page)
        studio.check(studio.hash_bytes(plate) == doc["plates"][str(page)])
    from .print_analysis import _proof_area

    patch, _, clean = _proof_area(raw, row, plate)
    result["original"] = b64encode(patch).decode("ascii")
    for font in ("comic-italic", "comic-bold", "hand"):
        option = {
            k: row[k]
            for k in ("x", "y", "w", "h", "paper", "source", "flow", "background")
        }
        option.update(target=target, font=font, ink="#ffffff", inset="outline-2")
        for key in ("recognizer", "confidence"):
            if key in row:
                option[key] = row[key]
        try:
            proof = studio.render(patch, [dict(option, x=0, y=0)], plate=clean)
        except (ValueError, OSError):
            continue
        encoded = b64encode(proof).decode("ascii")
        if not any(choice["image"] == encoded for choice in result["choices"]):
            result["choices"].append(
                {"regions": [option], "font": font, "image": encoded}
            )
    return result


def _print_sample(crop):
    import numpy as np

    h, w = crop.height, crop.width
    vertical = np.broadcast_to(np.linspace(0, 1, h)[:, None], (h, w))
    return _glyphs(np.asarray(crop), np.ones((h, w), bool), vertical, h)


def _separate(crop, count):
    import cv2 as cv
    import numpy as np

    h, w = crop.height, crop.width
    core, ink, paper, delta = _print_sample(crop)
    contrast = np.linalg.norm(ink - paper)
    if (
        contrast < 55
        or core[0].any()
        or core[-1].any()
        or core[:, 0].any()
        or core[:, -1].any()
    ):
        return None
    # Require consistent gaps at several thresholds. Avoid cutting a ligature
    # or treating a single broad mark as two separate letters.
    runs = []
    for level in (0.6, 0.7, 0.8, 0.85):
        columns = (core & (delta > level * contrast)).sum(axis=0) >= max(
            1, round(h * 0.02)
        )
        edges = np.flatnonzero(np.diff(np.r_[0, columns, 0]))
        if len(edges) == count * 2:
            runs.append(edges)
    if len(runs) < 3 or np.ptp(runs, axis=0).max() > max(3, h * 0.045):
        return None
    edges = np.median(runs, axis=0).astype(int).reshape(-1, 2)
    if edges[0, 0] < 1 or edges[-1, 1] >= w:
        return None
    glyphs = []
    for a, b in edges:
        x, y, gw, gh = cv.boundingRect(core[:, a:b].astype("uint8"))
        if gh < h * 0.48 or gw < 2:
            return None
        glyphs.append((int(a) + x, y, gw, gh))
    if min(g[3] for g in glyphs) < max(g[3] for g in glyphs) * 0.76:
        return None

    return (
        glyphs,
        core,
        _rgb(ink.astype("uint8")),
        _rgb(paper.astype("uint8")),
        _flat(crop, core, paper),
    )


def _flat(crop, core, paper):
    import cv2 as cv
    import numpy as np

    # A perfectly uniform surround is sufficient for a flat repair even
    # when the letter itself occupies most of the small individual crop.
    surround = cv.dilate(core.astype("uint8"), np.ones((5, 5), np.uint8)) == 0
    return bool(surround.any() and np.all(np.asarray(crop)[surround] == paper))


def _faces(source, glyphs, core):
    """Compare corresponding source glyphs without assuming the original spacing."""
    import cv2 as cv
    import numpy as np

    def normalize(mask):
        return cv.resize(mask.astype("float32"), (40, 56), interpolation=cv.INTER_AREA)

    references = [normalize(core[y : y + h, x : x + w]) for x, y, w, h in glyphs]
    for name in studio.FONTS:
        if name in ("chinese", "japanese", "korean"):
            continue
        try:
            path = studio._face({"font": name, "target": source})
            samples = {}
            diff = []
            for char, reference in zip(source, references, strict=True):
                if char not in samples:
                    samples[char] = normalize(np.asarray(lines_mask(char, path)) > 100)
                distance = float(np.abs(samples[char] - reference).mean())
                if distance > 0.31:
                    break
                diff.append(distance)
            else:
                yield float(np.mean(diff)), name
        except (OSError, ValueError):
            continue


def _regions(row, changes, glyphs, ink, paper, name, core, flat):
    import cv2 as cv
    import numpy as np

    regions = []
    for index, letter, replacement in changes:
        x, y, w, h = glyphs[index]
        left = (
            0
            if not index
            else sum((glyphs[index - 1][0], glyphs[index - 1][2], x)) // 2
        )
        right = (
            row["w"]
            if index == len(glyphs) - 1
            else (x + w + glyphs[index + 1][0]) // 2
        )
        alpha = lines_mask(
            replacement, studio._face({"font": name, "target": replacement})
        )
        desired = w
        if flat and w < h * 0.35:
            # Only use free space up to the two neighbouring midpoints.
            natural = round(alpha.width * h / alpha.height)
            space = max(0, min(x - left, right - x - w) - 3)
            desired = max(w, min(natural, w + 2 * space))
        margin = 3 + (desired - w) // 2
        left = max(left, x - margin)
        right = min(right, x + w + margin)
        top = max(0, y - 4)
        bottom = min(row["h"], y + h + 4)
        if left >= x or right <= x + w:
            return []
        width = round(100 * desired * alpha.height / (h * alpha.width))
        if not 28 <= width <= 235:
            return []
        prior = _ring_width(core[y : y + h, x : x + w].astype("uint8"))[0]
        fitted = cv.resize(np.asarray(alpha), (desired, h))
        thickness = _ring_width((fitted > 110).astype("uint8"))[0]
        stroke = min(2, max(0, round((prior - thickness) / 2)))
        regions.append(
            {
                "x": left,
                "y": top,
                "w": right - left,
                "h": bottom - top,
                "flow": "ltr",
                "source": letter,
                "target": replacement,
                "background": "solid" if flat else "restore",
                "paper": paper,
                "ink": ink,
                "font": name,
                "stroke": stroke,
                "outline": ink,
                "width": max(35, min(200, width)),
                "scale": min(100, round(100 * h / (bottom - top - 2))),
            }
        )
    return regions


def _protected(source, target, protect):
    if protect is None:
        return False
    if not isinstance(protect, str) or not protect or protect not in source.split():
        return True
    return source.split().count(protect) != target.split().count(protect)


def _word_span(source, target, protect=None):
    # Keep a matching prefix and suffix intact. Never guess where to insert
    # a new word without an existing print area.
    if not all(
        re.fullmatch(_said_display_copy['german.cover_words_1'], text) and len(text) <= 40
        for text in (source, target)
    ):
        return None
    old, new = source.split(), target.split()
    first = 0
    while first < min(len(old), len(new)) and old[first] == new[first]:
        first += 1
    end = 0
    while end + first < min(len(old), len(new)) and old[-end - 1] == new[-end - 1]:
        end += 1
    if (
        not first + end
        or first + end == min(len(old), len(new))
        or set(old[first : len(old) - end]) & set(new[first : len(new) - end])
    ):
        return None
    if _protected(source, target, protect) or protect in old[first : len(old) - end]:
        return None
    return old, first, len(old) - end, " ".join(new[first : len(new) - end])


def _word_boxes(mask, projection, words):
    import numpy as np

    # Stable whitespace must separate all words. Ignore smaller gaps between
    # glyphs and require plausible widths for the supplied reading.
    h = mask.shape[0]
    samples = []
    for level in (0.46, 0.62, 0.75):
        occupied = (mask & (projection > level)).sum(axis=0) >= max(1, round(h * 0.026))
        edges = np.flatnonzero(np.diff(np.r_[0, occupied, 0])).reshape(-1, 2)
        if len(edges) < len(words):
            return None
        gaps = edges[1:, 0] - edges[:-1, 1]
        widest = np.argsort(gaps)[::-1]
        chosen = widest[: len(words) - 1]
        if gaps[chosen].min() < max(4, h * 0.15):
            return None
        if (
            len(gaps) >= len(words)
            and gaps[chosen].min() < 1.45 * gaps[widest[len(words) - 1]]
        ):
            return None
        boundaries = np.sort(chosen)
        starts = np.r_[edges[0, 0], edges[boundaries + 1, 0]]
        ends = np.r_[edges[boundaries, 1], edges[-1, 1]]
        samples.append(np.stack((starts, ends), axis=1))
    if np.ptp(samples, axis=0).max() > max(3, h * 0.08):
        return None
    boxes = np.median(samples, axis=0).astype(int)
    for (a, b), word in zip(boxes, words, strict=True):
        if not 0.11 * h <= (b - a) / len(word) <= 1.4 * h:
            return None
    return boxes.tolist()


def _word_options(crop, span):
    import cv2 as cv
    import numpy as np

    from .print_lettering import inks

    old, first, end, target = span
    source = " ".join(old[first:end])
    rgb = np.asarray(crop)
    h, w = rgb.shape[:2]
    core, ink, paper, _ = _print_sample(crop)
    direction = ink - paper
    energy = float(direction @ direction)
    if energy < 55**2:
        return []
    projection = (rgb.astype("float32") - paper) @ direction / energy
    boxes = _word_boxes(core, projection, old)
    if not boxes:
        return []
    a, b = boxes[first][0], boxes[end - 1][1]
    left = max(0, a - 4)
    right = min(w, b + 4)
    if (first and left <= boxes[first - 1][1]) or (
        end < len(old) and right >= boxes[end][0]
    ):
        return []
    marks = (core[:, left:right] & (projection[:, left:right] > 0.52)).astype("uint8")
    x, y, gw, gh = cv.boundingRect(marks)
    if x == 0 or x + gw >= right - left or gh < h * 0.48 or y == 0 or y + gh >= h:
        return []
    top = max(0, y - 3)
    bottom = min(h, y + gh + 3)
    filled = np.zeros_like(marks)
    cv.drawContours(
        filled,
        cv.findContours(marks, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0],
        -1,
        1,
        -1,
    )
    weight, _ = _ring_width(marks)
    hollow = bool(filled.sum() > 1.75 * marks.sum() and weight < gh * 0.10)
    stroke = min(8, max(1, round(weight * 0.75))) if hollow else 0
    if min(gw, gh) < 8 or min(gw, gh) <= 2 * stroke:
        return []
    color = _rgb(np.asarray(ink, dtype="uint8"))
    item = {
        "source": source,
        "target": target,
        "flow": "ltr",
        "x": left,
        "y": top,
        "w": right - left,
        "h": bottom - top,
        "paper": _rgb(np.asarray(paper, dtype="uint8")),
        "ink": color,
        "background": "solid" if _flat(crop, core, paper) else "restore",
        "stroke": stroke,
        "hollow": hollow,
    }
    reference = marks[top:bottom]
    smooth = cv.GaussianBlur(reference.astype("float32"), (7, 7), 1.5)
    ranked = []
    for name in studio.FONTS:
        if name in ("chinese", "japanese", "korean"):
            continue
        try:
            path = studio._face({"font": name, "target": source + target})

            def setting(alpha):
                return round(
                    100
                    * (gw - 2 * stroke)
                    * alpha.height
                    / ((gh - 2 * stroke) * alpha.width)
                )

            letters = lines_mask(source, path)
            width = setting(letters)
            new_width = setting(lines_mask(target, path))
            if not (35 <= new_width <= 170 and 35 <= width <= 200):
                continue
            local = dict(item, font=name, width=width)
            glyph = next(
                layer for kind, _, layer in inks(letters, local, 1) if kind == "Ink"
            )
            plane = np.zeros_like(reference)
            u, v = (item["w"] - glyph.width) // 2, (item["h"] - glyph.height) // 2
            plane[v : v + glyph.height, u : u + glyph.width] = np.asarray(glyph) > 100
            # Soft overlap tolerates small irregularities in printed outlines.
            probe = cv.GaussianBlur(plane.astype("float32"), (7, 7), 1.5)
            score = float(
                2 * np.minimum(smooth, probe).sum() / max(1, smooth.sum() + probe.sum())
            )
            if score >= 0.43:
                ranked.append((score, name, [dict(local, width=new_width)]))
        except (ValueError, OSError):
            continue
    return [(name, parts) for _, name, parts in sorted(ranked, reverse=True)]


def _letter_changes(original, target, protect):
    if (
        len(target) != len(original)
        or not all(re.fullmatch("[A-Z0-9 ]{3,40}", t) for t in (original, target))
        or any((a == " ") != (b == " ") for a, b in zip(original, target, strict=True))
    ):
        return []
    letters = original.replace(" ", "")
    changes = [
        (i, a, b)
        for i, (a, b) in enumerate(zip(letters, target.replace(" ", ""), strict=True))
        if a != b
    ]
    if _protected(original, target, protect) or (
        protect
        and any(
            a == protect and b != a
            for a, b in zip(original.split(), target.split(), strict=True)
        )
    ):
        return []
    return changes if 1 <= len(changes) <= min(4, len(letters) // 2) else []


def title_mode(original, target, protect=None):
    """Offer the smallest supported edit before attempting any pixel analysis."""
    if _letter_changes(original, target, protect):
        return "letters"
    if _word_span(original, target, protect):
        return "words"
    return None


def _letter_options(crop, row, original, target, rows, protect):
    changes = _letter_changes(original, target, protect)
    if not changes or len(rows) + len(changes) > 81:
        return []
    letters = original.replace(" ", "")
    try:
        split = _separate(crop, len(letters))
    except ValueError:
        return []
    if not split:
        return []
    glyphs, core, ink, paper, flat = split
    options = []
    ranking = sorted(_faces(letters, glyphs, core))
    for score, name in ranking:
        if score > min(0.23, ranking[0][0] + 0.09):
            break
        try:
            regions = _regions(row, changes, glyphs, ink, paper, name, core, flat)
            if not regions:
                continue
            options.append((name, regions))
        except (OSError, ValueError):
            continue
    return options


def compare_letters(doc, fetch, index, target, *, words=False, protect=None):
    """Return small independent manual regions and a proof from the export renderer."""
    page = doc["cursor"]
    rows = doc["edits"].get(str(page), [])
    studio.check(doc["pages"] and type(index) is int and 0 <= index < len(rows))
    row = rows[index]
    box = _box(row)
    result = {"choices": []}
    original = row["source"]
    if (
        row["flow"] != "ltr"
        or row.get("shape", "rect") != "rect"
        or row.get("strokes")
        or row.get("repair_lines")
        or not isinstance(target, str)
    ):
        return result
    with studio.picture(studio.original_page(doc, fetch, page)) as im:
        if box[2] > im.width or box[3] > im.height:
            return result
        page_size = im.size
        crop = im.crop(box).convert("RGBA")
    if crop.getextrema()[3] != (255, 255):
        return result
    rgb = crop.convert("RGB")
    if words:
        span = _word_span(original, target, protect)
        if not span:
            return result
        try:
            options = _word_options(rgb, span)
        except ValueError:
            return result
    else:
        options = _letter_options(rgb, row, original, target, rows, protect)
    raw = _png(crop)
    result["original"] = b64encode(raw).decode("ascii")
    for name, regions in options:
        try:
            image = studio.render(raw, regions)
            absolute = [
                dict(r, x=r["x"] + row["x"], y=r["y"] + row["y"]) for r in regions
            ]
            if result["choices"] and [_box(r) for r in absolute] != [
                _box(r) for r in result["choices"][0]["regions"]
            ]:
                continue
            updated = rows[:index] + absolute + rows[index + 1 :]
            studio.validate({**doc, "edits": {**doc["edits"], str(page): updated}})
            if not result["choices"] and any(
                studio.overlap_index(
                    page_size,
                    updated,
                    index + i,
                    {k: r[k] for k in ("x", "y", "w", "h")},
                )
                is not None
                for i, r in enumerate(absolute)
            ):
                return result
            result["choices"].append(
                {
                    "font": name,
                    "regions": absolute,
                    "image": b64encode(image).decode("ascii"),
                }
            )
            if len(result["choices"]) == 3:
                break
        except (ValueError, OSError):
            continue
    return result
