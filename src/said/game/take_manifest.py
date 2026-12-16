"""Strict reader for the private render queue handoff."""
from datetime import datetime
from importlib.resources import files
import json
import math

from said.core.provenance import hash_bytes, hash_file

SCHEMA = "said.take.manifest.v1"
RATE = 48_000
STOCK_STATES = {"kept_original", "foreign_kept", "nonverbal_original"}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON number: {value}")


def _finite_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Invalid JSON number: {value}")
    return number


def read_json(raw):
    return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant,
                      parse_float=_finite_number)


def read_entries(header, raw, *, validate_row=None):
    """Read hash-bound JSONL by occurrence, with optional full row validation."""
    if hash_bytes(raw) != header.get("entries_sha256"):
        raise ValueError("Take manifest entries digest mismatch: JSONL SHA-256 differs from the header")
    entries = {}
    if not raw:
        return entries
    for number, line in enumerate(raw.decode("utf-8").removesuffix("\n").split("\n"), 1):
        row = read_json(line)
        if validate_row is not None:
            validate_row(row, number)
        if not isinstance(row, dict) or not all(isinstance(row.get(field), str) for field in ("line_id", "occ")):
            raise ValueError("Take manifest entry lacks a line or occurrence ID")
        key = row["line_id"], row["occ"]
        if key in entries:
            raise ValueError(f"Duplicate take entry: {key}")
        entries[key] = row
    return entries


def load(path, *, expected_scope=None):
    try:
        from jsonschema import Draft202012Validator, FormatChecker
    except ImportError as exc:
        raise ValueError("Reading take manifests requires jsonschema") from exc

    schema = read_json(files(__package__).joinpath("take-manifest.schema.json").read_bytes())
    validators = {
        name: Draft202012Validator(
            {"$ref": f"#/$defs/{name}", "$defs": schema["$defs"]},
            format_checker=FormatChecker(),
        )
        for name in ("header", "entry")
    }

    def check(value, name, location):
        error = next(validators[name].iter_errors(value), None)
        if error is not None:
            field = ".".join(map(str, error.absolute_path))
            raise ValueError(f"{location}: invalid {field or name} ({error.validator})")

    if not path.name.endswith(".manifest.json"):
        raise ValueError("Expected <scope>.manifest.json")
    raw_header = path.read_bytes()
    header = read_json(raw_header)
    check(header, "header", path.name)
    if expected_scope is not None:
        for field in ("title_id", "build_id", "target_locale"):
            if header[field] != expected_scope[field]:
                raise ValueError(f"Take manifest {field} differs from the required scope")
    if datetime.fromisoformat(header["created"].upper()).utcoffset() is None:
        raise ValueError("Take manifest timestamp requires an explicit timezone")
    entries_path = path.with_name(path.name.removesuffix(".manifest.json") + ".takes.jsonl")
    entries = read_entries(header, entries_path.read_bytes(),
                           validate_row=lambda row, number: check(row, "entry", f"{entries_path.name}:{number}"))
    if not entries:
        raise ValueError("Empty take manifest")
    return header, entries, hash_bytes(raw_header)


def samples(value):
    ticks = value * RATE
    if not math.isfinite(ticks) or not math.isclose(ticks, round(ticks), abs_tol=0.00001, rel_tol=0):
        raise ValueError(f"Time {value} is outside the native sample grid")
    return round(ticks)


def input_path(base, value):
    path = (base / value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected regular input file: {path}")
    return path


def load_take(row, base):
    try:
        import numpy as np
        import soundfile as sf
        from game_dubbing_pipeline.provenance import float32_pcm_sha256
    except ImportError as exc:
        raise ValueError("Reading takes requires the GameDub SDK with its audio dependencies") from exc

    take = row["take"]
    path = input_path(base, take["path"])
    wave, rate = sf.read(path, dtype="float32", always_2d=True)
    if (rate, wave.shape) != (RATE, (samples(take["dur_s"]), take["channels"])):
        raise ValueError(f"PCM format or duration mismatch: {path}")
    if not np.isfinite(wave).all() or np.max(np.abs(wave)) > 1:
        raise ValueError(f"Non-finite or out-of-range PCM: {path}")
    if not 0 <= take["speech_start_s"] < take["speech_end_s"] <= take["dur_s"]:
        raise ValueError(f"Invalid speech interval: {path}")
    start, end = [round(take[name] * RATE) for name in ("speech_start_s", "speech_end_s")]
    if not np.any(wave[start:end]):
        raise ValueError(f"Invalid speech interval: {path}")
    if float32_pcm_sha256(wave, rate) != take["sha256"]:
        raise ValueError(f"Take PCM SHA-256 mismatch: {path}")
    return path, wave


def face_input(row, base):
    face = row["face"]
    if face["state"] != "adapted":
        return None
    path = input_path(base, face["curves_path"])
    if hash_file(path) != face["sha256"]:
        raise ValueError(f"Face overlay SHA-256 mismatch: {path}")
    return path
