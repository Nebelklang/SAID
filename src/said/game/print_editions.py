"""Page-local text transfer between separately imported comic editions."""

from math import hypot


def _eligible(row):
    return not (
        row.get("target") or row.get("inset") or row.get("turns")
        or row.get("tracking") or row.get("repair_lines")
    )


def _center(row, size):
    width, height = size
    return (
        (row["x"] + row["w"] / 2) / width,
        (row["y"] + row["h"] / 2) / height,
    )


def suggest_pairs(color, donor, size, other_size, field, mirror=False):
    """Propose reciprocal, isolated matches without using the reading order."""
    if (
        field not in ("source", "target") or type(mirror) is not bool
        or max(len(color), len(donor)) > 80 or min(*size, *other_size) <= 0
    ):
        raise ValueError("Invalid edition metadata")
    # Keep occupied regions in the competition. Removing one could push
    # its German text onto the adjacent empty bubble.
    pairs = []
    for i, row in enumerate(color):
        x, y = _center(row, size)
        for k, item in enumerate(donor):
            u, v = _center(item, other_size)
            delta = hypot(x - (1 - u if mirror else u), y - v)
            pairs.append((delta, i, k))

    def best(column, count):
        result = {}
        for index in range(count):
            options = sorted(p for p in pairs if p[column] == index)
            if not options or options[0][0] > 0.075:
                continue
            if len(options) > 1 and options[1][0] - options[0][0] < 0.025:
                continue
            result[index] = options[0]
        return result

    forward, backward = best(1, len(color)), best(2, len(donor))
    return [
        [i, k] for gap, i, k in forward.values()
        if backward.get(k) == (gap, i, k) and _eligible(color[i])
        and donor[k][field].strip()
        and (field != "source" or donor[k].get("confidence", 1) >= 0.8)
    ]


def _transfer(color, donor, field, pairs):
    """Change only the wording and horizontal reading flow of selected empty slots."""
    if field not in ("source", "target") or not isinstance(pairs, list) or not 1 <= len(pairs) <= 80:
        raise ValueError("Select at least one pair")
    result = list(color)
    used = set()
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2 or not all(type(v) is int for v in pair):
            raise ValueError("Invalid pair")
        i, k = pair
        if not (0 <= i < len(color) and 0 <= k < len(donor)):
            raise ValueError("Unknown region")
        if k in used or not _eligible(result[i]):
            raise ValueError("Duplicate or occupied region")
        text = donor[k][field]
        if not text.strip() or len(text) > 256 or len(text.split("\n")) > 8:
            raise ValueError("Missing or invalid translation")
        result[i] = {**color[i], "flow": "ltr", "target": text}
        used.add(k)
    return result


def _wrap(row):
    """Reuse the print line breaker, keeping explicit breaks and protected spaces."""
    from PIL import ImageFont

    from said.print_studio import _face
    from .print_analysis import _line_options

    text = row["target"]
    if "\n" in text or not 2 <= len(text.split()) <= 40 or len(text) > 249:
        return text
    face = ImageFont.truetype(_face(row), 96)

    def score(value):
        words, cost = value
        lines = words.split("\n")
        longest = max(face.getlength(line) for line in lines)
        return min(row["w"] / max(1, longest), row["h"] / (112 * len(lines))) / (1 + cost)

    options = [(text, 0.0)]
    options.extend(
        (choice, max(0, cost)) for choice, cost in _line_options(row)
        if choice.replace("\n", " ") == text
    )
    return max(options, key=score)[0]


def merge_page(color, donor, field, pairs, wrap=True):
    """Return a new list for one color page. Never copy donor artwork or formatting."""
    if type(wrap) is not bool:
        raise ValueError("Invalid wrap flag")
    result = _transfer(color, donor, field, pairs)
    if wrap:
        for i, _ in pairs:
            result[i]["target"] = _wrap(result[i])
    return result
