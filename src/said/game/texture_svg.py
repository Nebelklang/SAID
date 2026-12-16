"""Portable native-resolution layers for the existing verified lettering preview."""

from base64 import b64encode
from collections import defaultdict
from io import BytesIO
from xml.sax.saxutils import escape


class Lettering:
    """Encode the final projected coverage without a font dependency."""

    def __init__(self):
        self.lines = []
        self.boxes = []
        self.remaining = 250_000

    def add(self, target, region, alpha, pixels):
        import numpy as np

        top, left = (int(axis.start) for axis in region)
        paths = defaultdict(list)
        color = None
        for y in np.flatnonzero(alpha.any(axis=1)):
            row = alpha[y]
            edges = np.flatnonzero(row[1:] != row[:-1]) + 1
            start = 0
            for end in (*edges, len(row)):
                opacity = int(row[start])
                if opacity:
                    if color is None:
                        color = bytes(pixels[y, start, :3]).hex()
                    if self.remaining == 0:
                        raise ValueError("Too many SVG runs. Render without --svg")
                    self.remaining -= 1
                    length = int(end - start)
                    paths[opacity, bytes(pixels[y, start, :3]).hex()].append(
                        f"M{left + start} {top + y}h{length}v1h-{length}z"
                    )
                start = end
        if not paths:
            raise ValueError("Empty SVG lettering")
        elements = "".join(
            f'<path {fill}fill-opacity="{value / 255:.8f}" d="{"".join(runs)}"/>'
            for (value, tone), runs in sorted(paths.items())
            for fill in (("" if tone == color else f'fill="#{tone}" '),)
        )
        self.boxes.append((left, top, alpha.shape[1], alpha.shape[0]))
        self.lines.append(
            f'<g id="line-{len(self.lines)}" fill="#{color}"><title>{escape(target)}</title>{elements}</g>'
        )

    def verify(self, document, expected):
        """Check only our generated native-resolution SVG subset. Never load user SVG."""
        import re
        import xml.etree.ElementTree as ET
        from base64 import b64decode

        import numpy as np
        from PIL import Image

        def require(condition):
            if not condition:
                raise ValueError("SVG layer verification failed")

        root = ET.fromstring(document)
        w, h = expected.size
        require(
            root.tag == "{http://www.w3.org/2000/svg}svg"
            and len(root.attrib) == 3
            and root.get("viewBox") == f"0 0 {w} {h}"
            and root.get("width") == str(w)
            and root.get("height") == str(h)
        )
        require(
            [group.get("id") for group in root] == ["Original", "Repair", "Lettering"]
        )

        for layer in root:
            require(layer.tag == "{http://www.w3.org/2000/svg}g")
            require(
                set(layer.attrib)
                <= {
                    "id",
                    "shape-rendering",
                    "{http://www.inkscape.org/namespaces/inkscape}groupmode",
                    "{http://www.inkscape.org/namespaces/inkscape}label",
                }
            )
        require(root[2].get("shape-rendering") == "crispEdges")

        def bitmap(layer):
            require(
                len(layer) == 1 and layer[0].tag == "{http://www.w3.org/2000/svg}image"
            )
            node = layer[0]
            require(
                not len(node)
                and len(node.attrib) == 3
                and node.get("width") == str(w)
                and node.get("height") == str(h)
            )
            data = node.get("{http://www.w3.org/1999/xlink}href", "")
            prefix = "data:image/png;base64,"
            require(data.startswith(prefix))
            with Image.open(
                BytesIO(b64decode(data[len(prefix) :], validate=True)), formats=["PNG"]
            ) as im:
                require(im.size == expected.size)
                return im.convert("RGBA")

        composite = bitmap(root[0])
        composite.alpha_composite(bitmap(root[1]))
        commands = re.compile(r"M([0-9]+) ([0-9]+)h([0-9]+)v1h-\3z")
        for group, (x, y, width, height) in zip(root[2], self.boxes, strict=True):
            require(
                set(group.attrib) == {"id", "fill"}
                and len(group) > 1
                and group.tag == "{http://www.w3.org/2000/svg}g"
                and group[0].tag == "{http://www.w3.org/2000/svg}title"
            )
            require(0 <= x < x + width <= w and 0 <= y < y + height <= h)
            alpha = np.zeros((height, width), np.uint8)
            rgb = None
            for path in list(group)[1:]:
                require(
                    not len(path)
                    and set(path.attrib)
                    in ({"fill-opacity", "d"}, {"fill", "fill-opacity", "d"})
                    and path.tag == "{http://www.w3.org/2000/svg}path"
                )
                opacity = round(255 * float(path.get("fill-opacity", "0")))
                require(0 < opacity <= 255)
                data = path.get("d", "")
                offset = 0
                tone = path.get("fill", group.get("fill"))
                require(re.fullmatch("#[0-9a-f]{6}", tone))
                if rgb is None and "fill" in path.attrib:
                    rgb = np.array(Image.new("RGB", (width, height), group.get("fill")))
                for run in commands.finditer(data):
                    require(run.start() == offset)
                    offset = run.end()
                    start, top, length = map(int, run.groups())
                    require(
                        x <= start < start + length <= x + width
                        and y <= top < y + height
                    )
                    pixels = alpha[top - y, start - x : start - x + length]
                    require(not pixels.any())
                    pixels[:] = opacity
                    if rgb is not None:
                        rgb[top - y, start - x : start - x + length] = list(
                            bytes.fromhex(tone[1:])
                        )
                require(offset == len(data) > 0)
            layer = (
                Image.fromarray(rgb)
                if rgb is not None
                else Image.new("RGBA", (width, height), group.get("fill"))
            )
            layer.putalpha(Image.fromarray(alpha))
            composite.alpha_composite(layer, (x, y))
        for top in range(0, h, 256):
            area = (0, top, w, min(h, top + 256))
            require(composite.crop(area).tobytes() == expected.crop(area).tobytes())
        return len(self.boxes)

    def document(self, image, repair):
        original = BytesIO()
        image.save(original, format="PNG")
        w, h = image.size

        def layer(name, png):
            encoded = b64encode(png).decode("ascii")
            return (
                f'<g id="{name}" inkscape:groupmode="layer" inkscape:label="{name}">'
                f'<image width="{w}" height="{h}" xlink:href="data:image/png;base64,{encoded}"/></g>'
            )

        return (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
            f'width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            + layer("Original", original.getvalue())
            + layer("Repair", repair)
            + '<g id="Lettering" inkscape:groupmode="layer" inkscape:label="Lettering" shape-rendering="crispEdges">'
            + "".join(self.lines)
            + "</g></svg>"
        ).encode("utf-8")
