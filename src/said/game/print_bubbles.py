"""Conservative page-level grouping of OCR hypotheses, without applying edits."""

from said.print_studio import picture

from .print_analysis import _columns


def group_lines(raw, lines, *, singles=None):
    """Merge closely stacked lines only across a bright, uninterrupted gap."""
    import numpy as np

    with picture(raw) as image:
        luma = np.asarray(image.convert("L"))
    def light_paper(x, y, w, h):
        # A bold shout can be mostly ink. Only accept that exception on a
        # light rim with a real mix of dark ink and near-white paper.
        pad = max(2, min(5, round(h / 10)))
        if min(x, y, luma.shape[1] - x - w, luma.shape[0] - y - h) < pad:
            return False
        body = luma[y:y+h, x:x+w]
        rim = np.concatenate([a.ravel() for a in (
            luma[y-pad:y, x:x+w], luma[y+h:y+h+pad, x:x+w],
            luma[y:y+h, x-pad:x], luma[y:y+h, x+w:x+w+pad])])
        return (np.mean(rim >= 218) >= 0.74 and np.mean(body >= 226) >= 0.40
                and np.mean(body < 90) >= 0.04)

    chains = []
    for item in sorted(lines, key=lambda r: (r["y"], r["x"])):
        x, y, w, h = [item[k] for k in ("x", "y", "w", "h")]
        if abs(item["angle"]) > 7 or item["confidence"] < 0.65:
            continue
        if np.median(luma[y : y + h, x : x + w]) < 205 and not (
            item["confidence"] >= 0.92 and light_paper(x, y, w, h)
        ):
            continue
        candidates = []
        for chain in chains:
            last = chain[-1]
            a, b, c, d = [last[k] for k in ("x", "y", "w", "h")]
            left, right = max(x, a), min(x + w, a + c)
            gap = y - b - d
            if (
                len(chain) >= 8
                or not -0.20 * min(d, h) <= gap <= 1.2 * max(h, d)
                or max(h, d) > 1.9 * min(h, d)
                or right - left < 0.55 * min(w, c)
                or abs(x + w / 2 - a - c / 2) > 0.35 * max(w, c)
            ):
                continue
            if gap > 0:
                band = luma[b + d : y, left:right]
                if (band > 210).mean(axis=1).min() < 0.75:
                    continue
            candidates.append(chain)
        if len(candidates) == 1:
            candidates[0].append(item)
        else:
            chains.append([item])
    groups = []
    for chain in chains:
        source = " ".join(line["source"] for line in chain)
        if len(source) > 256:
            continue
        destination = groups
        if len(chain) == 1:
            line = chain[0]
            if (singles is None or line["confidence"] < 0.92 or abs(line["angle"]) > 4
                    or line["w"] < 1.5 * line["h"] or not any(c.isalpha() for c in source)
                    or not light_paper(*(line[k] for k in ("x", "y", "w", "h")))):
                continue
            destination = singles
        margin = max(2, round(min(r["h"] for r in chain) * 0.22))
        x = max(0, min(r["x"] for r in chain) - margin)
        y = max(0, min(r["y"] for r in chain) - margin)
        right = min(luma.shape[1], max(r["x"] + r["w"] for r in chain) + margin)
        bottom = min(luma.shape[0], max(r["y"] + r["h"] for r in chain) + margin)
        destination.append(
            _group(
                x, y, right - x, bottom - y, source, min(r["confidence"] for r in chain)
            )
        )
    return groups


def _group(x, y, w, h, text, confidence):
    return {
        "x": int(x),
        "y": int(y),
        "w": int(w),
        "h": int(h),
        "flow": "ltr",
        "source": text,
        "target": "",
        "background": "marks",
        "paper": "#ffffff",
        "ink": "#111111",
        "font": "comic",
        "scale": 90,
        "confidence": float(confidence),
    }


