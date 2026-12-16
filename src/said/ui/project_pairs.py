"""Read-only import suggestions. All results refer to the original input positions."""
from said._display_copy import messages as _said_display_copy

from collections import defaultdict
from dataclasses import dataclass
import re
from unicodedata import normalize


_LANGUAGE = re.compile(
    r"(?P<code>ar|bg|ca|cs|da|de|el|en|es|fi|fr|he|hi|hr|hu|id|it|ja|ko|nl|no|pl|"
    r"pt|ro|ru|sk|sv|th|tr|uk|vi|zh)(?:[-_](?:[a-z]{2}|hans|hant))?"
)
_SUFFIX = re.compile(r"[. _-](" + _LANGUAGE.pattern + r")$")
_VARIANT = re.compile(
    _said_display_copy['german.source_copy_suffix_1']
)
_NUMBER = re.compile(r"([0-9]+)([^0-9]*)$")


@dataclass(frozen=True)
class _Item:
    series: tuple
    number: str
    language: str
    doubtful: bool


def folder_language(name: str) -> str:
    for folder in reversed(name.casefold().split("/")[:-1]):
        if _LANGUAGE.fullmatch(folder):
            return folder.replace("_", "-")
    return ""


def _parse(name: str) -> _Item:
    *folders, filename = normalize("NFC", name.casefold()).split("/")
    stem, _, ext = filename.rpartition(".")
    languages = set()
    path = []
    for folder in folders:
        if match := _LANGUAGE.fullmatch(folder):
            languages.add(match["code"])
        else:
            path.append(folder)

    doubtful = False
    while True:
        if match := _SUFFIX.search(stem):
            languages.add(match["code"])
        elif match := _VARIANT.search(stem):
            doubtful = True
        else:
            break
        stem = stem[:match.start()]

    # Only the last numeric field varies. Keep episode, volume and folder fixed.
    number = ""
    tail = ""
    if match := _NUMBER.search(stem):
        number = match[1].lstrip("0") or "0"
        tail = match[2]
        stem = stem[:match.start()]
        if re.search(r"(?:^|[. _-])(?:v|ver|version|rev)[. _-]*$", stem):
            doubtful = True
    series = (tuple(path), ext, stem, tail, bool(number))
    return _Item(series, number, min(languages, default=""), doubtful or len(languages) > 1)


def propose(names: list[str], index: int) -> dict:
    """Group one series and suggest translations of the selected member only."""
    result = {"sequence": [], "translations": [], "uncertain": []}
    if type(index) is not int or not 0 <= index < len(names):
        return result

    selected = _parse(names[index])
    groups = defaultdict(list)
    uncertain = result["uncertain"]
    for pos, name in enumerate(names):
        item = selected if pos == index else _parse(name)
        if item.series != selected.series:
            continue
        if item.number != selected.number and item.language != selected.language:
            continue
        if selected.doubtful or item.doubtful:
            if pos != index:
                uncertain.append(pos)
        else:
            groups[item.number, item.language].append(pos)

    sequence = {selected.number: index}
    ambiguous = len(groups.get((selected.number, selected.language), ())) > 1
    for (number, language), positions in groups.items():
        if len(positions) > 1:
            uncertain.extend(pos for pos in positions if pos != index)
        elif language == selected.language:
            sequence[number] = positions[0]
        elif language and selected.language and not ambiguous:
            result["translations"].append(positions[0])
        else:
            uncertain.extend(positions)

    result["sequence"] = [sequence[n] for n in sorted(sequence, key=lambda n: (len(n), n))]
    uncertain.sort()
    return result
