"""Local measurements and optional, explicitly supplied texture OCR/layout adapters."""
from said._display_copy import messages as _said_display_copy

import itertools
from math import atan2, degrees

from said.print_studio import check, picture


def _match_style(text, mask, style, *, alternatives=None):
    """Fit the known source lettering using the same installed faces and warp as export."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    from said.print_studio import _face

    from .print_lettering import lines_mask, warp

    if (
        not text
        or len(text) > 28
        or any(ord(c) > 0x024F and c not in "…„“”‚‘’–«»" for c in text)
        or not text.isprintable()
        or not text.strip()
    ):
        return None
    x, y, w, h = cv.boundingRect(mask)
    if min(w, h) < 10 or cv.countNonZero(mask) >= 0.95 * w * h:
        # A solid block can score like a heavy font after downsampling.
        return None

    def normalized(data):
        return cv.resize(data.astype("float32"), (120, 72), interpolation=cv.INTER_AREA)

    target = normalized(mask[y : y + h, x : x + w])
    best = None
    faces = {}
    radius = style.get("stroke", 0)
    angle = style["angle"]

    def score(name, width, skew, rotation, taper, bow):
        nonlocal best
        values = {
            "font": name,
            "width": width,
            "skew": skew,
            "angle": rotation,
            "taper": taper,
            "bow": bow,
        }
        alpha = warp(faces[name].copy(), values)
        if alpha.width < 2 or alpha.height < 2:
            return
        scale = min((w - 2 * radius) / alpha.width, (h - 2 * radius) / alpha.height)
        if scale <= 0:
            return
        sample = np.array(alpha) > 100
        if radius:
            k = min(16, max(1, round(radius / scale)))
            # Compare the visible dark ring, excluding the light glyph core.
            core = np.pad(sample.astype("uint8"), k)
            sample = (
                cv.dilate(
                    core,
                    cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)),
                )
                - core
            )
        matched = normalized(sample)
        overlap = (
            2 * np.minimum(target, matched).sum() / max(1, target.sum() + matched.sum())
        )
        aspect = min(
            alpha.width * scale / (w - 2 * radius),
            alpha.height * scale / (h - 2 * radius),
        )
        similarity = float(overlap) * 0.76 + aspect * 0.24
        if alternatives is not None and similarity > alternatives.get(name, (0,))[0]:
            alternatives[name] = (similarity, values)
        if best is None or similarity > best[0]:
            best = (similarity, values)

    for name in (
        "comic",
        "comic-bold",
        "comic-italic",
        "shout",
        "hand",
        "sans",
        "bold",
        "italic",
    ):
        try:
            alpha = lines_mask(text, _face({"font": name, "target": text}))
        except (OSError, ValueError):
            continue
        alpha.thumbnail((360, 92), Image.Resampling.LANCZOS)
        faces[name] = alpha
        for width in (50, 75, 100, 130):
            for skew in (-20, 0, 20, 40, 60):
                score(name, width, skew, angle, style.get("taper", 0), 0)
    if best is None:
        return None
    for field, choices in (
        ("taper", (-30, -15, 0, 15, 30)),
        ("angle", range(angle - 6, angle + 7, 2)),
        ("width", range(max(35, best[1]["width"] - 15), best[1]["width"] + 16, 5)),
        ("skew", range(-30, 61, 5)),
        ("bow", range(-20, 21, 5)),
    ):
        for value in choices:
            option = {**best[1], field: value}
            score(
                option["font"],
                option["width"],
                option["skew"],
                option["angle"],
                option["taper"],
                option["bow"],
            )
    if radius and best[0] >= 0.55 and max(mask.shape) <= 1200:
        # Refine outlined words against the region as it will actually be
        # painted, including the fixed-width border and the centered margins.
        from .print_lettering import inks

        goal = normalized(mask)
        initial = best[1]
        scale = round(max(w / mask.shape[1], h / mask.shape[0]) * 100)
        candidate = {**initial, "scale": max(20, min(100, scale))}
        quality = -1

        def refine(changes):
            nonlocal quality, candidate
            trial = {**candidate, **changes}
            row = {
                **trial,
                "stroke": radius,
                "ink": "#ffffff",
                "w": mask.shape[1],
                "h": mask.shape[0],
            }
            try:
                outline, core = inks(faces[trial["font"]].copy(), row, 1)
            except ValueError:
                return
            patch = Image.new("L", (row["w"], row["h"]))
            for layer, color in ((outline[2], 255), (core[2], 0)):
                patch.paste(
                    color,
                    (
                        (patch.width - layer.width) // 2,
                        (patch.height - layer.height) // 2,
                    ),
                    layer,
                )
            proposal = normalized(np.asarray(patch)) / 255
            score = (
                2
                * np.minimum(proposal, goal).sum()
                / max(1, proposal.sum() + goal.sum())
            )
            if score > quality:
                quality = score
                candidate = trial

        for field, delta, low, high in (
            ("scale", 2, 20, 100),
            ("angle", 2, -90, 90),
            ("width", 5, 35, 200),
            ("taper", 5, -60, 60),
            ("skew", 5, -60, 60),
            ("bow", 3, -60, 60),
            ("angle", 1, -90, 90),
            ("scale", 1, 20, 100),
        ):
            center = candidate[field]
            for i in (0, -1, 1, -2, 2, -3, 3):
                value = center + delta * i
                if low <= value <= high:
                    refine({field: value})
        if quality >= 0.50:
            style.update(candidate)
            return round(float(quality), 3)
    if best[0] >= 0.60:
        style.update(best[1])
        style["scale"] = max(
            20, min(100, round(max(w / mask.shape[1], h / mask.shape[0]) * 100))
        )
    return round(best[0], 3)


def _baseline(xx, yy, initial):
    """Estimate a common tilt only when both edges of a wide ink run agree."""
    import numpy as np

    span = np.ptp(xx)
    if span < max(40, 1.8 * np.ptp(yy)):
        return initial
    strips = []
    for i in range(10):
        strip = yy[
            ((xx - xx.min()) * 10 >= span * i) & ((xx - xx.min()) * 10 < span * (i + 1))
        ]
        if len(strip) >= 12:
            strips.append((i, np.percentile(strip, 3), np.percentile(strip, 97)))
    if len(strips) < 8:
        return initial
    indices, upper, lower = np.asarray(strips).T
    # Pairwise medians suppress short punctuation or an isolated descender.
    a, b = np.triu_indices(len(indices), k=2)
    slopes = [
        np.median((side[b] - side[a]) / (indices[b] - indices[a]))
        for side in (upper, lower)
    ]
    if abs(slopes[0] - slopes[1]) * 10 > span * 0.055:
        return initial
    tilt = round(-degrees(atan2(float(np.mean(slopes)) * 10, span)))
    if abs(tilt) < 3 or abs(tilt - initial) > 15:
        return initial
    return tilt


def _rgb(value):
    return "#" + bytes(value).hex()


def sample_color(page, row, point):
    """Sample native, opaque source pixels within the selected rectangle."""
    import numpy as np

    x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
    check(
        all(type(n) is int for n in (x, y, w, h))
        and min(x, y) >= 0
        and min(w, h) >= 4
        and x + w <= page.width
        and y + h <= page.height
    )
    check(
        isinstance(point, list)
        and len(point) == 2
        and all(type(n) is int for n in point)
    )
    u, v = point
    check(0 <= u < w and 0 <= v < h)
    choices = []
    for radius in (0, 1, 3):
        box = (
            x + max(u - radius, 0),
            y + max(v - radius, 0),
            x + min(w, u + radius + 1),
            y + min(h, v + radius + 1),
        )
        rgba = np.asarray(page.crop(box).convert("RGBA"))
        colors = rgba[rgba[:, :, 3] == 255, :3]
        if not len(colors):
            continue
        median = np.median(colors, axis=0).astype("uint8")
        choices.append(
            {
                "side": radius * 2 + 1,
                "color": _rgb(median),
                "count": len(colors),
                "mixed": bool(np.ptp(colors, axis=0).max() > 48),
            }
        )
    return {"x": x + u, "y": y + v, "samples": choices}


def _ring_width(mask):
    """Estimate the width of a thin ring including its inner boundaries."""
    import cv2 as cv

    boundaries = cv.findContours(mask, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]
    perimeter = sum(cv.arcLength(c, True) for c in boundaries)
    return 2 * int(mask.sum()) / max(1, perimeter), boundaries


def _profile_delta(reference, candidate):
    """Compare upper and lower ink boundaries in the same baseline coordinates."""
    from statistics import median

    if not reference or not candidate or len(reference) != 5 or len(candidate) != 5:
        return None
    for bands in (reference, candidate):
        heights = [bottom - top + 1 for top, bottom in bands]
        if median(heights) < 8 or min(heights) < median(heights) / 4:
            return None
    upper = [float(b[0] - a[0]) for a, b in zip(reference, candidate, strict=True)]
    lower = [float(b[1] - a[1]) for a, b in zip(reference, candidate, strict=True)]
    middle = [(x + y) / 2 for x, y in zip(upper, lower, strict=True)]
    # A shift and a linear slope cancel out in this centre-to-chord comparison.
    bow = middle[2] - (middle[0] + middle[-1]) / 2
    offsets = [abs(v) for v in upper + lower]
    return {
        "top": round(median(upper), 1),
        "bottom": round(median(lower), 1),
        "rise": round(middle[-1] - middle[0], 1),
        "bow": round(bow, 1),
        "mean": round(sum(offsets) / len(offsets), 2),
        "peak": round(max(offsets), 1),
    }


def _outline_tolerance(reference_width):
    return max(1.3, reference_width * 0.16)


def _prefer_profile(items, reference_width, letter_count):
    """Break close spacing ties only with complete, directly comparable evidence."""
    if len(items) < 2 or not all(item.get("profile") for item in items):
        return items[0] if items else None
    current = items[0]
    error = abs(current["measured"] - reference_width)
    groups = min(current["separated"], letter_count)
    if error > _outline_tolerance(reference_width):
        return current
    better = [
        item
        for item in items[1:]
        if min(item["separated"], letter_count) >= groups
        and abs(item["measured"] - reference_width) <= min(
            error + 0.25, _outline_tolerance(reference_width)
        )
        and item["profile"]["mean"] + 1 <= current["profile"]["mean"]
        and item["profile"]["peak"] <= current["profile"]["peak"]
        and all(
            abs(item["profile"][key]) <= abs(current["profile"][key]) + 0.5
            for key in ("rise", "bow")
        )
    ]
    return min(better, key=lambda x: x["profile"]["mean"], default=current)


def _outline_color_delta(reference, proof):
    """Report channel changes, without claiming perceptual color equivalence."""
    if reference is None or proof is None:
        return None
    red, green, blue = (int(b) - int(a) for a, b in zip(reference, proof, strict=True))
    return {
        "rgb": [red, green, blue],
        "luma": round((299 * red + 587 * green + 114 * blue) / 1000),
    }


def compare_outline(raw, row, plate=None, *, fit_spacing=False):
    """Compare native contour measurements on isolated, fully rendered lettering."""
    from base64 import b64encode

    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    from said.print_studio import render

    _box(row)
    check(
        row["target"].strip()
        and len(row["target"]) <= 48
        and not row.get("depth_x")
        and not row.get("depth_y")
        and not row.get("hollow")
    )
    check(type(fit_spacing) is bool)
    if fit_spacing:
        from .print_lettering import turn_word

        check(row["flow"] == "ltr")
        letter_count = len(turn_word(row["target"]))
    facts, mask, patch = _measurement(raw, row, plate, match_source=False)
    check("stroke" in facts["style"])
    reference, _ = _ring_width(mask)
    bands = None
    if (
        not facts["uncertain"]
        and row.get("flow") == "ltr"
        and "\n" not in row["target"]
        and "\n" not in row.get("source", "")
    ):
        bands = _profile_bands(mask, row)
    def core_color(image, outline):
        # Exclude the antialiased boundary and the paper inside each letter.
        core = cv.erode(
            outline, np.ones((3, 3), np.uint8), borderType=cv.BORDER_CONSTANT,
            borderValue=0,
        )
        if np.count_nonzero(core) < 24:
            return None
        pixels = np.asarray(image.convert("RGBA"))[core > 0]
        if np.any(pixels[:, 3] != 255):
            return None
        return np.rint(np.median(pixels[:, :3], axis=0)).astype(int).tolist()

    original_color = None if facts["uncertain"] else core_color(patch, mask)
    source, local, clean = _proof_inputs(patch, row, plate, raw)
    ink = np.asarray(ImageColor.getrgb(row["ink"]), np.float32)
    direction = (
        np.asarray(ImageColor.getrgb(row.get("outline", "#000000")), np.float32) - ink
    )
    norm = float(direction @ direction)
    check(norm >= 64**2)
    current = row.get("stroke", 0)
    center = facts["style"]["stroke"]
    result = {
        "original": b64encode(source).decode("ascii"),
        "reference_width": round(reference, 2),
        "uncertain": facts["uncertain"],
        "choices": [],
    }
    seen = set()
    spacing = row.get("tracking", 0)
    if fit_spacing:
        # Use the filled silhouette so enclosed counters don't look like separate glyphs.
        # Compare at most eleven settings, including the untouched baseline.
        probes = [(current, spacing)] + [
            (s, t) for t in (0, 12, 20, 28, 40) for s in (center, center - 1)
        ]
    else:
        probes = [(s, spacing) for s in (current, center, center - 1, center + 1)]
    for size, tracking in dict.fromkeys(probes):
        if not 0 <= size <= 20 or (size == 0 and size != current):
            continue
        variant = {**local, "stroke": size, "tracking": tracking}
        try:
            proof = render(source, [variant], plate=clean)
            if proof in seen:
                continue
            layer = render(source, [variant], plate=clean, layer="lettering")
        except (ValueError, OSError):
            continue
        with picture(layer) as image:
            rgba = np.asarray(image.convert("RGBA"))
        projected = (rgba[:, :, :3] - ink) @ direction
        ring = ((projected >= norm * 0.5) & (rgba[:, :, 3] >= 128)).astype("uint8")
        weight, _ = _ring_width(ring)
        if size and not weight:
            continue
        islands = cv.connectedComponentsWithStats(ring, connectivity=8)[2][
            1:, cv.CC_STAT_AREA
        ]
        item = {
            "stroke": size,
            "measured": round(weight, 2),
            "groups": int((islands >= 5).sum()),
            "image": b64encode(proof).decode("ascii"),
        }
        if original_color is not None and weight:
            with picture(proof) as printed:
                color_delta = _outline_color_delta(original_color, core_color(printed, ring))
            if color_delta:
                item["color_delta"] = color_delta
        if bands and weight:
            profile = _profile_delta(bands, _profile_bands(ring, row))
            if profile:
                item["profile"] = profile
        if fit_spacing:
            filled = (rgba[:, :, 3] >= 128).astype("uint8")
            areas = cv.connectedComponentsWithStats(filled, connectivity=8)[2][
                1:, cv.CC_STAT_AREA
            ]
            item.update(tracking=tracking, separated=int((areas >= 5).sum()))
        seen.add(proof)
        if (size, tracking) == (current, spacing):
            result["current"] = item.pop("image")
            result["baseline"] = item
        else:
            result["choices"].append(item)
    if fit_spacing:
        # Among close weights prefer distinct silhouettes, then a small gap.
        def rank(item):
            delta = abs(item["measured"] - reference)
            return (
                max(0, delta - _outline_tolerance(reference)),
                -min(item["separated"], letter_count),
                delta + item["tracking"] * 0.015,
            )

        candidates = result["choices"]
        candidates.sort(key=rank)
        if candidates:
            baseline = result.get("baseline")
            ordered = sorted(([baseline] if baseline else []) + candidates, key=rank)
            best = _prefer_profile(ordered, reference, letter_count)
            result["keep"] = best is baseline
            if best is not ordered[0]:
                best["profile_choice"] = True
                if best is not baseline:
                    candidates.remove(best)
                    candidates.insert(0, best)
            result["choices"] = []
            gaps = set()
            for item in candidates:
                if item["tracking"] in gaps:
                    continue
                result["choices"].append(item)
                gaps.add(item["tracking"])
                if len(gaps) == 3:
                    break
    else:
        result["choices"].sort(key=lambda item: abs(item["measured"] - reference))
    return result


def _measurement(raw, row, plate=None, *, match_source=True):
    import cv2 as cv
    import numpy as np

    x, y, w, h = [row[k] for k in ("x", "y", "w", "h")]
    check(
        all(type(a) is int for a in (x, y, w, h))
        and min(x, y) >= 0
        and min(w, h) >= 4
        and w * h <= 4_000_000
    )

    from said.print_studio import _stencil

    def crop(data):
        with picture(data) as page:
            check(x + w <= page.width and y + h <= page.height)
            return page.crop((x, y, x + w, y + h))

    patch = crop(raw)
    rgb = np.asarray(patch.convert("RGB"))
    stencil = _stencil(row)
    if stencil is None:
        edge = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
    else:
        area = np.asarray(stencil)
        inner = cv.erode(
            area,
            np.ones((3, 3), np.uint8),
            borderType=cv.BORDER_CONSTANT,
            borderValue=0,
        )
        edge = rgb[area > inner]
        check(len(edge) > 0)
    paper = np.median(edge, axis=0).astype("uint8")
    noisy = np.mean(np.max(np.abs(edge.astype("i") - paper), axis=1) > 30)
    picked = row.get("background") == "strokes"
    if picked:
        from .print_lettering import stroke_mask

        marks, _ = stroke_mask(
            patch, row["paper"], row["strokes"], stencil=stencil, expand=False
        )
        mask = (np.asarray(marks) > 0).astype("uint8")
    else:
        ref = np.asarray(crop(plate).convert("RGB")) if plate else paper
        distance = np.max(np.abs(rgb.astype("int16") - ref), axis=2)
        selected = area > 0 if stencil is not None else None
        values = distance[selected] if selected is not None else distance
        check(values.size > 0)
        mask = (distance >= max(35, float(np.percentile(values, 99)) * 0.4)).astype(
            "uint8"
        )
        if selected is not None:
            mask[~selected] = 0

    yy, xx = np.where(mask)
    check(12 <= len(xx) <= w * h * 0.82, _said_display_copy['game.print_analysis.message_3'])
    ink = np.median(rgb[mask > 0], axis=0).astype("uint8")
    box = cv.minAreaRect(np.column_stack((xx, yy)).astype("float32"))
    angle = box[2] if box[1][0] >= box[1][1] else box[2] - 90
    angle = round(-angle)
    if abs(angle) > 55 or abs(angle) < 3:
        angle = 0

    if picked and len(row["strokes"]) >= 3 and row.get("flow", "ltr") != "vertical":
        angle = _baseline(xx, yy, angle)

    style = {"paper": _rgb(paper), "ink": _rgb(ink), "angle": angle}
    if picked:
        style.pop("paper")
        noisy = 0
    elif plate:
        style["background"] = "plate"
    elif noisy < 0.08 and stencil is None:
        style["background"] = "solid"
    # Identify light cores inside dark connected contours. Reject isolated small counters.
    contours = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]
    filled = np.zeros_like(mask)
    cv.drawContours(filled, contours, -1, 1, -1)
    interiors = (filled != 0) & (mask == 0)
    if (
        interiors.sum() > len(xx) * 0.6
        and ink.mean() < 90
        and np.median(rgb[interiors]) > 195
    ):
        # A narrow ring has two boundaries. Include counters and the edges
        # of the light glyphs when estimating thickness from area/perimeter.
        weight, boundaries = _ring_width(mask)
        cores = sum(
            cv.contourArea(c) >= len(xx) * 0.02 and cv.contourArea(c, oriented=True) > 0
            for c in boundaries
        )
        if cores >= 3 or len(contours) >= 2:
            style.update(
                ink="#ffffff",
                outline=_rgb(ink),
                stroke=max(
                    1,
                    min(
                        20,
                        round(weight),
                    ),
                ),
            )
    # Estimate expansion towards the right in baseline coordinates.
    theta = np.radians(angle)
    u = xx * np.cos(theta) - yy * np.sin(theta)
    v = xx * np.sin(theta) + yy * np.cos(theta)
    bands = []
    for a, b in zip(range(8), range(1, 9)):
        band = v[
            (u >= u.min() + np.ptp(u) * a / 8) & (u <= u.min() + np.ptp(u) * b / 8)
        ]
        if len(band) > 10:
            bands.append((a, np.percentile(band, 97) - np.percentile(band, 3)))
    if len(bands) >= 6 and np.ptp(u) > np.ptp(v) * 1.25:
        indices, heights = np.asarray(bands).T
        slope, intercept = np.polyfit(indices, heights, 1)
        if (
            abs(slope) * 7 > np.mean(heights) * 0.25
            and np.mean(abs(heights - intercept - slope * indices))
            < np.mean(heights) * 0.15
        ):
            style["taper"] = int(
                np.clip(round(400 * slope / max(np.mean(heights), 1)), -60, 60)
            )
    match = _match_style(row.get("source", ""), mask, style) if match_source else None
    if picked and len(row["strokes"]) < 3 and "font" not in style:
        style.pop("angle", None)
        style.pop("taper", None)
    return (
        {
            "picked": picked,
            "match": match,
            "style": style,
            "pixels": len(xx),
            "uncertain": bool(
                (picked and len(row["strokes"]) < 3)
                or (stencil is not None and np.any(mask[area > inner]))
                or noisy > 0.08
                or mask[0].any()
                or mask[-1].any()
                or mask[:, 0].any()
                or mask[:, -1].any()
            ),
        },
        mask,
        patch,
    )


def measure(raw, row, plate=None):
    """Estimate a style from an explicit region, never modify or translate the page."""
    return _measurement(raw, row, plate)[0]


def compare_color_shape(raw, row, plate=None):
    """Fit the known source, then verify the real rendered crop before transfer."""
    from base64 import b64encode

    import cv2 as cv
    import numpy as np

    from said.print_studio import _face, render

    from .print_lettering import HEIGHTS, STYLE, lines_mask, warp

    text = row["source"].strip()
    check(
        1 <= len(text) <= 12
        and row["target"].strip()
        and len(row["target"]) <= 48
        and row["flow"] == "ltr"
        and row.get("shape", "rect") == "rect"
        and row.get("background", "solid") == "solid"
        and not row.get("repair_lines")
        and not row.get("hollow")
        and not row.get("turns")
        and not row.get("tracking")
        and all(row.get(k, 100) == 100 for k in HEIGHTS)
    )
    src, local, clean = _proof_area(raw, row, plate)

    def pixels(blob):
        with picture(blob) as im:
            return np.array(im.convert("RGB"), np.int16)

    original = pixels(src)
    mask = np.ptp(original, axis=2) > 105
    style = {"angle": 0}
    ranking = {}
    match = _match_style(text, mask.astype(np.uint8), style, alternatives=ranking)
    check(match is not None and match >= 0.68 and "font" in style)

    def normalized(data):
        x, y, w, h = cv.boundingRect(data.astype("uint8"))
        check(min(w, h) > 0)
        return cv.resize(
            data[y : y + h, x : x + w].astype("float32"),
            (160, 64),
            interpolation=cv.INTER_AREA,
        ), w / h

    goal, aspect = normalized(mask)

    def fit(seed):
        face = lines_mask(text, _face({**seed, "target": text}))

        def score(opts):
            trial, ratio = normalized(np.asarray(warp(face.copy(), opts)) > 127)
            return np.minimum(trial, goal).sum() / np.maximum(
                trial, goal
            ).sum() - 0.3 * abs(1 - ratio / aspect)

        candidate = {**seed, "angle": 0, "taper": 0, "scale": 100}
        quality = score(candidate)
        for radius, step in ((15, 5), (6, 2), (3, 1)):
            for key in ("bow", "taper", "angle", "skew", "width"):
                low, high, _ = STYLE[key]
                for value in range(
                    candidate[key] - radius, candidate[key] + radius + 1, step
                ):
                    if low <= value <= high and value != candidate[key]:
                        trial = {**candidate, key: value}
                        result = score(trial)
                        if result > quality:
                            quality, candidate = result, trial

        def compare(scale):
            opts = {**local, **candidate, "scale": scale, "target": text}
            blob = render(src, [opts], plate=clean)
            output = pixels(blob)
            on = np.ptp(output, axis=2) > 105
            union = on | mask
            similarity = float((on & mask).sum() / max(1, union.sum()))
            return similarity, scale, blob, output

        # Compare native coverage, including position, after fitting relative geometry.
        ratio, scale, proof, output = compare(100)
        if ratio < 0.98:
            _, _, w, h = cv.boundingRect(mask.astype(np.uint8))
            _, _, pw, ph = cv.boundingRect(
                (np.ptp(output, axis=2) > 105).astype(np.uint8)
            )
            estimate = round(100 * min(w / max(1, pw), h / max(1, ph)))
            for size in range(max(20, estimate - 3), min(100, estimate + 4)):
                data = compare(size)
                if data[0] > ratio:
                    ratio, scale, proof, output = data
        candidate["scale"] = scale
        return ratio, candidate, proof, output

    ratio, candidate, proof, output = fit(style)
    if ratio < 0.95:
        # A second near-tied face can win once its curvature has been fitted.
        for approx, other in sorted(ranking.values(), key=lambda entry: -entry[0]):
            if other["font"] != style["font"] and approx >= match - 0.08:
                result = fit(other)
                if result[0] > ratio:
                    ratio, candidate, proof, output = result
                break
    # The paper must not hide a poor foreground match.
    from PIL import ImageColor

    paper = np.array(ImageColor.getrgb(row["paper"]))
    changed = (
        (np.max(abs(original - paper), axis=2) > 60)
        | (np.max(abs(output - paper), axis=2) > 60)
        | mask
        | (np.ptp(output, axis=2) > 105)
    )
    error = float(abs(original - output)[changed].mean())
    on = np.ptp(output, axis=2) > 105
    tiles = np.array_split(
        np.stack([mask & on, mask | on]), min(12, len(text) * 2), axis=2
    )
    consistent = all(
        inter.sum() >= 0.65 * union.sum() for inter, union in tiles if union.sum() >= 20
    )
    accepted = ratio >= 0.86 and error <= 20 and consistent

    def encoded(data):
        return b64encode(data).decode("ascii")

    return {
        "original": encoded(src),
        "proof": encoded(proof),
        "overlap": round(ratio, 4),
        "error": round(error, 2),
        "style": candidate if accepted else None,
        "target": encoded(render(src, [{**local, **candidate}], plate=clean))
        if accepted
        else None,
    }


def measure_relief(raw, row, plate=None):
    """Fit neutral outline and extrusion separately on a saturated face."""
    import numpy as np
    from PIL import ImageColor

    from said.print_studio import _stencil

    from .print_lettering import depth_mask, outline_mask

    failure = _said_display_copy['game.print_analysis.message_1']
    box = _box(row)
    with picture(raw) as image:
        check(box[2] <= image.width and box[3] <= image.height)
        patch = np.asarray(image.crop(box).convert("RGBA"))
    data = patch[:, :, :3].astype(np.int16)
    paper = np.array(ImageColor.getrgb(row["paper"]), np.int16)
    check(paper.min() > 190 and np.ptp(paper) < 42, failure)
    stencil = _stencil(row)
    visible = (
        np.ones(data.shape[:2], bool) if stencil is None else np.asarray(stencil) > 0
    )
    check((patch[:, :, 3][visible] == 255).all(), failure)
    whole = (np.max(abs(data - paper), axis=2) > 80) & visible
    check(
        whole.sum() > 200 and not whole[[0, -1]].any() and not whole[:, [0, -1]].any(),
        failure,
    )
    core = (np.ptp(data, axis=2) > 105) & whole
    dark = (np.ptp(data, axis=2) < 42) & whole
    check(core.sum() > 100 and dark.sum() > 80, failure)
    vals = data.mean(axis=2)
    a, b = np.percentile(vals[dark], [20, 80])
    check(b - a >= 30 and b < 165, failure)
    front = core | (dark & (vals < (a + b) / 2))
    border = front & ~core
    side = whole & ~front
    check(min(border.sum(), side.sum()) >= 40, failure)

    def iou(m, n):
        return float(np.count_nonzero(m & n) / max(1, np.count_nonzero(m | n)))

    def bounds(mask):
        y, x = np.nonzero(mask)
        return np.array([x.min(), y.min(), x.max(), y.max()])

    base = core.astype(np.uint8)
    ring, k = max(
        (iou((outline_mask(base, i) > 0) & ~core, border), i) for i in range(1, 21)
    )
    check(ring >= 0.70, failure)
    delta = bounds(whole) - bounds(front)
    dx, dy = map(int, delta[:2] + delta[2:])
    check(max(abs(dx), abs(dy)) <= 66, failure)
    face = front.astype(np.uint8)
    edge, x, y = max(
        (iou((depth_mask(face, i, j) > 0) & ~front, side), i, j)
        for i in range(max(-64, dx - 2), min(64, dx + 2) + 1)
        for j in range(max(-64, dy - 2), min(64, dy + 2) + 1)
    )
    check(edge >= 0.75 and max(abs(x), abs(y)) >= 2, failure)

    def tone(mask):
        import cv2 as cv

        inside = cv.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        check(inside.sum() >= 24, failure)
        values = data[inside]
        color = np.median(values, axis=0)
        check(np.median(np.max(abs(values - color), axis=1)) <= 15, failure)
        return _rgb(color.round().astype(np.uint8))

    return {
        "style": {
            "stroke": k,
            "depth_x": x,
            "depth_y": y,
            "outline": tone(border),
            "edge": tone(side),
        },
        "ring": round(ring, 3),
        "edge": round(edge, 3),
    }


def measure_gradient(raw, row, *, split=False):
    """Fit a vertical RGB ramp on alternating strips and score unseen strips."""
    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    from said.print_studio import _stencil

    from .print_lettering import color_ramp

    failure = _said_display_copy['game.print_analysis.message_2']
    box = _box(row)
    with picture(raw) as image:
        check(box[2] <= image.width and box[3] <= image.height)
        patch = np.asarray(image.crop(box).convert("RGBA"))
    rgb = patch[:, :, :3].astype(np.int16)
    h, w = rgb.shape[:2]
    paper = np.array(ImageColor.getrgb(row["paper"]))
    check(min(w, h) >= 20 and np.ptp(paper) < 48, failure)
    mask = (np.ptp(rgb, axis=2) >= 65) & (patch[:, :, 3] == 255)
    stencil = _stencil(row)
    if stencil is not None:
        mask &= np.asarray(stencil) > 0
    mask = cv.erode(
        mask.astype(np.uint8),
        np.ones((3, 3), np.uint8),
        borderType=cv.BORDER_CONSTANT,
        borderValue=0,
    )
    y, x = np.nonzero(mask)
    train = (x * 10 // w) % 2 == 0
    for part in (train, ~train):
        check(
            part.sum() >= 60
            and np.ptp(y[part]) >= h * 0.4
            and np.ptp(x[part]) >= w * 0.3,
            failure,
        )
    # Equal weight per scanline prevents wide serifs dominating the estimate.
    colors = rgb[y, x]
    lines, counts = np.unique(y[train], return_counts=True)
    check(len(lines) >= 12, failure)
    samples = np.array(
        [
            np.median(block, axis=0)
            for block in np.split(colors[train], counts.cumsum()[:-1])
        ]
    )
    extras = {}
    if split:
        # Locate a single abrupt boundary. Require support on adjacent rows
        # and both sides of the break, including in the held-out strips.
        delta = np.linalg.norm(np.diff(samples, axis=0), axis=1)
        cut = int(delta.argmax()) + 1
        check(
            5 <= cut <= len(lines) - 5
            and lines[cut] - lines[cut - 1] == 1
            and delta[cut - 1] >= 48,
            failure,
        )
        pos = round(1000 * int(lines[cut]) / h)
        check(10 <= pos <= 990 and round(h * pos / 1000) == lines[cut], failure)
        extras["ink_split"] = pos
        for above in (y < lines[cut], y >= lines[cut]):
            check(np.count_nonzero(above & ~train) >= 30, failure)
        ends = np.rint(
            [np.median(part, axis=0) for part in (samples[:cut], samples[cut:])]
        ).astype(np.uint8)
    else:
        slope, offset = np.polyfit(lines, samples, 1)
        ends = np.rint([offset, offset + slope * (h - 1)]).clip(0, 255).astype(np.uint8)
    predicted = color_ramp(*ends, h, extras.get("ink_split")).astype(np.int16)
    solid = np.median(colors[train], axis=0)
    residual = np.abs(colors - predicted[y])
    error = float(residual[~train].mean())
    flat = float(np.abs(colors[~train] - solid).mean())
    if split:
        for i in (0, -1):
            adjacent = (y == lines[cut] + i) & ~train
            check(
                adjacent.sum() >= 4 and np.median(residual[adjacent].max(axis=1)) <= 18,
                failure,
            )
    check(
        flat >= 9
        and error <= 6
        and error <= flat * 0.35
        and np.percentile(residual.max(axis=1), 95) <= 18,
        failure,
    )
    return {
        **extras,
        "ink": "#" + ends[0].tobytes().hex(),
        "ink_end": "#" + ends[1].tobytes().hex(),
        "count": int((~train).sum()),
        "error": round(error, 2),
        "solid": round(flat, 2),
    }


def _signature(mask):
    """Ink distribution and stroke thickness at a common scale across scripts."""
    import cv2 as cv
    import numpy as np

    # Preserve the box margins and slant while ignoring individual glyph identity.
    probe = cv.resize(mask.astype("float32"), (96, 48), interpolation=cv.INTER_AREA)
    weights = cv.resize(probe, (8, 4), interpolation=cv.INTER_AREA)
    distance = cv.distanceTransform(
        np.pad((probe > 0.45).astype("uint8"), 1), cv.DIST_L2, 3
    )
    return np.concatenate(
        [weights.ravel(), [np.mean(probe) * 6, np.mean(distance) * 2]]
    )


def _line_options(row):
    """Balance measured word lengths without splitting words or protected spaces."""
    import re

    from PIL import ImageFont

    from said.print_studio import _face

    vertical = row.get("flow") == "vertical"
    check(0 < len(row["target"]) <= (64 if vertical else 256) and row["target"].strip())
    # For unspaced kana/kanji, explicit column boundaries add no spaces.
    joined = row["target"].replace("\n", "")
    japanese = vertical and re.fullmatch(
        _said_display_copy['japanese.unspaced_text_4'], joined
    )
    separator = "" if japanese else " "
    text = row["target"].replace("\n", separator)
    if japanese:
        words = []
        for c in text:
            if words and (
                c in _said_display_copy['japanese.no_line_start_6']
                or words[-1][-1] in _said_display_copy['japanese.no_line_end_7']
            ):
                words[-1] += c
            else:
                words.append(c)
    else:
        # Keep protected spacing and paired punctuation intact.
        cuts = [0] + [
            m.end()
            for m in re.finditer(r"(?<=\S) (?=\S)", text)
            if text[m.start() - 1] not in "([«„‚"
            and text[m.end()] not in ".,:;!?…)]»“‘"
        ]
        words = [
            text[i : j - 1]
            for i, j in zip(cuts, cuts[1:] + [len(text) + 1], strict=True)
        ]
    path = _face(row)
    if vertical:
        from .print_lettering import vertical_glyphs

        def extent(value):
            return sum(g.shape[0] + 6 for g in vertical_glyphs(value, path))
    else:
        extent = ImageFont.truetype(path, 96).getlength
    space = extent(separator)
    prefix = [0.0]
    for word in words:
        prefix.append(prefix[-1] + extent(word) + space)
    count = len(words)
    for n in range(1, min(8, count) + 1):
        if japanese and len(text) + n - 1 > 64:
            break
        # Elliptical bubbles have less room near their top and bottom.
        factors = [
            (1 - ((2 * k + 1 - n) / n) ** 2) ** 0.5
            if row.get("shape") == "ellipse"
            else 1
            for k in range(n)
        ]
        unit = max(1, (prefix[-1] - n * space) / sum(factors))
        states = {0: (0.0, ())}
        for k, factor in enumerate(factors):
            options = {}
            for j in range(k + 1, count - (n - k - 1) + 1):
                best = None
                for i, (cost, ends) in states.items():
                    if i >= j:
                        continue
                    width = prefix[j] - prefix[i] - space
                    delta = (width / unit - factor) ** 2
                    if j < count and words[j - 1].endswith(
                        (",", ";", ":", ".", "!", "?")
                    ):
                        delta -= 0.08
                    if j == count and j - i == 1 and width < unit * 0.4:
                        delta += 0.18
                    candidate = cost + delta, ends + (j,)
                    if best is None or candidate < best:
                        best = candidate
                if best:
                    options[j] = best
            states = options
        if count in states:
            cost, ends = states[count]
            lines = [
                separator.join(words[i:j])
                for i, j in zip((0,) + ends[:-1], ends, strict=True)
            ]
            if all(line.strip() for line in lines):
                yield "\n".join(lines), cost / n


def _png(image):
    import io

    buf = io.BytesIO()
    image.convert("RGBA").save(buf, "PNG")
    return buf.getvalue()


def _proof_inputs(patch, row, plate, raw):
    clean = None
    local = {**row, "x": 0, "y": 0}
    if row.get("background") == "pattern":
        from .print_lettering import pattern_fill

        # The adjacent sample lies outside the crop. Freeze the same native
        # repeat that the page renderer would read from the unedited page.
        with picture(raw) as page:
            clean = _png(pattern_fill(page, row))
        local["background"] = "plate"
    elif row.get("background") == "plate":
        check(plate is not None)
        with picture(plate) as page:
            clean = _png(page.crop(_box(row)))
    return _png(patch), local, clean


def _box(row):
    x, y, w, h = (row[k] for k in ("x", "y", "w", "h"))
    check(0 < w * h <= 250000 and max(w, h) <= 1600 and min(x, y) >= 0)
    return x, y, x + w, y + h


def _profile_bands(mask, row):
    """Sample five ink bands in de-rotated and de-skewed baseline coordinates."""
    import numpy as np

    y, x = np.nonzero(mask)
    theta = np.radians(row.get("angle", 0))
    u = x * np.cos(theta) - y * np.sin(theta)
    v = x * np.sin(theta) + y * np.cos(theta)
    u += v * row.get("skew", 0) / 100
    span = np.ptp(u)
    if span < max(36, 1.15 * np.ptp(v)):
        return None
    u = (u - u.min()) / span
    bands = []
    for center in np.linspace(0, 1, 5):
        sample = v[np.abs(u - center) <= 0.15]
        if len(sample) < 18:
            return None
        bands.append(np.percentile(sample, (3, 97)))
    return bands


def _height_profile(mask, row):
    """Estimate height factors after removing the existing taper."""
    import numpy as np

    bands = _profile_bands(mask, row)
    if not bands:
        return None
    heights = []
    for center, (low, high) in zip(np.linspace(0, 1, 5), bands, strict=True):
        taper = 1 + (2 * center - 1) * row.get("taper", 0) / 100
        heights.append((high - low + 1) / taper)
    typical = np.median(heights)
    if typical < 8 or min(heights) < typical * 0.25:
        return None
    factors = np.clip(np.rint(np.array(heights) * 100 / typical), 55, 155)
    if np.ptp(factors) < 8:
        return None
    return factors


def compare_heights(raw, row, plate=None):
    """Preview a measured and a restrained version before replacing the five heights."""
    from base64 import b64encode

    from said.print_studio import render

    from .print_lettering import HEIGHTS

    _box(row)
    target = row["target"]
    check(
        target.strip()
        and len(target) <= 48
        and "\n" not in target
        and row["flow"] != "vertical"
    )
    analysis, mask, patch = _measurement(raw, row, plate, match_source=False)
    profile = _height_profile(mask, row)
    source, local, clean = _proof_inputs(patch, row, plate, raw)
    result = {
        "choices": [],
        "original": b64encode(source).decode("ascii"),
        "uncertain": analysis["uncertain"],
    }
    if profile is None:
        return result
    try:
        result["current"] = b64encode(render(source, [local], plate=clean)).decode(
            "ascii"
        )
    except (ValueError, OSError):
        pass
    for factor in (0.5, 1.0):
        heights = {
            k: round(100 + (float(h) - 100) * factor)
            for k, h in zip(HEIGHTS, profile, strict=True)
        }
        try:
            proof = render(source, [{**local, **heights}], plate=clean)
        except (ValueError, OSError):
            continue
        result["choices"].append(
            {
                "heights": heights,
                "strength": round(factor * 100),
                "image": b64encode(proof).decode("ascii"),
            }
        )
    return result


def inset_frame(patch, paper):
    """Suggest a smaller rectangle inside long, straight panel bands."""
    import numpy as np
    from PIL import ImageColor

    w, h = patch.size
    check(w * h <= 1_000_000)
    if min(w, h) < 24 or patch.convert("RGBA").getextrema()[3] != (255, 255):
        return None
    rgb = np.asarray(patch.convert("RGB"), np.int16)
    ground = np.asarray(ImageColor.getrgb(paper), np.int16)
    ink = (np.abs(rgb - ground).max(axis=2) > 48).astype("uint8")

    def interval(mask):
        depth, length = mask.shape
        span = max(24, int(np.ceil(length * 0.8)))
        # Require a continuous run, not the combined width of neighboring letters.
        totals = np.zeros((depth, length + 1), dtype=np.int32)
        np.cumsum(mask, axis=1, dtype=np.int32, out=totals[:, 1:])
        solid = ((totals[:, span:] - totals[:, :-span]) == span).any(axis=1)

        def inset(lines, pixels):
            indices = np.flatnonzero(lines[: min(32, depth // 5) + 1])
            if not len(indices):
                return 0
            start = int(indices[0])
            end = start
            while end < depth and lines[end]:
                end += 1
            if end - start > min(8, length // 6) or end > depth // 4:
                return 0
            neighbors = [pixels[i].mean() for i in (start - 1, end) if 0 <= i < depth]
            if (len(neighbors) > 1 and min(neighbors) > 0.25) or max(neighbors) > 0.65:
                return 0
            if len(neighbors) == 1 and pixels[start:end].mean() < 0.95:
                return 0
            return end

        return inset(solid, mask), depth - inset(solid[::-1], mask[::-1])

    left, right = interval(ink.T)
    top, bottom = interval(ink)
    if (left, top, right, bottom) == (0, 0, w, h):
        return None
    return {"x": left, "y": top, "w": right - left, "h": bottom - top}


def frame_candidates(source, repaired, paper):
    """Propose flat, straight edge runs present in the original, never bridge a gap."""
    import numpy as np
    from PIL import ImageColor

    rgb = np.asarray(source.convert("RGBA"), dtype=np.int16)
    ground = np.array(ImageColor.getrgb(paper), dtype=np.int16)
    changed = (rgb != np.asarray(repaired.convert("RGBA"))).any(axis=2)
    visible = (rgb[:, :, 3] == 255) & (np.abs(rgb[:, :, :3] - ground).max(axis=2) > 48)
    proposed = []
    for vertical in (False, True):
        pixels = rgb.transpose(1, 0, 2) if vertical else rgb
        ink = visible.T if vertical else visible
        edits = changed.T if vertical else changed
        h, w = ink.shape
        # Look inward from both ends of each scanline. A gap must stay a gap.
        flat = (pixels[:, 1:] == pixels[:, :-1]).all(axis=2)
        runs = {}
        for right in (False, True):
            breaks = ~(flat[:, ::-1] if right else flat)
            lengths = np.where(breaks.any(axis=1), breaks.argmax(axis=1) + 1, w)
            for y in np.flatnonzero(
                ink[:, -1 if right else 0] & (lengths >= max(18, w * 0.12))
            ):
                size = int(lengths[y])
                if right and size == w:
                    continue
                x = w - size if right else 0
                key = (x, x + size, tuple(pixels[y, x, :3]))
                bands = runs.setdefault(key, [])
                if bands and bands[-1][1] == y:
                    bands[-1][1] += 1
                else:
                    bands.append([int(y), int(y) + 1])
        for (x, end, color), bands in runs.items():
            for top, bottom in bands:
                thick = bottom - top
                if (
                    thick > 8
                    or end - x < 6 * thick
                    or min(top, h - bottom) > min(12, h // 5)
                    or not edits[top:bottom, x:end].any()
                ):
                    continue
                # A tapered letter can have several long, parallel runs
                # with staggered starts. Require clear paper beside the band.
                neighbors = [y for y in (top - 1, bottom) if 0 <= y < h]
                if not neighbors or any(
                    (np.abs(pixels[y, x:end, :3] - color).max(axis=1) <= 48).mean()
                    > 0.15
                    for y in neighbors
                ):
                    continue
                mid = top + (thick - 1) // 2
                group = [[x, mid, end - 1, mid, thick]]
                # Keep a uniform partially covered cap only when it lies on
                # the same ink-to-paper color ramp as the detected segment.
                if thick >= 2:
                    for side in (x - 1, end):
                        if (
                            not 0 <= side < w
                            or not ink[top:bottom, side].all()
                            or not edits[top:bottom, side].any()
                        ):
                            continue
                        cap = pixels[top:bottom, side, :3]
                        delta = np.asarray(color, dtype=float) - ground
                        factor = float(
                            np.dot(cap[0] - ground, delta) / np.dot(delta, delta)
                        )
                        if (
                            0 < factor < 1
                            and np.all(cap == cap[0])
                            and np.abs(ground + delta * factor - cap[0]).max() <= 2
                        ):
                            group.append([side, top, side, bottom - 1, 1])
                for a, b, c, d, weight in group:
                    line = [b, a, d, c, weight] if vertical else [a, b, c, d, weight]
                    if line not in proposed:
                        proposed.append(line)
                    if len(proposed) > 8:
                        return []
    return proposed


def _proof_area(raw, row, plate):
    box = _box(row)
    with picture(raw) as page:
        check(box[2] <= page.width and box[3] <= page.height)
        return _proof_inputs(page.crop(box), row, plate, raw)


def effect_partners(doc, index):
    """Suggest adjacent fragments only if both lack a standalone reading."""
    from said.text.print_translation import effect_options

    rows = doc["edits"].get(str(doc["cursor"]), [])
    check(doc["pages"] and type(index) is int and 0 <= index < len(rows))

    def fragment(row):
        text = row["source"].strip()
        return (
            text
            if 0 < len(text) <= 48
            and any(c.isalpha() for c in text)
            and not effect_options(text)
            else ""
        )

    a = rows[index]
    left = fragment(a)
    if not left:
        return []
    matches = []
    for j, b in enumerate(rows):
        if j == index or not (right := fragment(b)):
            continue
        w = min(a["w"], b["w"])
        h = min(a["h"], b["h"])
        xgap = max(a["x"], b["x"]) - min(a["x"] + a["w"], b["x"] + b["w"])
        ygap = max(a["y"], b["y"]) - min(a["y"] + a["h"], b["y"] + b["h"])
        if xgap <= -w * 0.25 and -h * 0.2 <= ygap <= h * 0.65:
            forward = a["y"] < b["y"]
            axis = "down"
            gap = ygap
        elif ygap <= -h * 0.25 and -w * 0.2 <= xgap <= w * 0.65:
            axis = "ltr" if doc["direction"] == "ltr" else "rtl"
            forward = (a["x"] < b["x"]) == (axis == "ltr")
            gap = xgap
        else:
            continue
        width = a["w"] + b["w"] + xgap
        height = a["h"] + b["h"] + ygap
        if width * height > 250000 or max(width, height) > 1600:
            continue
        source = left + right if forward else right + left
        if not any(len(option.split()) >= 2 for option in effect_options(source)):
            continue
        first, second = (index, j) if forward else (j, index)
        matches.append(
            {
                "first": first,
                "second": second,
                "source": source,
                "axis": axis,
                "gap": max(0, gap),
            }
        )
    return sorted(matches, key=lambda item: item["gap"])


def _fit_effects(source, candidate, background, font):
    """Keep the original region order for rendering and score each half separately."""
    from said.print_studio import render

    fitted = []
    changes = []
    uncertain = False
    for item in candidate:
        row = dict(item, font=font) if font else item
        report = compare_outline(
            source,
            row,
            background if row.get("background") == "plate" else None,
            fit_spacing=True,
        )
        uncertain |= report["uncertain"]
        change = {}
        if report["choices"] and not report["keep"]:
            best = report["choices"][0]
            change = {key: best[key] for key in ("stroke", "tracking")}
        changes.append(change)
        fitted.append({**row, **change})
    if not any(changes):
        return None
    return render(source, fitted, plate=background), changes, uncertain


def _repeat_width(source, row):
    """Measure a narrower setting only for a freely overprinted, repeated word."""
    import numpy as np

    from said.print_studio import _face, _stencil

    from .print_lettering import fit_marks, inks, lines_mask

    words = row["target"].split()
    if (
        row["flow"] != "ltr"
        or row.get("shape", "rect") not in ("rect", "polygon")
        or row.get("background") != "strokes"
        or not row.get("overprint")
        or len(words) < 3
        or len(set(words)) != 1
        or "\n" in row["target"]
        or row.get("angle")
        or row.get("turns")
        or row.get("tracking")
    ):
        return None
    _, mask, patch = _measurement(source, row, match_source=False)
    stencil = _stencil(row)
    ys = np.flatnonzero(mask.any(axis=1))
    if not ys.size:
        return None
    height = int(ys[-1] - ys[0] + 1)
    alpha = lines_mask(row["target"], _face(row))

    def size(setting):
        layers = list(inks(alpha.copy(), setting, 1))
        if stencil is not None:
            layers, _, _ = fit_marks(patch, None, layers, stencil)
        ink = next(layer for kind, _, layer in layers if kind == "Ink")
        box = ink.getbbox()
        return (box[2] - box[0], box[3] - box[1]) if box else (0, 0)

    w, h = size(row)
    width = row.get("width", 100)
    if h >= 0.82 * height or width <= 45:
        return None
    proposal = max(45, round(width * h / (0.94 * height)))
    new_w, new_h = size(dict(row, width=proposal))
    if new_h < h + 3 or new_w < 0.9 * w or abs(new_h - height) >= abs(h - height):
        return None
    return {"width": proposal, "before": h, "after": new_h, "original": height}


def compare_effects(
    doc,
    fetch,
    index,
    second=None,
    *,
    match_font=False,
    custom=None,
    fit_spacing=False,
    proof_font=None,
):
    """Proof one effect or an explicitly paired source, keeping each region's style."""
    from base64 import b64encode

    from PIL import Image

    from said.print_studio import (
        page_assets,
        _stencil,
        overlap_index,
        render,
        validate,
    )
    from said.text.print_translation import effect_options, fit_translation

    page = doc["cursor"]
    rows = doc["edits"].get(str(page), [])
    indices = [index] if second is None else [index, second]
    check(
        doc["pages"]
        and all(type(i) is int and 0 <= i < len(rows) for i in indices)
        and index != second
    )
    from said.print_studio import FONTS

    check(type(match_font) is bool and type(fit_spacing) is bool)
    check(not fit_spacing or (custom is not None and not match_font))
    check(
        proof_font is None
        or (fit_spacing and isinstance(proof_font, str) and proof_font in FONTS)
    )
    selected = [rows[i] for i in indices]
    if custom is None:
        check(all(r["source"].strip() for r in selected))
    else:
        check(
            isinstance(custom, list)
            and len(custom) == len(indices)
            and all(
                isinstance(s, str)
                and 0 < len(s) <= 48
                and s.strip()
                and s.count("\n") < 4
                and all(c == "\n" or c.isprintable() or c in "\u00a0\u3000" for c in s)
                for s in custom
            )
        )
    phrase = "".join(r["source"].strip() for r in selected)
    words = [custom[0]] if custom is not None else effect_options(phrase)
    result = {"source": phrase, "choices": [], "known": bool(words)}
    if not words:
        return result
    boxes = [_box(r) for r in selected]
    x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
    w, h = max(b[2] for b in boxes) - x, max(b[3] for b in boxes) - y
    offsets = [(b[0]-x, b[1]-y) for b in boxes]
    compact = len(boxes)==2 and (w*h > 250000 or max(w,h)>1600)
    if compact:
        # Keep each crop at its original resolution. The gutter is proof-only.
        a, b = selected
        layouts = [
            (a["w"]+8+b["w"], max(a["h"], b["h"]), (a["w"]+8, 0)),
            (max(a["w"], b["w"]), a["h"]+8+b["h"], (0, a["h"]+8)),
        ]
        fits = [layout for layout in layouts if max(layout[:2])<=1600 and layout[0]*layout[1]<=250000]
        if not fits:
            result["too_large"] = True
            return result
        w, h, offset = min(fits, key=lambda layout:layout[0]*layout[1])
        offsets = [(0,0), offset]
        result["compact"] = True
    raw, plate = page_assets(doc, fetch, page)
    combined = None
    local = []
    with picture(raw) as page_image:
        check(all(b[2]<=page_image.width and b[3]<=page_image.height for b in boxes))
        if compact:
            with Image.new("RGBA", (w,h), "#64748b") as proof_image:
                for rect, offset in zip(boxes, offsets, strict=True):
                    proof_image.paste(page_image.crop(rect), offset)
                source = _png(proof_image)
        else:
            source = _png(page_image.crop((x,y,x+w,y+h)))
        # Reserve the proposed areas before offering a combined edit, even
        # when neither target field has yet been populated.
        pending = rows.copy()
        for i in indices:
            pending[i] = {**rows[i], "target": words[0]}
        for i in indices:
            conflict = overlap_index(
                page_image.size,
                pending,
                i,
                {k: rows[i][k] for k in ("x", "y", "w", "h")},
            )
            if conflict is not None:
                result["conflict"] = [i, conflict]
                return result
        for row, rect, offset in zip(selected, boxes, offsets, strict=True):
            # Freeze pattern samples and reference plates exactly as for
            # individual proofs. Polygons can share a bounding box.
            item = {**row, "x": offset[0], "y": offset[1]}
            if row.get("background") in ("pattern", "plate"):
                _, prepared, clean = _proof_inputs(
                    page_image.crop(rect), row, plate, raw
                )
                item["background"] = prepared["background"]
                if combined is None:
                    combined = Image.new("RGBA", (w, h), "white")
                with picture(clean) as patch:
                    combined.paste(patch, (item["x"], item["y"]), _stencil(row))
            local.append(item)
    result["original"] = b64encode(source).decode("ascii")
    references = []
    if match_font:
        for row in selected:
            try:
                info, mask, _ = _measurement(raw, row, plate, match_source=False)
            except (ValueError, OSError):
                references.clear()
                break
            references.append(_signature(mask))
            if info["uncertain"]:
                result["uncertain"] = True
    background = _png(combined) if combined is not None else None
    for word in words:
        fragments = [word]
        if second is not None and custom is None:
            pieces = word.split()
            if len(pieces) < 2:
                continue
            # Keep entire words together and give the larger box more of a repeated sound.
            areas = [item["w"] * item["h"] for item in local]
            cut = max(
                1, min(len(pieces) - 1, round(len(pieces) * areas[0] / sum(areas)))
            )
            fragments = [" ".join(pieces[:cut]), " ".join(pieces[cut:])]
        try:
            targets = (
                custom.copy()
                if custom is not None
                else [
                    fit_translation(r, s) for r, s in zip(local, fragments, strict=True)
                ]
            )
            candidate = []
            for r, target in zip(local, targets, strict=True):
                item = {**r, "target": target}
                if r["target"] != target:
                    item.pop("turns", None)
                    item.pop("tracking", None)
                candidate.append(item)
            signatures = list(references)
            if second is not None and second < index:
                candidate.reverse()
                signatures.reverse()
            validate(
                {
                    "pages": ["proof"],
                    "direction": doc["direction"],
                    "cursor": 0,
                    "lines": [],
                    "edits": {"0": candidate},
                }
            )
            proof = render(source, candidate, plate=background)
        except (ValueError, OSError):
            continue
        result["choices"].append(
            {"targets": targets, "image": b64encode(proof).decode("ascii")}
        )
        if len(candidate) == 1 and not fit_spacing:
            try:
                narrow = _repeat_width(source, candidate[0])
                if narrow:
                    adjusted = render(
                        source,
                        [dict(candidate[0], width=narrow["width"])],
                        plate=background,
                    )
                    result["choices"].append(
                        {
                            "targets": targets,
                            "narrow": narrow,
                            "image": b64encode(adjusted).decode("ascii"),
                        }
                    )
            except (ValueError, OSError):
                # The normal proof above remains available without a height estimate.
                pass
        if fit_spacing:
            try:
                fitted = _fit_effects(source, candidate, background, proof_font)
            except (ValueError, OSError):
                result["fit_status"] = "unavailable"
                continue
            if fitted is None:
                result["fit_status"] = "unchanged"
                continue
            preview, changes, uncertain = fitted
            if second is not None and second < index:
                changes.reverse()
            result["fit_status"] = "proposed"
            result["uncertain"] = uncertain
            result["choices"].append(
                {
                    "targets": targets,
                    "font": proof_font,
                    "settings": changes,
                    "image": b64encode(preview).decode("ascii"),
                }
            )
        if signatures:
            # A single typeface for the whole sound. Each part keeps its own geometry.
            scores = [
                {name: score for score, name in _face_scores(item, signature)}
                for item, signature in zip(candidate, signatures, strict=True)
            ]
            common = set.intersection(*(set(values) for values in scores))
            for name in sorted(common, key=lambda n: (sum(s[n] for s in scores), n)):
                if all(r.get("font") == name for r in candidate):
                    continue
                try:
                    alternative = render(
                        source,
                        [dict(r, font=name) for r in candidate],
                        plate=background,
                    )
                except (ValueError, OSError):
                    continue
                if alternative == proof:
                    continue
                result["choices"].append(
                    {
                        "targets": targets,
                        "font": name,
                        "image": b64encode(alternative).decode("ascii"),
                    }
                )
                break
    return result


