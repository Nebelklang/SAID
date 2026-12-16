"""Passive checks for the separately provisioned Windows Layered Q4 worker.

No runner, model import, GPU probe or weight read. The host supplies its configured
model root and a trusted receipt from outside the output tree. The historical
worker does not produce that receipt. Its unbound results are not admissible.
"""

import ast
import hashlib
import io
import json
import math
import re
from email.parser import BytesHeaderParser
from pathlib import Path

from said.core.pack_catalog import plain_path
from said.core.texture_models import texture_presets
from said.review.files import read_stable_bytes

MODEL_ID = "qwen-image-layered-q4-k-m"
_WORKER = "8c03029041406c3d27ef9e96ebd3fbfe92113dfc684482e5ff5148c27a0e1e9a"
_PIPELINE = "1acc518f7b0c0d3263996a38164386abe6552af6ce7d4367b0e652c6d275e16f"
# Observed environment, not a minimum-version claim.
_RUNTIME = {
    "torch": ("2.12.0+cu132", "torch/lib/torch_cuda.dll"),
    "torchvision": ("0.27.1+cu132", "torchvision/_C.pyd"),
    "bitsandbytes": ("0.50.2", "bitsandbytes/libbitsandbytes_cuda132.dll"),
    "accelerate": ("1.15.0", "accelerate/big_modeling.py"),
    "diffusers": (
        "0.41.0",
        "diffusers/pipelines/qwenimage/pipeline_qwenimage_layered.py",
    ),
    "transformers": ("5.20.2", "transformers/models/qwen2_5_vl/modeling_qwen2_5_vl.py"),
    "gguf": ("0.19.0", "gguf/quants.py"),
    "pillow": ("13.0.0", "PIL/_imaging.cp312-win_amd64.pyd"),
    "numpy": ("2.5.4", "numpy/_core/_multiarray_umath.cp312-win_amd64.pyd"),
    "safetensors": ("0.8.0", "safetensors/_safetensors_rust.pyd"),
    "tokenizers": ("0.23.3", "tokenizers/tokenizers.pyd"),
    "huggingface_hub": ("1.33.0", "huggingface_hub/file_download.py"),
}
_SETTINGS = {
    "steps": 50,
    "requested_layers": 4,
    "returned_layers": 4,
    "resolution": 640,
    "seed": 777,
    "true_cfg_scale": 4.0,
}
_LAYERS = tuple(f"layer_{i:02d}.png" for i in range(4))
_OUTPUTS = (*_LAYERS, "recomposed.png", "layers.json")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _plain(path, directory=False):
    path = Path(path)
    _check(
        path.is_absolute()
        and not path.drive.startswith("\\\\")
        and ".." not in path.parts
        and all(
            ":" not in part and not part.endswith((" ", ".")) for part in path.parts[1:]
        ),
        "unsafe local path",
    )
    for parent in reversed(path.parents):
        plain_path(parent, directory=True)
    stat = plain_path(path, directory=directory)
    if not directory:
        _check(stat.st_size > 0 and stat.st_nlink == 1, "empty or linked file")
    return stat


def _read(path, limit=1024 * 1024):
    _plain(path)
    data = read_stable_bytes(path, limit=limit)
    _plain(path)
    return data


def _preset():
    return next(row for row in texture_presets() if row["id"] == MODEL_ID)


def _captions(worker):
    _check(Path(worker).suffix == ".py", "invalid worker path")
    data = _read(worker)
    _check(_sha(data) == _WORKER, "unknown worker")
    for node in ast.parse(data).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "CAPTIONS" for t in node.targets
        ):
            captions = ast.literal_eval(node.value)
            _check(isinstance(captions, dict) and bool(captions), "missing captions")
            return captions
    raise ValueError("missing captions")


def _runtime(venv):
    _plain(venv / "Scripts/python.exe")
    cfg = _read(venv / "pyvenv.cfg").decode()
    _check("version = 3.12.1" in cfg.splitlines(), "unsupported interpreter")
    home = next(
        (line[7:] for line in cfg.splitlines() if line.startswith("home = ")), None
    )
    _check(home, "missing interpreter home")
    _plain(Path(home) / "python312.dll")
    _plain(Path(home) / "python.exe")
    site = venv / "Lib/site-packages"
    for name, (version, module) in _RUNTIME.items():
        meta = BytesHeaderParser().parsebytes(
            _read(site / f"{name}-{version}.dist-info/METADATA")
        )
        _check(
            meta.get("Name", "").lower().replace("-", "_") == name
            and meta.get("Version") == version,
            "dependency mismatch",
        )
        _plain(site / module)
        if name == "diffusers":
            _check(_sha(_read(site / module)) == _PIPELINE, "unknown pipeline")
    for module in (
        "torch/_C.cp312-win_amd64.pyd",
        "gguf/gguf_reader.py",
        "diffusers/models/transformers/transformer_qwenimage.py",
        "diffusers/models/autoencoders/autoencoder_kl_qwenimage.py",
        "diffusers/quantizers/gguf/gguf_quantizer.py",
        "transformers/models/qwen2_vl/processing_qwen2_vl.py",
    ):
        _plain(site / module)


