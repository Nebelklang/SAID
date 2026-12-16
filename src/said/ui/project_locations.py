"""Persist local volumes by identity. No project paths accepted over HTTP."""
from pathlib import Path
import uuid

from said.core.jobs import write_receipt
from .workspaces import plain, document, local_path

_SCHEMA = "said.locations.v1"
_MARK = ".said-library.json"


class Locations:
    def __init__(self, base):
        self.base = base
        self.path = local_path(base.parent, "project-locations.json")
        self.default = "home"
        self.roots = {"home":base}
        self.offline = set()
        self.unindexed = 0
        self.failed = False
        try:
            record = document(base.parent, self.path.name)
            if record is not None:
                if record["schema"] != _SCHEMA or not isinstance(record["roots"],dict):
                    raise ValueError
                for key, path in record["roots"].items():
                    if uuid.UUID(key).hex != key or not Path(path).is_absolute():
                        raise ValueError
                    self.roots[key] = Path(path)
                self.default = record["default"]
                if self.default not in self.roots:
                    raise ValueError
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            self.failed = True

    def checked(self, key):
        path = plain(self.roots[key])
        if key != "home":
            mark = document(path, _MARK)
            if not isinstance(mark,dict) or mark.get("id") != key or mark.get("schema") != _SCHEMA:
                raise ValueError("Unavailable project library")
        return path

    def folders(self):
        for key in self.roots:
            try:
                root = self.checked(key)
                if root.is_dir():
                    yield from root.iterdir()
            except (ValueError, OSError):
                self.offline.add(key)

    def register(self, folder, group):
        # Adopt old job-N and locale-v1 trees without changing any source paths.
        try:
            index = local_path(folder.parent, ".said-index/" + folder.name + ".said")
            if index.exists():
                old = document(index.parent,index.name)
                if not isinstance(old,dict) or old.get("schema")!="said.project.v1" or old.get("folder")!=folder.name:
                    self.unindexed += 1
                return
            from said.core.provenance import hash_file
            record = {"schema":"said.project.v1","folder":folder.name,
                      "jobs":[ws.root.name for ws in group.values()],
                      "original_start":hash_file(local_path(folder,"start.json"))}
            from .project_snapshots import _copy
            _copy(local_path(folder,"start.json"),local_path(index.parent,"originals/"+record["original_start"]),record["original_start"])
            write_receipt(index,record,create_only=True)
        except (ValueError,OSError):
            self.unindexed += 1

    def describe(self):
        return {"unindexed":self.unindexed,"default":self.default, "failed":self.failed,
                "roots":[{"id":key, "name":p.drive+" / "+p.parent.name+" / "+p.name+" · "+key[:6],
                          "offline":key in self.offline} for key,p in self.roots.items()]}

    def pick(self, chosen):
        if not chosen:
            return self.describe()
        parent = plain(Path(chosen))
        if not parent.is_dir() or parent.is_relative_to(self.base.parent / ".said-history"):
            raise ValueError
        root = local_path(parent, "SAID-Projects")
        for key, path in self.roots.items():
            if path in (parent,root):
                self.checked(key)
                return {**self.describe(),"selected":key}
            if root.is_relative_to(path) or path.is_relative_to(root):
                raise ValueError
        if root.exists() or len(self.roots) >= 64 or self.failed:
            raise ValueError
        key = uuid.uuid4().hex
        root.mkdir()
        write_receipt(root / _MARK, {"schema":_SCHEMA,"id":key}, create_only=True)
        self.save(self.default, {**self.roots, key:root})
        return {**self.describe(),"selected":key}

    def save(self, key, roots):
        if self.failed or key not in self.roots:
            raise ValueError
        previous = document(self.base.parent, self.path.name)
        if previous is not None and (previous.get("schema") != _SCHEMA
                or previous.get("default") != self.default or previous.get("roots") != self.paths(self.roots)):
            raise ValueError
        if previous is None and len(self.roots) != 1:
            raise ValueError
        write_receipt(self.path, {"schema":_SCHEMA,"default":key,"roots":self.paths(roots)})
        self.default, self.roots = key, roots

    @staticmethod
    def paths(roots):
        return {key:str(path) for key,path in roots.items() if key != "home"}


def handle(handler, data):
    from .disc_session import choose
    projects = handler.server.browser_projects
    if not projects or projects.read_only or handler.server.retiring.is_set():
        return handler.deny()
    try:
        locations = projects.locations
        if data == {"action":"pick"}:
            chosen = choose("folder")
            with projects.lock:
                result = locations.pick(chosen)
        elif set(data) == {"action","id"} and data["action"] == "default":
            with projects.lock:
                locations.checked(data["id"])
                locations.save(data["id"], locations.roots)
                result = locations.describe()
        else:
            raise ValueError
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return handler.json({"error":"locationUnavailable"},422)
    handler.json(result)
