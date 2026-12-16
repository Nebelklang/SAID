"""Bounded in-memory view of one measured routing histogram. No estimation or persistence."""
import re


def histogram(counts, *, total, layer, language=None):
    """The caller supplies the full expert axis, using None for unobserved bins."""
    if (type(total) is not int or not 1 <= total <= 1024
            or type(layer) is not int or not 0 <= layer < 1024
            or type(counts) not in (list, tuple) or len(counts) != total
            or (language is not None and (type(language) is not str or not re.fullmatch("[a-z]{2}", language)))):
        return None
    bins = list(counts)
    if any(n is not None and (type(n) is not int or not 0 <= n < 2**53) for n in bins):
        return None
    unknown = [i for i, n in enumerate(bins) if n is None]
    if len(unknown) == total or sum(n for n in bins if n is not None) >= 2**53:
        return None
    inactive = [i for i, n in enumerate(bins) if n == 0]
    return {"layer": layer, "language": language, "counts": bins,
            "inactive": inactive, "unknown": unknown,
            "active": None if unknown else total - len(inactive),
            "selections": None if unknown else sum(bins)}

def measured_layers(payload):
    """Validate a whole routing observation. Never fill gaps with zero."""
    if type(payload) is not dict or set(payload) != {"source","target","layers"}:
        return None
    if any(type(payload[k]) is not str or not re.fullmatch("[a-z]{2}",payload[k])
           for k in ("source","target")):
        return None
    rows = payload["layers"]
    if type(rows) is not list or not 1 <= len(rows) <= 128:
        return None
    observed = {}
    for row in rows:
        if type(row) is not dict or set(row) != {"layer","counts","total"}:
            return None
        check = histogram(**row,language=payload["target"])
        if not check or check["layer"] in observed:
            return None
        observed[check["layer"]] = check
    return list(observed.values())


def unpack_benchmark(records, run):
    """Old runners return their original list. Routing never changes the benchmark score."""
    if (type(records) is not dict or records.get("schema")!="said.drama3.benchmark.v1"
            or set(records)!={"schema","records","routing"}):
        return records
    if run.job_id:
        run.observation(records["routing"])
    return records["records"]