def specialize(raw, result, reader, medium, direction):
    """Treat the shelf label as a prior. Keep alternative readings editable."""
    import numpy as np
    from PIL import Image

    with picture(raw) as image:
        page = image.convert("RGB")
    small = np.asarray(page.resize((128,128), Image.Resampling.BOX))
    color = float((np.ptp(small, axis=2)>24).mean()) > .012
    lines = result["suggestions"]
    columns = medium == "manga" or direction == "rtl" or any(
        row["h"] > 1.65 * row["w"] or any("\u3040" <= ch <= "\u30ff" for ch in row["source"])
        for row in lines)
    vertical = vertical_bubbles(raw, reader) if columns else []
    groups = result["groups"]
    # Prefer confirmed columns over groups covering the same characters.
    def same(a,b):
        area = 1
        for axis,size in (("x","w"),("y","h")):
            area *= max(0,min(a[axis]+a[size],b[axis]+b[size])-max(a[axis],b[axis]))
        return area > .5 * min(a["w"]*a["h"], b["w"]*b["h"])
    if medium=="picturebook":
        # Captions need not be inside bubbles. Keep separate lines and typography.
        groups.clear()
        result["singles"]=[]
    groups[:] = [g for g in groups if not any(same(g,v) for v in vertical)]
    groups.extend(vertical)
    rtl = direction=="rtl"
    def order(row):
        return row["y"]//max(1,page.height//24), -row["x"] if rtl else row["x"]
    for rows in (groups,lines,result["singles"]):
        rows.sort(key=order)
        for row in rows:
            x,y,w,h = (row[k] for k in ("x","y","w","h"))
            # Sample only the local paper. A colour page can have white bubbles.
            tile = np.asarray(page.crop((x,y,x+w,y+h)).resize((48,48), Image.Resampling.BOX))
            border = np.concatenate((tile[0],tile[-1],tile[:,0],tile[:,-1])).astype(float)
            paper = np.median(border,axis=0)
            uniform = np.mean(np.max(np.abs(border-paper),axis=1)<17)>.80
            if medium=="picturebook":
                row["font"]="auto"
            elif uniform and paper.min() > 205 and w*h <= 1_000_000:
                from .print_lettering import source_style

                # Save the resolved face so layout, proofs and exports agree.
                family = source_style(page.crop((x,y,x+w,y+h)), "#ffffff", row["source"])
                if family != "auto":
                    row["font"] = family
            if uniform:
                row["paper"]="#%02x%02x%02x"%tuple(map(int,paper))
                row["ink"]="#ffffff" if paper.mean()<118 else "#111111"
                if paper.min()>205:
                    row["background"]="marks"
                else:
                    row["background"]="restore"
            else:
                row["background"]="restore"
    result["profile"]={"medium":medium,"color":color,"vertical":[i for i,row in enumerate(groups)
                       if any(row is v for v in vertical)],"rtl":rtl}


def vertical_bubbles(raw, reader):
    """Search for enclosed light bubbles, then read the unscaled original columns."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    with picture(raw) as original:
        image = original.convert("RGB")
    reduced = image.convert("L")
    reduced.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    sx, sy = image.width / reduced.width, image.height / reduced.height
    _, labels, stats, _ = cv.connectedComponentsWithStats(
        (np.asarray(reduced) > 224).astype("uint8"), connectivity=4
    )
    proposals = []
    attempts = 0
    for i in np.argsort(stats[1:, 4])[::-1][:64] + 1:
        x, y, w, h, area = map(int, stats[i])
        if (
            min(w, h) < 38
            or area < 0.54 * w * h
            or area > reduced.width * reduced.height * 0.18
        ):
            continue
        inverse = (labels[y : y + h, x : x + w] != i).astype("uint8")
        _, islands, parts, _ = cv.connectedComponentsWithStats(inverse, connectivity=8)
        ids = [
            j
            for j, s in enumerate(parts[1:], 1)
            if s[0] > 0
            and s[1] > 0
            and s[0] + s[2] < w
            and s[1] + s[3] < h
            and s[4] > 9
        ]
        inner = parts[ids]
        if not 3 <= len(inner) <= 260:
            continue
        ix, iy, iw, ih, _ = np.asarray(inner).T
        pad = max(4, round(np.median(ih) * 0.40))
        a = max(0, round((x + ix.min() - pad) * sx))
        b = max(0, round((y + iy.min() - pad) * sy))
        c = min(image.width, round((x + (ix + iw).max() + pad) * sx))
        d = min(image.height, round((y + (iy + ih).max() + pad) * sy))
        if d - b < 0.6 * (c - a) or (c - a) * (d - b) > 2000000:
            continue
        if attempts >= 20:
            break
        attempts += 1
        try:
            # Exclude marks from an adjoining bubble, even inside the same bounding box.
            selected = cv.dilate(
                np.isin(islands, ids).astype(np.uint8), np.ones((3, 3), np.uint8)
            )
            stencil = Image.fromarray(selected * 255).resize(
                (
                    round((x + w) * sx) - round(x * sx),
                    round((y + h) * sy) - round(y * sy),
                ),
                Image.Resampling.NEAREST,
            )
            crop = Image.new("RGB", (c - a, d - b), "white")
            crop.paste(
                image.crop((a, b, c, d)),
                mask=stencil.crop(
                    (
                        a - round(x * sx),
                        b - round(y * sy),
                        c - round(x * sx),
                        d - round(y * sy),
                    )
                ),
            )
            columns = _columns(crop, {}, reader)
        except ValueError:
            continue
        text = "".join(col["source"] for col in columns)
        if not 2 <= len(text) <= 256 or any(ord(char) < 32 for char in text):
            continue
        score = min(col["confidence"] for col in columns)
        if score < 0.65 or not any(
            "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" for ch in text
        ):
            continue
        proposals.append(_group(a, b, c - a, d - b, text, score))
    return sorted(
        proposals, key=lambda r: (r["y"] // max(1, image.height // 8), -r["x"])
    )
