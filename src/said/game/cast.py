"""Cast proposal: which locally kept voice model could voice which speaker of a scanned game.

Everything here is a candidate guessed from names alone: model files are listed, never opened, loaded or copied.
"""
import difflib
import os
import re

from said.game import languages

SCHEMA = "said.game.cast.v1"
MAX_DEPTH = 3
MAX_CANDIDATES = 5
WEIGHTS = (".pth", ".onnx")
BASE_PREFIXES = ("f0g", "f0d", "g_", "d_", "hubert", "rmvpe", "fcpe", "pretrain")
SKIPPED_FOLDERS = {"mute", "reference", "zips"}
TITLES = {"dr", "mr", "mrs", "ms", "the", "sir", "lady", "lord"}
# Full language names and three unmistakable short codes; two-letter codes like "it" or "es" are ordinary words too.
LANGUAGES = {name: code for code, names in languages.NAMES.items() for name in names
             if len(name) >= 4 or name in ("de", "en", "jp")}
EPOCHS = re.compile(r"_e(\d+)_s\d+$|_(\d+)e_\d+s$", re.IGNORECASE)
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
QUALITY_RANK = {"hq": 0, None: 1, "test": 2}


def _tokens(name):
    return [part.lower() for part in re.split(r"[^A-Za-z0-9]+", CAMEL.sub(" ", name)) if part]


def _split_epochs(stem):
    found = EPOCHS.search(stem)
    if not found:
        return stem, None
    return stem[:found.start()], int(found.group(1) or found.group(2))


def _is_base(name):
    return name.lower().startswith(BASE_PREFIXES)


def _is_link(entry):
    return entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()


def _record(name, root, *, weights=False, index=False, epochs=None):
    tokens = _tokens(name)
    quality = "test" if any(token in ("test", "tmp", "wip") or token.startswith("test") for token in tokens) \
        else "hq" if "hq" in tokens else None
    language = next((LANGUAGES[token] for token in tokens if token in LANGUAGES), None)
    return {"name": name, "root": root, "has_weights": weights, "has_index": index, "epochs": epochs,
            "language": language, "quality": quality}


def _merge(records):
    merged = {}
    for record in records:
        kept = merged.setdefault(record["name"].lower(), record)
        if kept is record:
            continue
        if record["has_weights"] and not kept["has_weights"]:
            kept["root"] = record["root"]
        kept["has_weights"] |= record["has_weights"]
        kept["has_index"] |= record["has_index"]
        known = [epoch for epoch in (kept["epochs"], record["epochs"]) if epoch is not None]
        kept["epochs"] = max(known) if known else None
    return sorted(merged.values(), key=lambda row: (row["name"].lower(), row["name"]))


MAX_PER_FOLDER = 500


def scan_models(directories, *, max_entries=20000):
    """Model records found by listing directories; file contents are never read."""
    records, seen = [], [0]

    def listing(path):
        entries = []
        with os.scandir(path) as handle:
            for entry in handle:
                if len(entries) >= MAX_PER_FOLDER:  # thousands of files in one folder are training data, not models
                    break
                seen[0] += 1
                if seen[0] > max_entries:
                    raise ValueError("More than %d directory entries; narrow the model folders" % max_entries)
                entries.append(entry)
        return entries

    def walk(path, root, level, entries):
        weights, indexes, folders, trained = [], False, [], False
        for entry in entries:
            if _is_link(entry):
                continue
            name = entry.name
            if entry.is_dir(follow_symlinks=False):
                if name.lower() not in SKIPPED_FOLDERS and not _is_base(name):
                    folders.append(entry)
                continue
            lower = name.lower()
            trained = trained or lower.endswith((".index", ".pth"))  # checkpoints count: this is a training folder
            if lower.endswith(".index"):
                indexes = True
            elif lower.endswith(WEIGHTS) and not _is_base(name):
                stem, epochs = _split_epochs(name[:name.rindex(".")])
                if lower.endswith(".pth"):
                    weights.append(epochs)
                if level < MAX_DEPTH:  # a model folder on the last level is still named, its files are not
                    records.append(_record(stem, root, weights=True, epochs=epochs))
        if level > 0 and (indexes or weights):
            known = [epoch for epoch in weights if epoch is not None]
            records.append(_record(_split_epochs(os.path.basename(path))[0], root, weights=bool(weights),
                                   index=indexes, epochs=max(known) if known else None))
        if level < MAX_DEPTH and not (level > 0 and trained):  # nothing to find below a model or training folder
            for entry in folders:
                try:
                    children = listing(entry.path)
                except OSError:
                    continue
                walk(entry.path, root, level + 1, children)

    for root, directory in enumerate(directories):
        if not os.path.isdir(directory):
            raise ValueError("A model directory must be an existing directory")
        walk(os.fspath(directory), root, 0, listing(directory))
    return _merge(records)


def _speaker_tokens(name):
    return [token for token in re.findall(r"[a-z0-9]+", str(name or "").lower()) if token not in TITLES]


def _match(speaker_tokens, model_tokens):
    wanted = [token for token in speaker_tokens if len(token) >= 3]
    if any(token in model_tokens for token in wanted):
        return "name"
    for token in speaker_tokens:
        if len(token) >= 5 and any(len(other) >= 5 and other[0] == token[0] and difflib.SequenceMatcher(None, token, other).ratio() >= 0.8
                                   for other in model_tokens):
            return "similar"
    return None


def propose(speakers, models, *, language=None):
    """Rank candidate models for every speaker row of a lines document."""
    prepared = [(model, _tokens(model["name"])) for model in models]
    rows = []
    for speaker in speakers:
        tokens = _speaker_tokens(speaker["speaker"])
        found = [(match, model) for model, names in prepared if (match := _match(tokens, names))]
        found.sort(key=lambda pair: (pair[0] != "name", language is not None and pair[1]["language"] != language,
                                     QUALITY_RANK[pair[1]["quality"]], not pair[1]["has_weights"],
                                     not pair[1]["has_index"], -(pair[1]["epochs"] or 0), pair[1]["name"]))
        candidates = [{"model": model["name"], "root": model["root"], "match": match, "language": model["language"],
                      "quality": model["quality"], "has_weights": model["has_weights"],
                      "has_index": model["has_index"], "epochs": model["epochs"]}
                      for match, model in found[:MAX_CANDIDATES]]
        status = "none" if not found else "test_only" if all(model["quality"] == "test" for _, model in found) else "matched"
        rows.append({"speaker": speaker["speaker"], "lines": speaker["lines"], "voiced": speaker["voiced"],
                     "status": status, "candidates": candidates})
    rows.sort(key=lambda row: (-row["lines"], str(row["speaker"])))
    totals = {"speakers": len(rows), "lines": sum(row["lines"] for row in rows), "models": len(models)}
    for status in ("matched", "test_only", "none"):
        part = [row for row in rows if row["status"] == status]
        totals[status], totals["lines_" + status] = len(part), sum(row["lines"] for row in part)
    return {"schema": SCHEMA, "language": language, "speakers": rows, "totals": totals}
