"""Local installation records and revocable browser bindings. Never accept browser paths."""
import base64
import hashlib
import json
from pathlib import Path
import secrets
from threading import Lock

from ..core import wasm_runtime as wasm
from ..core.capabilities import Registry, check, decode, fields, new_destination, read_bytes
from ..core.jobs import atomic_new, project_lock
from ..core.pack_catalog import plain_path
from .disc_session import choose


def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()


def picked(kind):
    value = choose(kind)
    if not value:
        raise Cancelled
    return Path(value)


class Cancelled(Exception):
    pass


def package(raw, *, importing=False):
    data = decode(raw.decode("utf-8-sig"))
    if importing and isinstance(data, dict) and "schema" in data:
        check(len(raw) <= 65536, "invalid_manifest")
        wasm.validate_manifest(data)
        module = read_bytes(picked("module"), wasm.MODULE_LIMIT, ())
        spec = data
    else:
        fields(data, "manifest wasm")
        spec = data["manifest"]
        wasm.validate_manifest(spec)
        module = base64.b64decode(data["wasm"], validate=True)
    check(len(module) <= wasm.MODULE_LIMIT, "file_too_large")
    wasm._validate_layout(module)
    encoded = json.dumps({"manifest":spec,"wasm":base64.b64encode(module).decode("ascii")},
                         sort_keys=True, separators=(",",":"), ensure_ascii=False).encode()
    check(len(encoded) <= 800000, "file_too_large")
    info = dict(spec, key=fingerprint(encoded), sha256=fingerprint(module), bytes=len(module))
    return info, module, encoded


class AddonManager:
    def __init__(self, root, workspaces):
        self.root = root / "binary-addons"
        self.workspaces = workspaces
        self.lock = Lock()
        self.registry = Registry.managed()
        self.items = {}
        self.invalid = 0
        self.active = self.pending = self.destination = None
        self.last = None
        self.revision = secrets.token_hex(16)
        if self.root.exists():
            plain_path(self.root, directory=True)
            for path in self.root.glob("*.said-addon"):
                try:
                    check(len(self.items)<64, "addon_limit")
                    info, _, _ = self.load(path)
                    self.items[info["key"]] = info
                except (ValueError, KeyError, TypeError, OSError, RuntimeError, RecursionError):
                    self.invalid += 1

    def load(self, path):
        plain_path(path)
        result = package(read_bytes(path, 800000, [self.root]))
        check(path.stem == result[0]["key"], "addon_changed")
        return result

    def projects(self):
        rows = []
        for ws in list(self.workspaces.values()):
            if ws.read_only or hasattr(ws,"sandbox_names"):
                continue
            meta = ws.metadata()
            disc = meta.get("disc") or {}
            start = meta.get("start") or {}
            title = start.get("work") or (disc.get("title") if disc.get("title_basis") in ("metadata","profile") else "")
            edition = start.get("edition") or disc.get("edition") or disc.get("platform")
            rows.append(dict(id=ws.id, label=meta["label"], title=title or "", edition=edition or ""))
        return rows

    def snapshot(self):
        return dict(revision=self.revision, items=list(self.items.values()), projects=self.projects(),
                    active=self.active, pending=self.pending[0] if self.pending else None,
                    output=self.destination.name if self.destination else None,
                    invalid=self.invalid, runtime=wasm.NODE.is_file(), last=self.last)

    def ensure_idle(self):
        with self.registry.lock:
            check(not any(not job.finished() for job in self.registry.jobs.values()), "addon_busy")

    def change(self, data):
        action = data.get("action")
        check(data.get("revision") == self.revision, "addon_stale")
        self.ensure_idle()
        if action == "backup":
            fields(data,"revision action key")
            key = data["key"]
            check(key in self.items, "unavailable")
            info, _, encoded = self.load(self.root/(key+".said-addon"))
            return dict(name=info["id"]+"-"+info["key"][:12]+".said-addon", package=encoded.decode())
        if action == "inspect":
            fields(data,"revision action")
            info, _, encoded = package(read_bytes(picked("addon"),800000,()),importing=True)
            self.pending = (dict(info, stage="install"), encoded)
        elif action == "install":
            info, encoded = self.confirm(data, "install")
            key = info["key"]
            check(len(self.items)<64 or key in self.items, "addon_limit")
            self.root.mkdir(parents=True,exist_ok=True)
            plain_path(self.root,directory=True)
            with project_lock(self.root,"install",write_status=False):
                path = self.root / (key+".said-addon")
                if not path.exists():
                    atomic_new(path, lambda p:p.write_bytes(encoded))
                stored, _, _ = self.load(path)
            self.items[key] = stored
            self.pending = None
        elif action == "source":
            fields(data,"revision action key project")
            key = data["key"]
            check(key in self.items, "unavailable")
            info, module, _ = self.load(self.root/(key+".said-addon"))
            project = data["project"]
            self.match(project,info)
            check(wasm.NODE.is_file(), "wasm_runtime")
            source = picked("source")
            tool = wasm.bind_input(self.items[key],info["sha256"],module,source)
            self.pending = (dict(info,stage="enable",project=project,source=source.name,
                                 size=tool.description["input_bytes"]),tool)
        elif action == "enable":
            info, tool = self.confirm(data, "enable")
            self.match(info["project"], info)
            self.registry.target = {k:info[k] for k in ("title","edition")}
            self.registry.tools = {tool.id:tool}
            self.active = info
            self.pending = self.destination = None
        elif action in ("disable","discard","output","inline"):
            fields(data,"revision action")
            if action == "disable":
                self.registry.tools = {}
                self.registry.target = {"title":"","edition":""}
                self.active = self.pending = self.destination = None
            elif action == "discard":
                self.pending = None
            elif action == "output":
                check(self.active and self.active["schema"]==wasm.STREAM, "unavailable")
                self.destination = new_destination(picked("output"))
            else:
                self.destination = None
        else:
            raise ValueError("invalid_inputs")
        if action not in ("inspect","install","discard"):
            self.last = None
        self.revision = secrets.token_hex(16)
        # Inspecting another package does not change the active module, source
        # or output. Keep its finished job reachable after cancel or install.
        if self.last is not None:
            self.last = dict(self.last,revision=self.revision)
        return self.snapshot()

    def match(self, project, info):
        if project != "":
            check(any(row["id"]==project and row["title"]==info["title"] and row["edition"]==info["edition"]
                      for row in self.projects()), "edition")

    def confirm(self,data,stage):
        fields(data,"action revision key sha256 confirmed")
        check(self.pending and data["confirmed"] is True, "wasm_approval")
        info, value = self.pending
        check(info["stage"]==stage and data["key"]==info["key"] and data["sha256"]==info["sha256"],
              "wasm_approval")
        return info, value

    def start(self, key, data):
        fields(data,"revision inputs")
        check(data["revision"]==self.revision and self.active and not self.pending, "addon_stale")
        self.match(self.active["project"], self.active)
        self.ensure_idle()
        job = self.registry.start(key, data["inputs"], background=True, destination=self.destination)
        self.last = dict(job=job.id,values=data["inputs"],revision=self.revision)
        return job.snapshot()
