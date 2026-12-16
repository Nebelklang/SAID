"""One CLI-bound local texture. Browser requests never carry a path."""
import io
import json
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

from said.core.provenance import hash_bytes
from said.review.files import read_stable_bytes
from .workspaces import local_path, plain

IMAGE_LIMIT = 64 << 20


def _file(value):
    if str(value).startswith(("//", "\\\\")):
        raise ValueError("Select local texture files")
    path = plain(Path(value))
    if not path.is_file():
        raise ValueError("Texture input is not a file")
    return path


class TexturePreview:
    def __init__(self, args, root):
        self.image, self.table = map(_file, args.texture)
        self.language = args.texture_language
        self.models = args.texture_models
        if self.models and (str(self.models).startswith(("//", "\\\\")) or not plain(self.models).is_dir()):
            raise ValueError("Select a local OCR model directory")
        self.font = _file(args.texture_font) if args.texture_font else None
        self.layout = _file(args.texture_layout) if args.texture_layout else None
        self.root = root
        self.lock = Lock()
        self.result = None
        self.files = {}
        self.pins = self._pins()

    def _pins(self):
        image = read_stable_bytes(_file(self.image), limit=IMAGE_LIMIT)
        table = read_stable_bytes(_file(self.table), limit=1 << 20)
        values = json.loads(table.decode("utf-8-sig"))
        if not isinstance(values, dict) or not values or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
            raise ValueError("Expected a nonempty translation table")
        layout = hash_bytes(read_stable_bytes(_file(self.layout), limit=1 << 20)) if self.layout else None
        font = hash_bytes(read_stable_bytes(_file(self.font), limit=IMAGE_LIMIT)) if self.font else None
        return hash_bytes(image), hash_bytes(table), layout, font

    def describe(self):
        return {"name": self.image.name, "table": self.table.name, "language": self.language,
                "state": self.result or ("working" if self.lock.locked() else "ready")}

    def render(self):
        if not self.lock.acquire(blocking=False):
            return self.describe()
        try:
            if self.result in (None, "model"):
                self.result = None
                self.result = self._render()
        except ImportError:
            self.result = "unavailable"
        except (ValueError, RuntimeError, OSError, TypeError, KeyError) as exc:
            self.result = "model" if "PP-OCR" in str(exc) or "texture extra" in str(exc) else "failed"
        finally:
            self.lock.release()
        return self.describe()

    def _render(self):
        from said.game.texture_layout import run

        if self._pins() != self.pins:
            return "changed"
        # Let the user fix a missing saved model without restarting the session.
        from said.core.model_setup import configured_texture_model

        try:
            models = self.models or configured_texture_model("pp-ocrv6")
        except (OSError, ValueError):
            return "model"
        if not models:
            return "model"
        project = local_path(self.root, "texture-" + uuid4().hex)
        project.mkdir(mode=0o700, exist_ok=False)
        output = project / "layers"
        result = run(SimpleNamespace(image=self.image, translations=self.table, language=self.language,
                                     models=models, font=self.font, output=output,
                                     provider=None, assistant=None, layout=self.layout, svg=True))
        if (self._pins() != self.pins or result["source_sha256"] != self.pins[0]
                or result.get("translations_sha256") != self.pins[1]
                or result.get("layout_sha256") != self.pins[2]):
            return "changed"
        if not result.get("ok") or result["status"] != "preview":
            return "review"
        self.files = {name: (local_path(output, name + ".png"), result["layers"][name])
                      for name in ("repair", "text")}
        self.files["svg"] = local_path(output, "preview.svg"), result["svg"]["sha256"]
        return "preview"

    def _finished_texture(self):
        import numpy as np
        from PIL import Image
        from said.core.png_mark import mark_png, read_png

        repair = self.asset("repair")
        settings = read_png(repair)["settings"]
        with Image.open(io.BytesIO(self.asset("original"))) as original:
            composite = original.convert("RGBA")
            for data in (repair, self.asset("text")):
                with Image.open(io.BytesIO(data)) as layer:
                    composite.alpha_composite(layer.convert("RGBA"))
            edited = np.any(np.asarray(original) != np.asarray(composite), axis=2)
            payload = io.BytesIO()
            composite.save(payload, format="PNG")
            return mark_png(payload.getvalue(), dict(settings, layer="composite"), mask=edited)

    def asset(self, name):
        if self.result != "preview":
            raise KeyError(name)
        if name == "result":
            with self.lock:
                return self._finished_texture()
        if name == "original":
            from PIL import Image

            raw = read_stable_bytes(_file(self.image), limit=IMAGE_LIMIT)
            if hash_bytes(raw) != self.pins[0]:
                raise ValueError("Changed texture")
            with Image.open(io.BytesIO(raw)) as image:
                buf = io.BytesIO()
                image.convert("RGBA").save(buf, format="PNG")
                return buf.getvalue()
        path, pin = self.files[name]
        raw = read_stable_bytes(_file(path), limit=128 << 20)
        if hash_bytes(raw) != pin:
            raise ValueError("Changed preview")
        return raw