def compare_transfer(doc, fetch, index, reference):
    """Compare typography in a target crop without copying geometry or source-specific repair settings."""
    from base64 import b64encode

    from said.print_studio import page_assets, render

    from .print_lettering import HEIGHTS, STYLE

    page = doc["cursor"]
    check(
        isinstance(reference, list)
        and len(reference) == 2
        and all(type(n) is int and n >= 0 for n in reference)
    )
    source_page, source_index = reference
    check(
        type(index) is int
        and index >= 0
        and source_page < len(doc["pages"])
        and reference != [page, index]
    )
    rows = doc["edits"].get(str(page), [])
    sources = doc["edits"].get(str(source_page), [])
    check(index < len(rows) and source_index < len(sources))
    row, donor = rows[index], sources[source_index]
    check(row["target"].strip() and donor["target"].strip())
    raw, plate = page_assets(doc, fetch, page)
    other, other_plate = (
        (raw, plate) if source_page == page else page_assets(doc, fetch, source_page)
    )
    original, example, background = _proof_area(other, donor, other_plate)
    sample = render(original, [example], plate=background)
    source, local, clean = _proof_area(raw, row, plate)
    result = {"reference": b64encode(sample).decode("ascii"), "choices": []}
    seen = {render(source, [local], plate=clean, layer="repair")}
    try:
        current = render(source, [local], plate=clean)
        seen.add(current)
        result["current"] = b64encode(current).decode("ascii")
    except (ValueError, OSError):
        # A different font may restore missing glyphs.
        pass
    font = {"font": donor.get("font", "auto")}
    outline = donor.get("outline", "#000000")
    paint = {
        **font,
        "ink": donor["ink"],
        "outline": outline,
        "edge": donor.get("edge", outline),
    }
    if "ink_end" in donor:
        paint["ink_end"] = donor["ink_end"]
        if "ink_split" in donor:
            paint["ink_split"] = donor["ink_split"]
    if donor.get("hollow") or row.get("hollow"):
        paint["hollow"] = donor.get("hollow", False)
    for k in ("opacity", "stroke", "depth_x", "depth_y"):
        paint[k] = donor.get(k, STYLE[k][2])
    warped = paint.copy()
    for k in ("angle", "skew", "bow", "taper", "width", *HEIGHTS):
        warped[k] = donor.get(k, STYLE[k][2])
    # Keep the pixel-exact style available alongside a smaller/larger proof.
    ratio = min(row["w"], row["h"]) / min(donor["w"], donor["h"])
    scaled = warped.copy()
    for k in ("stroke", "depth_x", "depth_y"):
        value = warped[k]
        if value:
            scaled[k] = (1 if value > 0 else -1) * max(
                1, min(STYLE[k][1], round(abs(value) * ratio))
            )
    for name, style in (
        ("face", font),
        ("paint", paint),
        ("warp", warped),
        ("scaled", scaled),
    ):
        try:
            candidate = {**local, **style}
            if "ink" in style and "ink_end" not in style:
                candidate.pop("ink_end", None)
            if "ink" in style and "ink_split" not in style:
                candidate.pop("ink_split", None)
            proof = render(source, [candidate], plate=clean)
        except (ValueError, OSError):
            continue
        if proof in seen:
            continue
        seen.add(proof)
        result["choices"].append(
            {"variant": name, "style": style, "image": b64encode(proof).decode("ascii")}
        )
    return result


