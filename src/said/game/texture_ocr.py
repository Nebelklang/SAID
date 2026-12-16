"""Pinned PP-OCRv6 CPU inference and oriented line proposals for local texture overlays."""

import itertools
from pathlib import Path

from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes

# PaddlePaddle official ONNX small_det and medium_rec, 2026-06-18, Apache 2.0.
WEIGHTS = {
    "small_det/inference.onnx": "d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e",
    "medium_rec/inference.onnx": "9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba",
    "medium_rec/inference.yml": "991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129",
}


class Reader:
    def __init__(self, root, *, threads=None):
        import onnxruntime as ort
        import yaml

        opt = ort.SessionOptions()
        if threads is None:
            from ..runtime_tune.model_benchmark import active_threads
            threads = active_threads("pp-ocrv6", root) or 2
        if type(threads) is not int or not 1 <= threads <= 16:
            raise ValueError("invalid OCR threads")
        opt.intra_op_num_threads = threads

        def verified(name):
            data = read_stable_bytes(Path(root) / name, limit=80000000)
            if hash_bytes(data) != WEIGHTS[name]:
                raise ValueError(f"Unexpected PP-OCRv6 file: {name}")
            return data

        def load(name):
            return ort.InferenceSession(
                verified(name + "/inference.onnx"),
                opt,
                providers=["CPUExecutionProvider"],
            )

        self.rec = load("medium_rec")
        self.det = load("small_det")
        self.chars = (
            [""]
            + yaml.safe_load(verified("medium_rec/inference.yml"))["PostProcess"][
                "character_dict"
            ]
            + [" "]
        )

    def recognize(self, rgb):
        import cv2 as cv
        import numpy as np

        h, w = rgb.shape[:2]
        x = cv.resize(
            rgb[:, :, :3][:, :, ::-1],
            (min(3200, max(1, round(w * 48 / h))), 48),
            interpolation=cv.INTER_CUBIC,
        )
        inp = np.zeros((48, max(320, x.shape[1]), 3), np.float32)
        inp[:, : x.shape[1]] = x / 127.5 - 1
        a = self.rec.run(None, {"x": inp.transpose(2, 0, 1)[None]})[0][0]
        pairs = [
            (self.chars[i], max(float(a[j, i]) for j, _ in group))
            for i, group in itertools.groupby(
                enumerate(a.argmax(1)), key=lambda t: t[1]
            )
            if i
        ]
        return "".join(c for c, _ in pairs), round(
            float(np.mean([score for _, score in pairs])), 4
        ) if pairs else 0.0

    def read(self, rgb):
        return self.recognize(rgb)[0]

    def detect(self, rgb, s):
        import cv2 as cv
        import numpy as np

        h, w = rgb.shape[:2]
        x = cv.resize(
            rgb[:, :, :3][:, :, ::-1], (max(1, round(w * s)), max(1, round(h * s)))
        )
        x = (x.astype("f") / 255.0 - np.float32([0.485, 0.456, 0.406])) / np.float32(
            [0.229, 0.224, 0.225]
        )
        h, w = x.shape[:2]
        x = np.pad(x, ((0, -h % 32), (0, -w % 32), (0, 0)))
        m = self.det.run(None, {"x": x.transpose(2, 0, 1)[None]})[0][0, 0]
        return m[:h, :w]

    def proposals(self, rgb):
        import cv2 as cv
        import numpy as np

        s = min(4.0, 1536 / max(rgb.shape[:2]))
        heat = self.detect(rgb, s)
        contours = cv.findContours(
            (heat > 0.2).astype("uint8"), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_NONE
        )[0]
        lines = []
        for c in sorted(contours, key=cv.contourArea, reverse=True)[:96]:
            if cv.contourArea(c) < 12:
                continue
            (x, y), (w, h), angle = cv.minAreaRect(c)
            if w < h:
                w, h, angle = h, w, angle + 90
            if h < 2 or w < 1.35 * h or h / s < 2:
                continue
            angle = np.deg2rad((angle + 90) % 180 - 90)
            axes = np.array(
                [[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]]
            )
            pts = (c[:, 0] - [x, y]) @ axes.T
            # Robust line envelopes model foreshortening separately from bow.
            edges = []
            for u in np.linspace(-0.44, 0.44, 13):
                values = pts[np.abs(pts[:, 0] / w - u) < 0.05, 1]
                if len(values) >= 2:
                    edges.append((u, *np.percentile(values, [5, 95])))
            if len(edges) < 6:
                continue
            u, top, bot = np.array(edges).T
            mid = np.polyfit(u, (top + bot) * 0.5, 2)
            height = np.polyfit(u, bot - top, 1)
            hh = np.clip(np.polyval(height, [-0.5, 0.5]), h * 0.45, h * 1.1)
            center = np.polyval(mid, [-0.5, 0.5])
            half = np.maximum(hh * 0.87, 2.0)
            left, right = w / 2 + hh * 0.55
            quad = np.array(
                [
                    [-left, center[0] - half[0]],
                    [right, center[1] - half[1]],
                    [right, center[1] + half[1]],
                    [-left, center[0] + half[0]],
                ]
            )
            quad = (quad @ axes + [x, y]) / s
            bow = (
                float(np.clip(-mid[0] / 4 / np.mean(2 * half), -0.35, 0.35))
                if w > 3 * h
                else 0.0
            )
            if abs(bow) < 0.035:
                bow = 0.0
            size = (
                max(8, int(w / s + np.mean(hh) / s)),
                max(5, int(np.mean(half) * 2 / s)),
            )
            if size[0] > 4096 or size[1] > 1024:
                continue
            view = unwarp(rgb, quad, size, bow)
            text, score = self.recognize(view)
            if text.strip() and score >= 0.35:
                lines.append(
                    {
                        "id": len(lines),
                        "source": text,
                        "confidence": score,
                        "quad": quad.round(2).tolist(),
                        "bow": round(bow, 4),
                    }
                )
            if len(lines) >= 48:
                break
        return lines


def unwarp(rgb, quad, size, bow, start=0.0, end=1.0):
    import cv2 as cv
    import numpy as np

    w, h = size
    transform = cv.getPerspectiveTransform(
        np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]), np.float32(quad)
    )
    u, y = np.meshgrid(
        np.linspace(
            start, end, max(1, round(w * (end - start))), endpoint=False, dtype="f"
        ),
        np.arange(h, dtype="f") / h,
    )
    v = y + 4 * bow * u * (1 - u)
    coords = cv.perspectiveTransform(np.dstack((u, v)), transform)
    return cv.remap(rgb, coords, None, cv.INTER_CUBIC, borderMode=cv.BORDER_REPLICATE)
