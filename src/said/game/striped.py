"""Parser for the StripEd string package text format (.sp) of id Tech 3 era games; standard library only."""
import re

TEXT_KEY = re.compile(r"TEXT_LANGUAGE(\d+)$")


def _tokens(text):
    """Yield (kind, value) with kind 'str', 'open', 'close' or 'word'; quoted strings may contain braces."""
    pos, size = 0, len(text)
    while pos < size:
        char = text[pos]
        if char.isspace():
            pos += 1
        elif char == "{":
            yield "open", char
            pos += 1
        elif char == "}":
            yield "close", char
            pos += 1
        elif char == '"':
            end, parts = pos + 1, []
            while True:
                if end >= size:
                    raise ValueError("Invalid string package")
                if text[end] == "\\" and end + 1 < size:
                    parts.append(text[end:end + 2])
                    end += 2
                elif text[end] == '"':
                    break
                else:
                    parts.append(text[end])
                    end += 1
            yield "str", "".join(parts).replace('\\"', '"')
            pos = end + 1
        else:
            end = pos
            while end < size and not text[end].isspace() and text[end] not in '{}"':
                end += 1
            yield "word", text[pos:end]
            pos = end


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse(text):
    tokens = list(_tokens(text))
    table = description = count = None
    entries = []
    pos, size = 0, len(tokens)
    while pos < size:
        kind, value = tokens[pos]
        key = value.upper() if kind == "word" else None
        if key == "INDEX":
            index = _int(tokens[pos + 1][1]) if pos + 1 < size else None
            pos += 2
            if pos >= size or tokens[pos][0] != "open":
                raise ValueError("Invalid string package")
            pos += 1
            entry = {"index": index if index is not None else len(entries), "reference": "", "texts": {}}
            while True:
                if pos >= size:
                    raise ValueError("Invalid string package")
                kind, value = tokens[pos]
                if kind == "close":
                    pos += 1
                    break
                if kind == "open":
                    raise ValueError("Invalid string package")
                pos += 1
                if pos < size and tokens[pos][0] in {"str", "word"}:
                    argument = tokens[pos][1]
                    pos += 1
                    name = value.upper()
                    if name == "REFERENCE":
                        entry["reference"] = argument
                    elif TEXT_KEY.match(name):
                        entry["texts"][TEXT_KEY.match(name).group(1)] = argument
            entries.append(entry)
            continue
        pos += 1
        if key in {"REFERENCE", "DESCRIPTION", "COUNT"} and pos < size and tokens[pos][0] in {"str", "word"}:
            argument = tokens[pos][1]
            pos += 1
            if key == "REFERENCE" and table is None:
                table = argument
            elif key == "DESCRIPTION" and description is None:
                description = argument
            elif key == "COUNT" and count is None:
                count = _int(argument)
    if not table:
        raise ValueError("Invalid string package")
    return {"table": table, "description": description, "count": count, "entries": entries}