def compare_lines(raw, row, plate=None):
    """Proof line breaks on the actual background with the same fit as export."""
    from base64 import b64encode

    from said.print_studio import render

    source, local, clean = _proof_area(raw, row, plate)
    ranking = []
    current = None
    for target, cost in [(row["target"], 0), *_line_options(row)]:
        if current and target == row["target"]:
            continue
        report = {}
        try:
            proof = render(
                source,
                [
                    {
                        **local,
                        "target": target,
                        "turns": row.get("turns") if target == row["target"] else None,
                        "tracking": row.get("tracking", 0)
                        if target == row["target"]
                        else 0,
                    }
                ],
                plate=clean,
                report=report,
            )
        except (ValueError, OSError):
            continue
        if target == row["target"]:
            current = b64encode(proof).decode("ascii")
        else:
            strength = report["ink_coverage"] / (1 + max(cost, 0))
            ranking.append((strength, target, proof))
    return {
        "original": current,
        "choices": [
            {"target": text, "image": b64encode(proof).decode("ascii")}
            for _, text, proof in sorted(ranking, reverse=True)[:3]
        ],
    }


def compare_turns(raw, row, plate=None, angles=None, *, tracking=None):
    """Offer explicit alternatives, all proofed with the final page renderer."""
    from base64 import b64encode

    from said.print_studio import render

    from .print_lettering import STYLE, turn_word, validate_turns

    check(row["flow"] == "ltr")
    word = turn_word(row["target"])
    count = len(word)
    source, local, clean = _proof_area(raw, row, plate)
    current = render(source, [local], plate=clean)
    if tracking is not None:
        check(
            angles is None
            and type(tracking) is int
            and 0 <= tracking <= STYLE["tracking"][1]
        )
        variants = [("tracking", n) for n in dict.fromkeys((tracking, 12, 24, 40))]
    elif angles is None:
        fan = [round(12 - 24 * i / (count - 1)) for i in range(count)]
        variants = [
            ("fan", fan),
            ("reverse", [-n for n in fan]),
            ("swing", [8 if i % 2 else -8 for i in range(count)]),
        ]
    else:
        validate_turns(word, angles)
        variants = [("manual", angles)]
    choices = []
    seen = {current}
    for variant, value in variants:
        key = "tracking" if variant == "tracking" else "turns"
        try:
            proof = render(source, [{**local, key: value}], plate=clean)
        except (ValueError, OSError):
            continue
        if proof in seen:
            continue
        seen.add(proof)
        choices.append(
            {
                "image": b64encode(proof).decode("ascii"),
                "variant": variant,
                key: value,
            }
        )
    return {
        "current": b64encode(current).decode("ascii"),
        "original": b64encode(source).decode("ascii"),
        "choices": choices,
    }


