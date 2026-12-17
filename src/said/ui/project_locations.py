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

    @staticmethod
    def identity(folder):
        # Original folder names end in a random 128-bit project ID.
        # Only adopt a renamed directory if one previous, missing owner matches.
        from .project_create import _PROJECT_DIR
        from said.core.provenance import hash_file
        start = local_path(folder,"start.json")
        if not start.is_file():
            return None
        index = local_path(folder.parent,".said-index")
        if _PROJECT_DIR.fullmatch(folder.name):
            return folder.name
        if folder.name.startswith(".") or not index.is_dir():
            return None
        digest = hash_file(start)
        matches = []
        for path in index.glob("*.said"):
            if not _PROJECT_DIR.fullmatch(path.stem) or local_path(folder.parent,path.stem).exists():
                continue
            row = document(index,path.name)
            if (isinstance(row,dict) and row.get("schema")=="said.project.v1"
                    and row.get("folder")==path.stem and row.get("original_start")==digest):
                matches.append(path.stem)
        if len(matches)!=1:
            return None
        for other in folder.parent.iterdir():
            if other==folder or other.name.startswith(".") or not other.is_dir():
                continue
            source = local_path(other,"start.json")
            if source.is_file() and hash_file(source)==digest:
                return None
        return matches[0]

    def workspace_id(self, folder, workspace, read_only):
        # Keep IDs outside imported data. Never take an ID from a project file.
        from said.core.provenance import hash_file
        owner = self.identity(folder)
        if not owner:
            return workspace.id
        library = next(key for key,path in self.roots.items() if path==folder.parent)
        name = f".said-history/ids/{library}/{owner}/{workspace.root.name}.json"
        key = hash_file(local_path(folder,"start.json"))
        row = document(self.base.parent,name)
        if row is None:
            if not read_only:
                write_receipt(local_path(self.base.parent,name),
                              {"schema":"said.workspace.id.v1","start":key,"id":workspace.id},create_only=True)
            return workspace.id
        if (not isinstance(row,dict) or row.get("schema")!="said.workspace.id.v1"
                or not isinstance(row.get("id"),str) or len(row["id"])!=20
                or any(c not in "0123456789abcdef" for c in row["id"])):
            raise ValueError("Invalid identity")
        return row["id"] if row["start"]==key else workspace.id

    def _available_projects(self):
        for key in self.roots:
            if key in self.offline:
                continue
            root = self.checked(key)
            if key == "home" and not root.exists():
                continue
            for folder in root.iterdir():
                if folder.is_dir() and self.identity(folder):
                    yield folder

    def _print_roots(self):
        for key in self.roots:
            if key not in self.offline:
                yield self.base.parent if key=="home" else self.checked(key)

    def backup_plan(self):
        from .project_snapshots import BackupBudget, checkpoint_print
        plan = BackupBudget()
        for root in self._print_roots():
            checkpoint_print(root, plan, publish=False)
        for folder in self._available_projects():
            plan.estimate(folder)
        plan.check_space()
        plan.seen.clear()
        return plan

    def backup_bytes(self):
        return self.backup_plan().total

    def checkpoint(self, budget=None):
        from .project_snapshots import snapshot, _generation, checkpoint_print, print_generation
        books = {root: checkpoint_print(root,budget) for root in self._print_roots()}
        folders = tuple(self._available_projects())
        generations = {}
        for folder in folders:
            snapshot(folder, budget, generations=generations)
        # Another process can edit an earlier project during a long backup.
        # Avoid a third complete read of large recordings.
        if (books != {root: print_generation(root) for root in self._print_roots()} or
                set(folders) != set(self._available_projects()) or
                any(_generation(folder) != generations[folder] for folder in folders)):
            raise ValueError("Changed project during backup")

    def register(self, folder, group):
        # Adopt old job-N and locale-v1 trees without changing any source paths.
        try:
            owner = self.identity(folder) or folder.name
            index = local_path(folder.parent, ".said-index/" + owner + ".said")
            if index.exists():
                old = document(index.parent,index.name)
                if not isinstance(old,dict) or old.get("schema")!="said.project.v1" or old.get("folder")!=owner:
                    self.unindexed += 1
                return
            from said.core.provenance import hash_file
            record = {"schema":"said.project.v1","folder":owner,"project_id":owner[-32:],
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
        root = parent if local_path(parent,_MARK).is_file() else local_path(parent,"SAID-Projects")
        for key, path in self.roots.items():
            if path in (parent,root):
                self.checked(key)
                return {**self.describe(),"selected":key}
            if root.is_relative_to(path) or path.is_relative_to(root):
                raise ValueError
        if root.exists():
            mark = document(root,_MARK)
            if not isinstance(mark,dict) or mark.get("schema") != _SCHEMA:
                raise ValueError
            key = mark.get("id")
            if key == "home" or key not in self.roots:
                raise ValueError
            try:
                self.roots[key].lstat()
            except FileNotFoundError:
                self.save(self.default,{**self.roots,key:root})
                self.offline.discard(key)
                return {**self.describe(),"selected":key,"restart":True}
            raise ValueError("Duplicate library")
        if len(self.roots) >= 64 or self.failed:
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
        if previous is not None:
            from .project_snapshots import _copy
            from said.core.provenance import hash_file
            pin = hash_file(self.path)
            _copy(self.path,local_path(self.base.parent,".said-history/locations/"+pin),pin)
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
