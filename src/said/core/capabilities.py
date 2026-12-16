"""Local metadata and isolated binary tools on explicitly registered input snapshots."""
from said._display_copy import messages as _said_display_copy
import json
import os
import re
import secrets
from collections import Counter
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

RIGHT = "metadata.read"
TYPES = {"string": str, "integer": int, "boolean": bool}
SCHEMA = "said.capability.v1"


def check(ok, code="invalid_manifest"):
    if not ok:
        raise ValueError(code)


def object_only(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate_key")
    return result


def decode(text):
    try:
        return json.loads(text, object_pairs_hook=object_only)
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_json") from exc


def _local_disk(path):
    if os.name == "nt":
        from ctypes import windll
        check(len(path.drive) == 2 and ":" not in "".join(path.parts[1:]) and
              windll.kernel32.GetDriveTypeW(str(path.anchor)) in (2, 3), "local_file_required")


def local_path(path, roots):
    path = Path(path)
    if path.drive.startswith("\\\\") or str(path).startswith("//"):
        raise ValueError("local_file_required")
    _local_disk(path.absolute())
    target = path.resolve(strict=True)
    _local_disk(target)
    check(not target.drive.startswith("\\\\"), "local_file_required")
    check(not roots or any(target.is_relative_to(root) for root in roots), "outside_root")
    check(target.is_file(), "not_file")
    return target


def read_bytes(path, size, roots):
    target = local_path(path, roots)
    with target.open("rb") as stream:
        raw = stream.read(size + 1)
    check(len(raw) <= size, "file_too_large")
    return raw


def read(path, size, roots):
    return decode(read_bytes(path, size, roots).decode("utf-8-sig"))


def fields(obj, names):
    check(type(obj) is dict and obj.keys() == set(names.split()))


def name(value):
    check(isinstance(value, str) and re.fullmatch("[a-z][a-z0-9_]{0,47}", value))
    return value


def mapping(obj, limit):
    check(type(obj) is dict and len(obj) <= limit)
    for key in obj:
        name(key)
    return obj


def label(value):
    check(isinstance(value, str) and value.strip() and value.isprintable() and len(value) <= 160)


def scalar(value):
    check(type(value) in (str, bool, int), "invalid_scalar")
    if type(value) is str:
        check(len(value) <= 4096 and not re.search(r"[\ud800-\udfff]", value), "invalid_text")
    if type(value) is int:
        check(abs(value) < 2**53, "invalid_integer")
    return value


def typed(value, kind):
    check(type(value) is kind, "type_mismatch")
    return value


def binary(op, a, b):
    if op in ("eq", "ne"):
        return (type(a) is type(b) and a == b) == (op == "eq")
    if op in ("and", "or"):
        typed(a, bool)
        typed(b, bool)
        return a and b if op == "and" else a or b
    if op in ("concat", "contains"):
        typed(a, str)
        typed(b, str)
        return scalar(a + b) if op == "concat" else b in a
    typed(a, int)
    typed(b, int)
    return {"lt": a < b, "le": a <= b, "gt": a > b, "ge": a >= b}[op]


class Capability:
    def __init__(self, spec, *, core=False):
        fields(spec, "schema id version title edition rights ui inputs outputs from counts derive where select")
        self.id = name(spec["id"])
        check(self.id.startswith("core_") == core and spec["schema"] == SCHEMA)
        check(spec["rights"] == [RIGHT], "unsupported_rights")
        check(isinstance(spec["version"], str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", spec["version"]))
        fields(spec["ui"], "label description")
        for value in (spec["title"], spec["edition"], *spec["ui"].values()):
            label(value)
        self.source = name(spec["from"])
        self.inputs = mapping(spec["inputs"], 8)
        properties = {}
        for key, item in self.inputs.items():
            fields(item, "label enum default")
            label(item["label"])
            choices = item["enum"]
            check(type(choices) is list and 1 <= len(choices) <= 16)
            for value in choices:
                label(value)
            check(len(set(choices)) == len(choices) and item["default"] in choices)
            properties[key] = {"type": "string", "title": item["label"], "enum": choices, "default": item["default"]}
        self.outputs = mapping(spec["outputs"], 16)
        check(self.outputs and all(type(v) is str and v in TYPES for v in self.outputs.values()))
        check(mapping(spec["select"], 16).keys() == self.outputs.keys())
        self.counts = mapping(spec["counts"], 8)
        self.columns = set()
        for join in self.counts.values():
            fields(join, "from on")
            name(join["from"])
            check(mapping(join["on"], 4))
            self.columns.update(join["on"])
            for key in join["on"].values():
                name(key)
        self.derived = {}
        self.nodes = 0
        for key, expr in mapping(spec["derive"], 16).items():
            self.derived[key] = self.compile(expr)
        self.where = self.compile(spec["where"])
        self.select = {k: self.compile(v) for k, v in spec["select"].items()}
        self.description = {k: spec[k] for k in ("id", "version", "title", "edition", "rights", "ui")}
        self.description["inputSchema"] = {"type": "object", "additionalProperties": False, "properties": properties}
        row = {"type": "object", "additionalProperties": False, "required": list(self.outputs),
               "properties": {k: {"type": v} for k, v in self.outputs.items()}}
        self.description["outputSchema"] = {"type": "object", "required": ["rows"],
                                             "properties": {"rows": {"type": "array", "items": row}}}

    def compile(self, expr, depth=0):
        self.nodes += 1
        check(depth <= 12 and self.nodes <= 256, "expression_limit")
        if type(expr) is not list:
            scalar(expr)
            return lambda ctx: expr
        check(expr and type(expr[0]) is str, "invalid_expression")
        op, *args = expr
        if op in ("field", "var", "count", "param"):
            check(len(args) == 1)
            key = name(args[0])
            if op == "field":
                self.columns.add(key)
            else:
                check(key in {"var": self.derived, "count": self.counts, "param": self.inputs}[op], "unknown_reference")
            return lambda ctx: ctx[op][key]
        arity = {"if": 3, "not": 1, "lower": 1, "eq": 2, "ne": 2, "lt": 2, "le": 2, "gt": 2,
                 "ge": 2, "and": 2, "or": 2, "contains": 2, "concat": 2}
        check(arity.get(op) == len(args), "unknown_operation")
        terms = [self.compile(arg, depth + 1) for arg in args]
        if op == "if":
            return lambda ctx: terms[1 if typed(terms[0](ctx), bool) else 2](ctx)
        if op == "not":
            return lambda ctx: not typed(terms[0](ctx), bool)
        if op == "lower":
            return lambda ctx: scalar(typed(terms[0](ctx), str).lower())
        return lambda ctx: binary(op, terms[0](ctx), terms[1](ctx))

    def arguments(self, provided):
        check(type(provided) is dict and provided.keys() <= self.inputs.keys(), "invalid_inputs")
        params = {k: provided.get(k, v["default"]) for k, v in self.inputs.items()}
        check(all(value in self.inputs[k]["enum"] for k, value in params.items()), "invalid_inputs")
        return params

    def execute(self, tables, params, progress):
        def rows(table):
            check(table in tables, "missing_table")
            return tables[table]

        def join_key(row, keys):
            check(all(k in row for k in keys), "missing_field")
            return tuple((type(row[k]), row[k]) for k in keys)

        source = rows(self.source)
        total = len(source) + sum(len(rows(j["from"])) for j in self.counts.values())
        done = size = 0
        indices = {}
        for key, join in self.counts.items():
            index = indices[key] = Counter()
            for row in rows(join["from"]):
                if done % 128 == 0:
                    progress(done, total)
                index[join_key(row, join["on"].values())] += 1
                done += 1
        result = []
        for row in source:
            if done % 128 == 0:
                progress(done, total)
            done += 1
            check(self.columns <= row.keys(), "missing_field")
            counts = {k: indices[k][join_key(row, j["on"])] for k, j in self.counts.items()}
            ctx = {"param": params, "count": counts, "field": row, "var": {}}
            for key, derive in self.derived.items():
                ctx["var"][key] = derive(ctx)
            if typed(self.where(ctx), bool):
                value = {k: typed(fn(ctx), TYPES[self.outputs[k]]) for k, fn in self.select.items()}
                size += len(json.dumps(value))
                check(size <= 4_000_000 and len(result) < 50000, "report_limit")
                result.append(value)
        progress(total, total)
        return {"rows": result}

class Registry:
    """One immutable dataset grant per process. No caller-supplied paths after startup."""
    def __init__(self, dataset, addons=(), roots=(), *, wasm=None, approval=None):
        roots = tuple(Path(root).resolve(strict=True) for root in roots)
        source = read(dataset, 12 * 1024 * 1024, roots)
        fields(source, "title edition grants tables")
        self.target = {key: source[key] for key in ("title", "edition")}
        for value in self.target.values():
            label(value)
        from . import wasm_runtime
        grants = source["grants"]
        check(type(grants) is list and all(g in (RIGHT, wasm_runtime.RIGHT) for g in grants)
              and len(grants) == len(set(grants)), "unsupported_rights")
        self.tables = mapping(source["tables"], 32)
        check("core_inventory" not in self.tables)
        for table in self.tables.values():
            check(type(table) is list and len(table) <= 100000, "table_limit")
            for row in table:
                for value in mapping(row, 32).values():
                    scalar(value)
        self._jobs()
        check(len(addons) <= 16, "addon_limit")
        if wasm:
            bindings = [wasm] if isinstance(wasm, tuple) else wasm
            check(len(bindings) <= 4, "addon_limit")
            approvals = [approval] if isinstance(approval, str) else approval or []
            for binding in bindings:
                wasm_runtime.register(self, binding, approvals, grants, roots)
        if RIGHT not in grants:
            if addons or not wasm:
                self.reasons.add("denied")
            self.blocked += len(addons)
            return
        self.tables["core_inventory"] = [{"table": k, "rows": len(v)} for k, v in self.tables.items()]
        core = Capability(dict(schema=SCHEMA, id="core_inventory", version="1.0.0", rights=[RIGHT], **self.target,
                               ui={"label": "Metadata inventory", "description": "Count registered metadata rows."},
                               inputs={}, outputs={"table": "string", "rows": "integer"}, counts={}, derive={},
                               where=True, select={"table": ["field","table"], "rows": ["field","rows"]},
                               **{"from": "core_inventory"}), core=True)
        core.description["locales"] = {"de": {"label": _said_display_copy['core.capabilities.message_1'],
                                                   "description": _said_display_copy['core.capabilities.message_2']}}
        self.tools[core.id] = core
        for path in addons:
            cap = Capability(read(path, 65536, roots))
            if any(cap.description[k] != v for k, v in self.target.items()):
                self.reasons.add("title" if cap.description["title"] != self.target["title"] else "edition")
                self.blocked += 1
                continue
            check(cap.id not in self.tools, "duplicate_id")
            self.tools[cap.id] = cap

    def _jobs(self):
        self.tools = {}
        self.jobs = {}
        self.lock = Lock()
        self.reasons = set()
        self.blocked = 0
        self.publish = lambda: None

    @classmethod
    def managed(cls):
        registry = cls.__new__(cls)
        registry._jobs()
        registry.tables = {}
        registry.target = {"title":"", "edition":""}
        return registry

    def listing(self):
        return {**self.target, "blocked": self.blocked, "reasons": sorted(self.reasons),
                "capabilities": [t.description for t in self.tools.values()]}

    def resolve(self, key, inputs):
        check(isinstance(key, str) and key in self.tools, "unavailable")
        tool = self.tools[key]
        return tool, tool.arguments(inputs)

    def start(self, key, inputs, *, background=False, destination=None, sink=None):
        tool, params = self.resolve(key, inputs)
        job = Job(self, tool, params)
        job.destination = destination
        job.sink = sink
        with self.lock:
            check(sum(not v.finished() for v in self.jobs.values()) < 2, "busy")
            old = next((k for k, v in self.jobs.items() if v.finished()), None) if len(self.jobs) >= 8 else None
            self.jobs[job.id] = job
            if background:
                try:
                    Thread(target=job.run, daemon=True).start()
                except (RuntimeError, OSError) as exc:
                    self.jobs.pop(job.id)
                    raise ValueError("worker_unavailable") from exc
            if old is not None:
                del self.jobs[old]
        if not background:
            job.run()
        return job

    def run(self, key, inputs):
        status = self.start(key, inputs).snapshot()
        check(status["state"] == "done", status.get("error", "failed"))
        return status["result"]

    def automate(self, steps):
        check(type(steps) is list and 1 <= len(steps) <= 16, "invalid_steps")
        for step in steps:
            fields(step, "id inputs")
            self.resolve(step["id"], step["inputs"])
        return {"results": [self.run(step["id"], step["inputs"]) for step in steps]}


class Job:
    def __init__(self, registry, tool, params):
        self.id = secrets.token_hex(16)
        self.registry = registry
        self.tool = tool
        self.params = params
        self.destination = self.sink = None
        self.publishing = False
        self.lock = Lock()
        self.cancelled = Event()
        self.status = {"id": self.id, "capability": tool.id, "state": "queued", "done": 0, "total": 0}

    def snapshot(self):
        with self.lock:
            return dict(self.status)

    def finished(self):
        return self.snapshot()["state"] in ("done", "cancelled", "failed")

    def cancel(self):
        with self.lock:
            if not self.publishing and self.status["state"] in ("queued", "running"):
                self.cancelled.set()

    def run(self):
        start = monotonic()
        last = -1

        def progress(done, total):
            nonlocal last
            check(not self.cancelled.is_set(), "cancelled")
            check(monotonic() - start < getattr(self.tool, "timeout", 15), "timeout")
            if done == total or monotonic() - last >= .1:
                last = monotonic()
                with self.lock:
                    self.status.update(state="running", done=done, total=total)
                self.registry.publish()

        try:
            if self.sink is not None:
                result = self.tool.execute(self.registry.tables, self.params, progress, sink=self.sink)
            elif self.destination is None:
                result = self.tool.execute(self.registry.tables, self.params, progress)
            else:
                from .jobs import atomic_new
                dest = new_destination(self.destination)
                check(getattr(self.tool, "streaming", False), "not_binary")
                result = {}

                def produce(path):
                    with path.open("xb") as sink:
                        result.update(self.tool.execute(self.registry.tables, self.params, progress, sink=sink))
                    with self.lock:
                        check(not self.cancelled.is_set(), "cancelled")
                        self.publishing = True

                atomic_new(dest, produce)
            outcome = {"state": "done", "result": result}
        except ValueError as exc:
            outcome = {"state": "failed", "error": str(exc)}
        except Exception:
            outcome = {"state": "failed", "error": "execution_failed"}
        with self.lock:
            self.status.update({"state": "cancelled"} if self.cancelled.is_set() else outcome)
        self.registry.publish()


def options(parser, required=False):
    parser.add_argument("--dataset", type=Path, required=required, help="Local capability metadata JSON")
    parser.add_argument("--addon", type=Path, action="append", default=[], help="Enable one local capability JSON")
    parser.add_argument("--wasm-addon", type=Path, nargs=3, action="append", metavar=("MANIFEST","MODULE","INPUT"),
                        help="Bind a WebAssembly transform to one local input file")
    parser.add_argument("--allow-wasm", action="append", help="Approve the exact reviewed module SHA-256 for this process")


def configured(args, roots=()):
    wasm = getattr(args, "wasm_addon", None)
    approval = getattr(args, "allow_wasm", None)
    check(not approval or (wasm and all(re.fullmatch(r"[a-fA-F0-9]{64}", digest) for digest in approval)), "invalid_approval")
    if not getattr(args, "dataset", None):
        check(not getattr(args, "addon", None) and not wasm, "dataset_required")
        return None
    return Registry(args.dataset, args.addon, roots, wasm=wasm, approval=approval)


def new_destination(path):
    from .pack_catalog import plain_path

    dest = Path(path).absolute()
    _local_disk(dest)
    check(not dest.drive.startswith("\\\\") and dest.suffix.lower() in {".bin",".zip",".wav",".pcm",".dub1"}
          and ":" not in dest.name, "invalid_destination")
    for parent in reversed(dest.parents):
        plain_path(parent, directory=True)
    check(not dest.is_symlink() and not dest.exists(), "destination_exists")
    return dest


def dispatch(args):
    registry = configured(args)
    if args.command == "list":
        return registry.listing()
    if args.command == "automate":
        return registry.automate(decode(args.steps))
    if not args.output_file:
        return registry.run(args.id, decode(args.inputs))
    from base64 import b64decode
    from .jobs import atomic_new
    dest = new_destination(args.output_file)
    inputs = decode(args.inputs)
    tool, _ = registry.resolve(args.id, inputs)
    if getattr(tool, "streaming", False):
        status = registry.start(args.id, inputs, destination=dest).snapshot()
        check(status["state"] == "done", status.get("error", "failed"))
        return status["result"]
    report = registry.run(args.id, inputs)
    check("base64" in report, "not_binary")
    raw = b64decode(report.pop("base64"), validate=True)
    atomic_new(dest, lambda path: path.write_bytes(raw))
    return report