def _face_scores(row, reference):
    import numpy as np
    from PIL import Image, ImageColor

    from said.print_studio import FONTS, _face

    from .print_lettering import inks, lines_mask

    w, h = row["w"], row["h"]
    target = row["target"]
    paper = ImageColor.getrgb(row["paper"])
    ranking = []
    for name in FONTS:
        if name in ("japanese", "korean", "chinese"):
            continue
        try:
            path = _face({**row, "font": name})
            alpha = lines_mask(
                target,
                path,
                vertical=row["flow"] == "vertical",
                turns=row.get("turns"),
                tracking=row.get("tracking", 0),
            )
            sample = Image.new("L", (w, h))
            for _, color, layer in inks(
                alpha, row, 0.68 if row.get("shape") == "ellipse" else 1
            ):
                contrast = max(
                    abs(a - b)
                    for a, b in zip(ImageColor.getrgb(color), paper, strict=True)
                )
                sample.paste(
                    255 if contrast > 48 else 0,
                    ((w - layer.width) // 2, (h - layer.height) // 2),
                    layer,
                )
            geometry = _signature(np.asarray(sample) / 255)
        except (ValueError, OSError):
            continue
        ranking.append((float(np.abs(geometry - reference).sum()), name))
    return ranking


def compare_faces(raw, row, plate=None):
    """Rank installed faces for a translated word and proof the best in the export renderer."""
    from base64 import b64encode

    from said.print_studio import render

    target = row["target"]
    _box(row)
    check(target.strip() and len(target) <= 48 and target.count("\n") <= 3)
    _, mask, patch = _measurement(raw, row, plate, match_source=False)
    ranking = _face_scores(row, _signature(mask))
    source, local, clean = _proof_inputs(patch, row, plate, raw)
    # Keep one contrasting family in view even when several similar faces score closely.
    handwritten = {"comic", "comic-bold", "comic-italic", "hand"}
    choices = []
    ranking.sort()
    while ranking:
        index = 0
        if len(choices) == 2 and (choices[0]["font"] in handwritten) == (
            choices[1]["font"] in handwritten
        ):
            index = next(
                (
                    i
                    for i, (_, font) in enumerate(ranking)
                    if (font in handwritten) != (choices[0]["font"] in handwritten)
                ),
                0,
            )
        _, name = ranking.pop(index)
        try:
            data = render(source, [{**local, "font": name}], plate=clean)
        except (ValueError, OSError):
            continue
        choices.append({"font": name, "image": b64encode(data).decode("ascii")})
        if len(choices) == 3:
            break
    return {"choices": choices, "original": b64encode(source).decode("ascii")}


def propose(raw, *, reader=None, provider=None, language="de"):
    """Use only the caller's bound OCR and vision objects. Nothing is auto-loaded."""
    import re

    import numpy as np

    from .texture_layout import _model_layout, _text

    check(reader is not None or provider is not None)
    check(re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", language))
    with picture(raw) as image:
        rgb = image.convert("RGB")
    lines = reader.proposals(np.asarray(rgb)) if reader is not None else []
    check(isinstance(lines, list) and len(lines) <= 64)
    protected = {"protect": [], "decoration": []}
    if provider is not None:
        lines, protected = _model_layout(provider, rgb, lines, language)
    proposals = []
    for line in lines:
        pts = np.asarray(line["quad"], dtype=float)
        check(pts.shape == (4, 2) and np.isfinite(pts).all())
        x, y = np.floor(pts.min(axis=0)).astype(int)
        right, bottom = np.ceil(pts.max(axis=0)).astype(int)
        if not (
            0 <= x < right <= rgb.width
            and 0 <= y < bottom <= rgb.height
            and min(right - x, bottom - y) >= 4
        ):
            continue
        vector = pts[1] - pts[0]
        angle = round(-degrees(atan2(vector[1], vector[0])))
        if abs(angle) > 90:
            continue
        proposals.append(
            {
                "x": int(x),
                "y": int(y),
                "w": int(right - x),
                "h": int(bottom - y),
                "source": _text(line["source"]),
                "target": _text(line["target"]) if line.get("target") else "",
                "flow": "ltr",
                "angle": angle,
                "bow": int(np.clip(round(-line.get("bow", 0) * 100), -60, 60)),
                "skew": int(np.clip(round(line.get("lean", 0) * 100), -60, 60)),
                "ink": "#000000",
                "paper": "#ffffff",
                "confidence": float(line.get("confidence", 0)),
            }
        )
    return {"suggestions": proposals, "regions": protected}


def _repeated_line(mask):
    """Find similar horizontal ink groups. Return native boundaries, never a reading."""
    import cv2 as cv
    import numpy as np

    x, y, w, h = cv.boundingRect(mask)
    if h < 12 or not 2 * h <= w <= 25 * h:
        return
    m = cv.resize(
        mask[y : y + h, x : x + w], (round(w * 48 / h), 48), interpolation=cv.INTER_AREA
    )
    m = cv.GaussianBlur(m, (5, 5), 1.3)
    width = m.shape[1]
    # Follow the leading shape at several widths to allow hand-drawn drift.
    seed = m[:, :32]
    if seed.std() < 25:
        return
    padded = np.pad(m, ((6, 6), (0, 0)))
    hits = np.zeros(width)
    for size in (26, 29, 32, 35, 38):
        corr = cv.matchTemplate(
            padded, cv.resize(seed, (size, 48)), cv.TM_CCOEFF_NORMED
        ).max(axis=0)
        hits[: len(corr)] = np.maximum(hits[: len(corr)], corr)
    peaks = np.flatnonzero(
        (hits >= 0.76) & (hits == cv.dilate(hits[:, None], np.ones((19, 1)))[:, 0])
    )
    if not 3 <= len(peaks) <= 18 or peaks[0] != 0:
        return
    step = np.diff(peaks)
    if step.min() < 32 or step.max() > step.min() * 1.55:
        return
    tail = width - peaks[-1]
    # The last group has no trailing space in the tight ink bounds.
    if not 0.65 * step[-1] <= tail <= 1.38 * step[-1]:
        return
    if step.max() > 150:
        return
    cuts = [round(int(p) * w / width) for p in peaks]
    cuts.append(
        w if tail < 1.17 * step[-1] else round((peaks[-1] + step[-1]) * w / width)
    )
    # Snap boundaries to nearby valleys before comparing the complete groups.
    for i in range(1, len(cuts)):
        if cuts[i] == w:
            continue
        radius = max(1, round(0.09 * step[min(i - 1, len(step) - 1)] * w / width))
        mid = cuts[i]
        cuts[i] = min(
            range(mid - radius, min(w, mid + radius + 1)),
            key=lambda p: (np.count_nonzero(mask[:, x + p]), abs(mid - p)),
        )
    tiles = []
    target_width = round(56 * np.median(step) / 48)
    for a, b in itertools.pairwise(cuts):
        seg = mask[y : y + h, x + a : x + b]
        left, top, sw, sh = cv.boundingRect(seg)
        if sh < h * 0.65 or sw < seg.shape[1] * 0.6:
            return
        tiles.append(
            cv.resize(seg[top : top + sh, left : left + sw], (target_width, 56))
        )
    blurred = [cv.GaussianBlur(tile.astype("float32"), (7, 7), 1.6) for tile in tiles]
    total = np.sum(blurred, axis=0)
    for tile in blurred:
        reference = (total - tile) / (len(tiles) - 1)
        if (
            tile.std() < 25
            or reference.std() < 25
            or cv.matchTemplate(tile, reference, cv.TM_CCOEFF_NORMED)[0, 0] < 0.65
        ):
            return
    return [int(x + c) for c in cuts]


def _fragment_outline(width, height, left_by_row):
    """Trace separate right-edge notches with one transition row on each side."""
    edge = width - 1
    bands = []
    for y, left in enumerate(left_by_row):
        if left >= width:
            continue
        if left < 4:
            return None
        # A horizontal transition is still part of the filled polygon. Leave
        # room for both transitions before reopening a column between marks.
        if bands and y - bands[-1][1] <= 2:
            start, _, narrow = bands[-1]
            bands[-1] = (start, y, min(narrow, left - 1))
        else:
            bands.append((y, y, left - 1))
    if not bands:
        return None
    if len(bands) > 7:
        # Keep the existing conservative outline within the 32-vertex limit.
        bands = [(bands[0][0], bands[-1][1], min(b[2] for b in bands))]
    vertices = [(0, 0)]
    if bands[0][0] > 0:
        vertices.append((edge, 0))
    for start, end, narrow in bands:
        if start:
            vertices.append((edge, start - 1))
        vertices.extend([(narrow, max(0, start - 1)), (narrow, min(height - 1, end + 1))])
        if end < height - 1:
            vertices.append((edge, end + 1))
    if bands[-1][1] < height - 1:
        vertices.append((edge, height - 1))
    vertices.append((0, height - 1))
    return [point for point, _ in itertools.groupby(vertices)]


def _unselected_groups(columns, cuts):
    """Bound the warning to one horizontal span per complete group."""
    spans = []
    # Include the margins of the actual repair, even if a cut overhangs it.
    boundaries = [0, *cuts[1:-1], len(columns)]
    for group, (left, right) in enumerate(itertools.pairwise(boundaries), 1):
        segment = columns[left:right]
        count = sum(segment)
        if count:
            start = next(i for i, n in enumerate(segment) if n)
            stop = len(segment) - next(i for i, n in enumerate(reversed(segment)) if n)
            spans.append([group, left + start, left + stop, count])
    return spans


def _protect_partial(row, mask, cuts):
    """Offer a smaller repair and paint region, preserving every complete ink core."""
    import cv2 as cv
    import numpy as np

    from said.print_studio import _stencil

    if (
        row.get("background") != "strokes"
        or not row.get("strokes")
        or row.get("shape", "rect") != "rect"
        or row.get("polygon")
        or row.get("repair_lines")
    ):
        return None
    h, w = mask.shape
    cut = cuts[-1]
    tolerance = max(2, round((cut - cuts[-2]) * 0.08))
    # A trailing component must reach the right edge, close to the estimated
    # period boundary. Never sever a connected stroke to make the groups fit.
    _, labels = cv.connectedComponents(mask)
    ids = np.unique(labels[:, -1])
    ids = ids[ids > 0]
    if not ids.size:
        return None
    tail = np.isin(labels, ids)
    y, x = np.nonzero(tail)
    if abs(int(x.min()) - cut) > tolerance:
        return None
    kept = (mask > 0) & ~tail
    if not kept.any():
        return None
    end = int(np.nonzero(kept)[1].max()) + 1
    if abs(end - cut) > tolerance:
        return None
    points = [p for p in row["strokes"] if kept[p[1], p[0]]]
    if not points or len(points) == len(row["strokes"]):
        return None
    # Reserve one pixel for the repair fringe. An overlapping bounding
    # column can still be separated with a notch above or below the last stroke.
    width = min(w, end + 1)
    change = {"w": width, "strokes": points}
    if x.min() >= width:
        return change
    left_by_row = np.full(h, width, dtype=np.int32)
    np.minimum.at(left_by_row, y, x)
    vertices = _fragment_outline(width, h, left_by_row.tolist())
    if not vertices:
        return None
    change.update(
        shape="polygon",
        polygon=[[1000 * (u + 0.5) / width, 1000 * (v + 0.5) / h] for u, v in vertices],
    )
    area = np.asarray(_stencil({**row, **change})) > 0
    if np.any(kept[:, :width] & ~area) or np.any(tail[:, :width] & area):
        return None
    return change


def line_readings(raw, row, reader):
    """Offer independent OCR readings, keeping scores attached to their own view."""
    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    from said.print_studio import _stencil

    from .print_lettering import _paper_ink, stroke_mask
    from .texture_layout import _text

    w, h = row["w"], row["h"]
    check(w * h <= 1_000_000 and max(w, h) <= 4096 and w <= 64 * h)
    crop = _reading_crop(raw, row)
    paper = row.get("paper", "#ffffff")
    stencil = _stencil(row)
    rgb = np.array(crop)
    if stencil is not None:
        rgb[np.asarray(stencil) == 0] = ImageColor.getrgb(paper)
    choices = {}

    def read(view, pixels):
        text, confidence = reader.recognize(pixels)
        text = text.strip()
        if not text or len(text) > 256 or not 0 <= confidence <= 1:
            return
        try:
            _text(text)
        except ValueError:
            return
        if text not in choices or confidence > choices[text]["confidence"]:
            choices[text] = {"source": text, "confidence": confidence, "view": view}

    read("original", rgb)
    if row.get("strokes"):
        marks, _ = stroke_mask(
            crop, paper, row["strokes"], stencil=stencil, expand=False
        )
        mask = np.asarray(marks)
    else:
        mask = _paper_ink(rgb, ImageColor.getrgb(paper)).astype("uint8") * 255

    def black_on_white(ink):
        return cv.cvtColor(255 - ink, cv.COLOR_GRAY2RGB)

    if 0 < np.count_nonzero(mask) < 0.85 * w * h:
        ink = np.pad(mask, max(1, round(h * 0.08)))
        read("marks", black_on_white(ink))
        # Flood from the padded border. Only enclosed paper can represent
        # the body of outlined letters. Keep this hypothesis separate.
        flooded = ink.copy()
        cv.floodFill(flooded, None, (0, 0), 255)
        inside = 255 - flooded
        if np.count_nonzero(inside) >= 0.08 * w * h:
            read("inside", black_on_white(inside))
            height, width = inside.shape
            for view, shear in (("left", -0.18), ("right", 0.18)):
                offset = int(abs(shear) * height)
                transform = np.array(
                    [[1.0, shear, offset if shear < 0 else 0], [0.0, 1.0, 0.0]]
                )
                warped = cv.warpAffine(inside, transform, (width + offset, height))
                read(view, black_on_white(warped))
    results = list(choices.values())
    if results and (cuts := _repeated_line(mask)):
        # OCR only a real group. Cross-check it against a complete reading.
        # The expanded proposal is an inference, not an OCR confidence score.
        sample = mask[:, cuts[0] : cuts[1]]
        unit, score = reader.recognize(
            black_on_white(np.pad(sample, max(1, round(h * 0.08))))
        )
        unit = unit.strip()
        count = len(cuts) - 1
        if (
            1 <= len(unit) <= 6
            and unit.isalpha()
            and 0.65 <= score <= 1
            and any(unit in item["source"] for item in results)
            and unit * count not in choices
        ):
            # Require support from a disjoint sample, not the first group again.
            end = mask[:, cuts[max(1, count - 3)] : cuts[-1]]
            other, support = reader.recognize(
                black_on_white(np.pad(end, max(1, round(h * 0.08))))
            )
            if not (0.65 <= support <= 1 and unit in other):
                return results
            results.append(
                {
                    "view": "repeat",
                    "source": unit * count,
                    "unit": unit,
                    "cuts": cuts,
                    "partial": bool(mask[:, cuts[-1] :].any()),
                }
            )
            if results[-1]["partial"]:
                guard = _protect_partial(row, mask, cuts)
                if guard:
                    area = _stencil({**row, **guard})
                    results[-1]["edges"] = (
                        [guard["w"]] * h
                        if area is None
                        else np.count_nonzero(np.asarray(area), axis=1).tolist()
                    )
                    results[-1]["guard"] = guard
                    # Unselected ink can be background art. Never add it to
                    # the user's repair mask, even if it looks like a stroke.
                    width = guard["w"]
                    remaining = _paper_ink(rgb[:, :width], ImageColor.getrgb(paper))
                    remaining &= mask[:, :width] == 0
                    if area is not None:
                        remaining &= np.asarray(area) > 0
                    spans = _unselected_groups(
                        np.count_nonzero(remaining, axis=0).tolist(), cuts
                    )
                    if spans:
                        results[-1]["unselected"] = spans
    return results


def vertical_reading(raw, row, reader):
    """Reflow a confirmed vertical bubble to horizontal, rightmost column first."""
    return _columns(_reading_crop(raw, row), row, reader, alternatives=True)


def _reading_crop(raw, row):
    x, y, w, h = [row[k] for k in ("x", "y", "w", "h")]
    with picture(raw) as image:
        check(
            4 <= w
            and 4 <= h
            and w * h <= 4_000_000
            and 0 <= x <= image.width - w
            and 0 <= y <= image.height - h
        )
        crop = image.crop((x, y, x + w, y + h)).convert("RGB")
    return crop


def _columns(crop, row, reader, *, alternatives=False):
    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    from .print_lettering import isolated_marks

    w = crop.width
    color = row.get("paper", "#ffffff")
    paper = ImageColor.getrgb(color)
    mask = np.array(isolated_marks(crop, color)) > 0
    rgb = np.array(crop)
    rgb[~mask] = paper

    def spans(projection, gap):
        edges = np.diff(np.r_[0, projection, 0])
        groups = []
        for start, end in zip(
            np.flatnonzero(edges == 1), np.flatnonzero(edges == -1), strict=True
        ):
            if groups and start - groups[-1][1] <= gap:
                groups[-1][1] = end
            else:
                groups.append([start, end])
        return groups

    cols = spans(mask.any(axis=0), max(1, round(w * 0.01)))
    check(1 <= len(cols) <= 16)
    readings = []
    for left, right in reversed(cols):
        width = right - left
        if width < 4:
            continue
        bands = spans(mask[:, left:right].any(axis=1), 0)
        # The repair mask grows ink by one pixel. Recover narrow gaps in
        # unusually tall runs without cutting ordinary glyphs into radicals.
        if any(end - start > 1.45 * width for start, end in bands):
            ink = np.abs(rgb[:, left:right].astype(np.int16) - paper).max(axis=2) > 48
            split = []
            for a, b in bands:
                if b - a > 1.45 * width:
                    pieces = spans(ink[a:b].any(axis=1), 0)
                    if len(pieces) > 1:
                        split.extend([[a + m, a + n] for m, n in pieces])
                        continue
                split.append([a, b])
            bands = split
        check(len(bands) <= 192)
        # Keep small detached radicals and punctuation attached within one character cell.
        cells = []
        for a, b in bands:
            if (
                cells
                and b - cells[-1][0] <= width * 1.12
                and a - cells[-1][1] < width * 0.3
            ):
                cells[-1][1] = b
            else:
                cells.append([a, b])
        check(1 <= len(cells) <= 64)
        glyphs = []
        upright = {}
        for a, b in cells:
            size = max(width, b - a) + 4
            tile = np.full((size, size, 3), paper, np.uint8)
            iy, ix = (size - b + a) // 2, (size - width) // 2
            tile[iy : iy + b - a, ix : ix + width] = rgb[a:b, left:right]
            # A continuous vertical vowel extender is horizontal in a horizontal run.
            # A separated dot (exclamation mark) prevents rotation.
            dark = cv.cvtColor(tile, cv.COLOR_RGB2GRAY) < 125
            _, _, gw, gh = cv.boundingRect(dark.astype("uint8"))
            if (
                len(cells) > 1
                and gh >= 0.65 * width
                and 0 < gw <= 0.25 * gh
                and cv.connectedComponents(dark.astype("uint8"))[0] == 2
            ):
                if alternatives:
                    upright[len(glyphs)] = cv.resize(
                        tile, (48, 48), interpolation=cv.INTER_CUBIC
                    )
                tile = cv.rotate(tile, cv.ROTATE_90_COUNTERCLOCKWISE)
            glyphs.append(cv.resize(tile, (48, 48), interpolation=cv.INTER_CUBIC))
        text, confidence = reader.recognize(np.hstack(glyphs))
        if text.strip():
            item = {"source": text.strip(), "confidence": float(confidence)}
            if upright:
                import re
                from unicodedata import normalize

                # A straight capital I in a Latin acronym can look exactly
                # like the Japanese vowel extender. Preserve both readings.
                if re.search(_said_display_copy['japanese.mixed_columns_5'], normalize("NFKC", text)):
                    alternate, score = reader.recognize(
                        np.hstack([upright.get(j, g) for j, g in enumerate(glyphs)])
                    )
                    if alternate.strip() and alternate.strip() != text.strip():
                        item["alternate"] = {
                            "source": alternate.strip(),
                            "confidence": float(score),
                        }
            readings.append(item)
    return readings