def _model(root):
    preset = _preset()
    for item in preset["files"]:
        path = root / item["filename"]
        _check(_plain(path).st_size == item["size"], "model file size mismatch")
        if path.suffix not in {".gguf", ".safetensors"}:
            _check(
                _sha(_read(path, 16 * 1024 * 1024)) == item["sha256"],
                "model data mismatch",
            )


def layered_preflight(root, venv, worker):
    """Pass configured_texture_model(MODEL_ID) as root. No discovery or implicit fallback."""
    issues = []
    captions = 0
    for label, path, check in (
        ("model", root, _model),
        ("runtime", venv, _runtime),
        ("worker", worker, _captions),
    ):
        try:
            if not path:
                raise ValueError("not configured")
            result = check(Path(path))
            if label == "worker":
                captions = len(result)
        except (OSError, ValueError, SyntaxError, TypeError):
            issues.append(label)
    return {
        "model_id": MODEL_ID,
        "revision": _preset()["revision"],
        "static_ok": not issues,
        "blocked": issues,
        "known_captions": captions,
        "weights_verified": False,
        "execution_allowed": False,
    }


def _size(size):
    ratio = size[0] / size[1]
    width = math.sqrt(_SETTINGS["resolution"] ** 2 * ratio)
    return (round(width / 32) * 32, round(width / ratio / 32) * 32)


def _png(data, expected=None):
    from PIL import Image

    _check(
        data.startswith(b"\x89PNG\r\n\x1a\n")
        and data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"),
        "invalid PNG container",
    )
    try:
        return _decode_png(data, expected)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid PNG data") from exc


def _decode_png(data, expected):
    from PIL import Image

    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        _check(
            im.mode == "RGBA"
            and im.n_frames == 1
            and max(im.size) <= 8192
            and im.width * im.height <= 16777216,
            "invalid RGBA PNG",
        )
        if expected is not None:
            _check(im.size == expected, "wrong layer size")
        im.verify()
    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        im.load()
        _check(im.getchannel("A").getextrema()[1] > 0, "empty alpha")
        return im.copy()


def validate_layered_result(source, output_root, worker, *, receipt):
    """Check the worker's actual folder format against trusted, independently supplied run evidence.

    Receipt hashes must be recorded by the host at execution, never inferred
    from layers.json or accepted from a model. Structural checks do not certify
    visual separation, model execution or correspondence to original pixels.
    """
    from PIL import Image

    source = Path(source)
    output_root = Path(output_root)
    _plain(output_root, directory=True)
    _check(
        source.suffix.lower() == ".png" and not source.is_relative_to(output_root),
        "invalid source path",
    )
    name = source.name.split("__", 1)[0]
    _check(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name) and "__" in source.name,
        "invalid source name",
    )
    captions = _captions(worker)
    _check(name in captions, "worker has no caption for this source")
    folder = output_root / name
    _plain(folder, directory=True)
    _check(
        {p.name for p in folder.iterdir()} == set(_OUTPUTS),
        "unexpected or missing output",
    )
    preset = _preset()
    _check(
        isinstance(receipt, dict)
        and receipt.get("model_id") == MODEL_ID
        and receipt.get("revision") == preset["revision"]
        and receipt.get("model_files")
        == {f["filename"]: f["sha256"] for f in preset["files"]}
        and receipt.get("worker_sha256") == _WORKER,
        "unbound model or worker",
    )
    hashes = receipt.get("outputs")
    _check(
        isinstance(hashes, dict) and set(hashes) == set(_OUTPUTS),
        "missing output binding",
    )

    def bound(filename):
        data = _read(
            folder / filename, 65536 if filename == "layers.json" else 16 * 1024 * 1024
        )
        _check(_sha(data) == hashes[filename], "changed output")
        return data

    data = _read(source, 64 * 1024 * 1024)
    _check(receipt.get("source_sha256") == _sha(data), "source hash mismatch")
    original = _png(data)
    size = _size(original.size)
    meta = json.loads(bound("layers.json"))
    _check(
        isinstance(meta, dict)
        and meta.get("source") == str(source)
        and meta.get("caption") == captions[name],
        "source mismatch",
    )
    _check(
        min(size) > 0
        and max(size) <= 8192
        and meta.get("source_size") == list(original.size)
        and meta.get("layer_size") == list(size),
        "wrong dimensions",
    )
    _check(
        all(meta.get(k) == v for k, v in _SETTINGS.items()),
        "unexpected worker settings",
    )
    composite = Image.new("RGBA", size)
    for filename in _LAYERS:
        layer = _png(bound(filename), size)
        if filename != _LAYERS[0]:
            _check(layer.getchannel("A").getextrema()[0] < 255, "opaque foreground")
        composite = Image.alpha_composite(composite, layer)
    _check(
        _png(bound("recomposed.png"), size).tobytes() == composite.tobytes(),
        "recomposition mismatch",
    )
    return {
        "model_id": MODEL_ID,
        "source_sha256": receipt["source_sha256"],
        "layer_size": list(size),
        "layer_count": len(_LAYERS),
        "structural_ok": True,
        "visual_review_required": True,
    }
