"""Conservative DE/EN hints for the port form. Explicit form fields win at the caller."""
from said._display_copy import messages as _said_display_copy
import re


from .port_platforms import ALIASES, PLATFORMS

_DEVICE = re.compile(_said_display_copy['german.port_phrase_14'] + "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True))) + _said_display_copy['german.port_phrase_8'])
_ARTICLE = _said_display_copy['german.port_article_1']
_SOURCE = re.compile(
    _said_display_copy['german.port_phrase_9'] + _ARTICLE
)
_TARGET = re.compile(
    _said_display_copy['german.port_pattern_2']
)
_JOIN = re.compile(_said_display_copy['german.port_pattern_3'])
_ALL = re.compile(_said_display_copy['german.port_pattern_4'])
_NEGATIVE = re.compile(_said_display_copy['german.port_pattern_5'])
_FIELD = re.compile(_said_display_copy['german.port_pattern_6'])
_TITLE = re.compile(_said_display_copy['german.port_pattern_7'])


def parse_intent(text: str) -> dict:
    """Return suggestions only. A clear target-only request leaves source unset."""
    unclear = {"source": None, "targets": [], "ambiguous": True}
    if not isinstance(text, str) or len(text) > 1024:
        return unclear
    line = " ".join(text.casefold().replace("’", "'").split()).rstrip(".!")
    line = re.sub(_said_display_copy['german.port_pattern_10'], "", line)
    # A title is only a label. Never discard a platform or a negative instruction.
    title = _TITLE.match(line)
    if title:
        prefix = title[0]
        if _NEGATIVE.search(prefix):
            return unclear
        if not _DEVICE.search(prefix) and not _FIELD.fullmatch(prefix):
            line = line[title.end():]
    line = re.sub(_said_display_copy['german.port_pattern_11'], "for ", line)
    line = re.sub(_said_display_copy['german.port_pattern_12'], "", line)
    line = re.sub(_said_display_copy['german.port_pattern_13'], "", line)
    source = None
    devices = []

    def remember(match):
        name = match[0]
        devices.append(ALIASES[name])
        return "@"

    if "@" in line:
        return unclear
    line = _DEVICE.sub(remember, line)
    prefix, sep, rest = line.partition("@")
    if sep and _SOURCE.fullmatch(prefix):
        source = devices.pop(0)
        line = rest.lstrip(" ,")
    marker = _TARGET.match(line)
    if not marker or (source is None and line.startswith((_said_display_copy['german.port_prefix_15'], _said_display_copy['german.port_prefix_16'], _said_display_copy['german.port_prefix_17'], _said_display_copy['german.port_prefix_18']))):
        return unclear
    tail = line[marker.end():]
    if _ALL.fullmatch(tail):
        targets = [p for p in PLATFORMS if p != source]
    else:
        parts = _JOIN.split(tail)
        if not all(re.fullmatch(_ARTICLE + _said_display_copy['german.port_phrase_19'], part) for part in parts):
            return unclear
        if source in devices:
            return unclear
        targets = list(dict.fromkeys(devices))
    return {"source": source, "targets": targets, "ambiguous": False}
