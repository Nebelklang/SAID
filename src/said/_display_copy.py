"""Read-only display copy and language-specific match data."""
import json
from importlib.resources import files
from types import MappingProxyType


def _read_catalogs():
    root = files("said")
    values = json.loads(root.joinpath("ui", "i18n", "de", "messages.json").read_text(encoding="utf-8"))
    folder = root.joinpath("locales")
    if folder.is_dir():
        for language in folder.iterdir():
            path = language.joinpath("language-data.json")
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if values.keys() & data.keys():
                raise ValueError("Duplicate language data key")
            values.update(data)
    if not all(isinstance(value, str) for value in values.values()):
        raise ValueError("Expected text in language resources")
    return MappingProxyType(values)


messages = _read_catalogs()
