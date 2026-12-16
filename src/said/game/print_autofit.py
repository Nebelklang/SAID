"""Bounded same-text registration for the existing Print Studio renderer."""

from math import isfinite


MAX_FIT_PIXELS = 128_000


def _loss(metrics):
    overlap, error, weakest = metrics
    if not all(map(isfinite, metrics)) or not (
        0 <= overlap <= 1 and 0 <= weakest <= 1 and 0 <= error <= 255
    ):
        raise ValueError("Invalid comparison")
    return 1 - overlap + error / 255 + 0.25 * (1 - weakest)


def _acceptable(initial, result):
    """No average gain may hide a lost letter or a worse foreground color."""
    overlap, error, weakest = result
    return (
        _loss(initial) - _loss(result) >= 0.005
        and overlap >= max(0.86, initial[0] - 0.005)
        and error <= min(20, initial[1] + 0.5)
        and weakest >= max(0.65, initial[2] - 0.02)
    )


def _refine(initial, seeds, measure, bounds, recolor, *, limit=84):
    """Use one fixed sample per parameter set and retain the best safe incumbent."""
    seen = set()
    best = None
    accepted = None
    baseline = None

    def try_style(style):
        nonlocal best, accepted, baseline
        key = tuple(sorted(style.items()))
        if key in seen or len(seen) >= limit:
            return
        seen.add(key)
        metrics = measure(style.copy())
        if metrics is None:
            return
        loss = _loss(metrics)
        if baseline is None:
            baseline = metrics
        if best is None or loss < best[0]:
            best = (loss, style, metrics)
        if _acceptable(baseline, metrics) and (accepted is None or loss < accepted[0]):
            accepted = (loss, style, metrics)

    try_style(initial)
    if baseline is None:
        raise ValueError("Missing baseline")
    if _loss(baseline) >= 0.005:
        for seed in seeds:
            try_style({**initial, **seed})
            if len(seen) >= limit or best[0] < 0.005:
                break
        for step in (6, 3, 1):
            if len(seen) >= limit or _loss(best[2]) < 0.005:
                break
            for field in ("angle", "width", "scale", "skew", "bow", "taper", "stroke"):
                if field not in initial:
                    continue
                lo, hi, _ = bounds[field]
                center = best[1]
                radius = max(1, step // 3) if field == "stroke" else step
                for direction in (-1, 1):
                    value = center[field] + radius * direction
                    if lo <= value <= hi:
                        try_style({**center, field: value})
            if len(seen) < limit:
                colors = recolor(best[1].copy())
                if colors:
                    try_style({**best[1], **colors})
    _, chosen, metrics = accepted or best
    return {
        "attempts": len(seen),
        "before": baseline,
        "after": metrics,
        "trial": chosen.copy(),
        "changes": {k: v for k, v in chosen.items() if v != initial[k]} if accepted else {},
    }


def _metrics(intersections, unions, mean_error):
    if not unions or len(intersections) != len(unions) or not sum(unions):
        raise ValueError("Empty comparison")
    tiles = [
        hit / area
        for hit, area in zip(intersections, unions, strict=True)
        if area >= 20
    ]
    return sum(intersections) / sum(unions), float(mean_error), min(tiles, default=0.0)

def _fit_translation(style, inspect, bounds):
    """Match the measured line, never the translated glyphs against source pixels."""
    base = inspect(style)
    if base is None:
        return style, None
    original, ratio, groups = base
    best, winner = style, original
    seen = set()
    for field in ("width", "scale"):
        low, high, _ = bounds[field]
        start = style[field]
        factor = ratio if field == "width" else 1 / ratio
        center = round(start * min(1.20, max(0.80, factor)))
        for value in (center, center - 1, center + 1, round((start + center) / 2)):
            if (field, value) in seen or value == start or not low <= value <= high:
                continue
            if abs(value - start) > start * 0.20:
                continue
            seen.add((field, value))
            candidate = {**style, field: value}
            data = inspect(candidate)
            if data is None:
                continue
            profile, _, count = data
            if (
                count == groups
                and profile["mean"] + 0.5 <= original["mean"]
                and profile["mean"] < winner["mean"]
                and profile["peak"] <= original["peak"]
                and all(abs(profile[k]) <= abs(original[k]) + 0.5 for k in (
                    "top", "bottom", "bow", "rise"
                ))
            ):
                best, winner = candidate, profile
    return best, {"before": original, "after": winner, "trials": len(seen)}


def auto_fit(raw, row):
    """Fit the original wording, then preview only confirmed improvements in translation."""
    from base64 import b64encode

    import cv2 as cv
    import numpy as np
    from PIL import ImageColor

    from said.print_studio import FONTS, check, picture, render

    from .print_analysis import (
        _match_style, _measurement, _png, _profile_bands, _profile_delta, _rgb,
    )
    from .print_lettering import HEIGHTS, STYLE

    from .print_trace import japanese_label

    text, target = row["source"], row["target"]
    japanese = japanese_label(text)
    check(
        row["flow"] == "ltr"
        and 2 <= len(text) <= 24
        and len(target) <= 48
        and all(s.strip() and s.isprintable() for s in (text, target))
        and (japanese or all(ord(c) <= 0x024F or c in "…„“”‚‘’–«»" for c in text))
        and row["w"] * row["h"] <= MAX_FIT_PIXELS
        and max(row["w"], row["h"]) <= 1400
        and row.get("shape", "rect") == "rect"
        and row.get("background", "solid") in ("solid", "restore")
        and row.get("opacity", 100) == 100
        and not any(row.get(k) for k in (
            "depth_x", "depth_y", "turns", "tracking", "inset", "repair_lines",
            "lighting", "ink_end", "print_finish", "type_band",
        ))
        and all(row.get(k, 100) == 100 for k in HEIGHTS)
    )
    facts, mask, patch = _measurement(raw, row, match_source=False)
    check(not facts["uncertain"] and patch.convert("RGBA").getextrema()[3] == (255, 255))
    check(min(cv.boundingRect(mask)[2:]) >= 10)
    original = np.asarray(patch.convert("RGB"), np.int16)
    paper = np.array(ImageColor.getrgb(facts["style"]["paper"]), np.int16)
    if row.get("background", "solid") == "solid":
        check(np.max(np.abs(paper - ImageColor.getrgb(row["paper"]))) <= 12)
    foreground = mask > 0
    threshold = max(35, float(np.percentile(abs(original - paper).max(axis=2), 99)) * 0.4)
    src = _png(patch)
    local = dict(row, x=0, y=0)
    # Repair exactly once for the search. Recheck the winning composition via
    # the normal export path before returning any settings to the editor.
    repaired = render(src, [local], layer="repair")
    sample = dict(local, background="overlay", target=text)
    initial = {k: row.get(k, STYLE[k][2]) for k in (
        "angle", "scale", "skew", "bow", "taper", "width"
    )}
    initial.update(font=row.get("font", "auto"), ink=row["ink"])
    hollow = row.get("hollow", False)
    if hollow or row.get("stroke") or facts["style"].get("stroke"):
        initial["stroke"] = row.get("stroke", 0)
        if not hollow:
            initial["outline"] = row.get("outline", "#000000")

    def rgb(blob, mode="RGB"):
        with picture(blob) as image:
            return np.array(image.convert(mode), np.int16)

    def evaluate(blob):
        pixels = rgb(blob)
        on = abs(pixels - paper).max(axis=2) >= threshold
        union = foreground | on
        groups = np.array_split(
            np.stack([foreground & on, union]), min(12, 2 * len(text)), axis=2
        )
        return _metrics(
            [int(group[0].sum()) for group in groups],
            [int(group[1].sum()) for group in groups],
            abs(original[union] - pixels[union]).mean(),
        )

    def proof(style):
        return render(repaired, [{**sample, **style}])

    def measure(style):
        try:
            return evaluate(proof(style))
        except (ValueError, OSError):
            return None

    def median(pixels):
        return _rgb(np.rint(np.median(pixels, axis=0)).astype("uint8"))

    def seeds():
        # Keep the user's color as a separate candidate, including for faces
        # not in the fast source recognizer (e.g. serif and book).
        estimate = facts["style"].copy()
        if hollow:
            estimate.pop("stroke", None)
        colors = {"ink": median(original[foreground])}
        if "outline" in initial and estimate.get("stroke"):
            colors = {"ink": estimate["ink"], "outline": median(original[foreground])}
        yield colors
        _match_style(text, mask, estimate)
        shape = {
            k: v for k, v in estimate.items()
            if k in initial and k not in ("ink", "outline")
        }
        yield shape
        yield {**shape, **colors}
        for font in FONTS:
            if font not in ("japanese", "korean", "chinese"):
                yield {**colors, "font": font}
                yield {**shape, **colors, "font": font}

    def recolor(style):
        # Only sample where corresponding opaque cores agree on their role.
        layer = rgb(render(repaired, [{**sample, **style}], layer="lettering"), "RGBA")
        changes = {}
        for role in ("ink", "outline"):
            if role not in style or (role == "outline" and not style["stroke"]):
                continue
            tone = ImageColor.getrgb(style[role])
            inside = (layer[:, :, 3] >= 245) & (abs(layer[:, :, :3] - tone).max(axis=2) <= 5)
            core = cv.erode(
                inside.astype("uint8"), np.ones((3, 3), np.uint8),
                borderType=cv.BORDER_CONSTANT, borderValue=0,
            )
            pixels = original[core > 0]
            if len(pixels) >= 24 and np.std(pixels, axis=0).max() <= 32:
                changes[role] = median(pixels)
        return changes

    def contour_proof(baseline=None):
        # This is fidelity of the traced edges, not accuracy on unseen glyphs.
        from .print_trace import derive
        from PIL import Image

        def compare(fine):
            layers, plan, _ = derive(patch, row, fine=fine)
            with picture(repaired) as paper_sample:
                canvas = paper_sample.convert("RGBA")
            for _, color, coverage in layers:
                canvas.paste(Image.new("RGBA", canvas.size, color), mask=coverage)
            replay = _png(canvas)
            return evaluate(replay), plan, replay

        score, plan, replay = compare(False)
        coarse = preview = None
        if not japanese and not row.get("trace"):
            try:
                trial, candidate, proof = compare(True)
                if (_acceptable(score, trial) and trial[0] >= score[0]
                        and trial[1] <= score[1] and trial[2] >= score[2]):
                    # Re-render at the export boundary before replacing a usable plan.
                    preview = render(src, [dict(candidate, x=0, y=0)])
                    coarse = score
                    score, plan, replay = trial, candidate, proof
            except (ValueError, OSError):
                pass  # A dense trace may exceed the polygon budget.
        if baseline is not None:
            check(_acceptable(baseline, score))
        else:
            check(score[0] >= .86 and score[1] <= 20 and score[2] >= .65)
        if preview is None:
            preview = render(src, [dict(plan, x=0, y=0)])
        return {
            "label": japanese,
            "source": b64encode(replay).decode("ascii"),
            "target": b64encode(preview).decode("ascii"),
            "score": score,
            **({"coarse": coarse} if coarse is not None else {}),
            "plan": plan,
            "reused": 0 if japanese else sum(c in text for c in target if not c.isspace()),
            "missing": "".join(dict.fromkeys(c for c in target if c not in text and not c.isspace())),
        }

    if japanese:
        return {"original": b64encode(src).decode("ascii"), "changes": {}, "trace": contour_proof()}

    report = _refine(initial, seeds(), measure, STYLE, recolor)
    trial = report.pop("trial")
    old, fitted = proof(initial), proof(trial)
    check(fitted == render(src, [{**local, **trial, "target": text}]))
    report.update(original=src, previous=old, proof=fitted)
    # A perfect source can still produce a translation with the wrong height.
    already_close = not report["changes"] and _loss(report["before"]) < 0.005
    if report["changes"] or already_close:
        try:
            final = trial
            if text != target:
                reference = _profile_bands(mask, trial)

                def inspect(settings):
                    if not reference:
                        return None
                    try:
                        blob = render(repaired, [{**sample, **settings, "target": target}])
                    except (ValueError, OSError):
                        return None
                    active = (abs(rgb(blob) - paper).max(axis=2) >= threshold).astype("uint8")
                    if not active.any():
                        return None
                    bands = _profile_bands(active, trial)
                    profile = _profile_delta(reference, bands)
                    if not profile:
                        return None
                    ratio = float(np.median([
                        (bottom - top + 1) / (b - t + 1)
                        for (top, bottom), (t, b) in zip(bands, reference, strict=True)
                    ]))
                    stats = cv.connectedComponentsWithStats(active, connectivity=8)[2]
                    groups = int((stats[1:, cv.CC_STAT_AREA] >= 5).sum())
                    return profile, ratio, groups

                final, report["line"] = _fit_translation(trial, inspect, STYLE)
            changes = {k: v for k, v in final.items() if v != initial[k]}
            if changes:
                output = render(src, [{**local, **changes}])
                check(output == render(repaired, [{**sample, **final, "target": target}]))
                report["target"] = output
                try:
                    report["current_target"] = render(src, [local])
                except (ValueError, OSError):
                    pass  # The proposed font can fix missing target glyphs.
            report["changes"] = changes
        except (ValueError, OSError):
            report["changes"] = {}
            report["target_failed"] = True
    if not report["changes"] and not already_close:
        try:
            report["trace"] = contour_proof(report["before"])
        except (ValueError, OSError):
            pass  # The conventional font comparison is still available.
    for key in ("original", "previous", "proof", "target", "current_target"):
        if key in report:
            report[key] = b64encode(report[key]).decode("ascii")
    return report
