"""Discover the packaged interface language catalogs."""
import json
import re
from functools import lru_cache
from importlib.resources import files

LOCALE_TAG = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")


def interface_language_options():
    return ("auto", *interface_locales())


def interface_locales():
    root = files(__package__).joinpath("i18n")
    return tuple(sorted(directory.name for directory in root.iterdir()
                        if LOCALE_TAG.fullmatch(directory.name)
                        and directory.joinpath("strings.json").is_file()))


@lru_cache(maxsize=4)
def review_strings(section, tag):
    """Packaged review data only. Browser input cannot supply a path."""
    if section not in ("portable", "subtitle") or tag not in ("de", "en"):
        raise ValueError("Unknown language data")
    raw = files(__package__).joinpath("i18n", tag, section + ".json").read_text(encoding="utf-8")
    return json.loads(raw)
