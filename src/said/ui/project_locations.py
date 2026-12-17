"""Persist local volumes by identity. No project paths accepted over HTTP."""
from pathlib import Path
import uuid

from said.core.jobs import write_receipt
from .workspaces import plain, document, local_path

_SCHEMA = "said.locations.v1"
_MARK = ".said-library.json"


class LibraryChanged(ValueError):
    """The registered library set cannot be trusted for a version switch."""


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
            missing = object()
            record = document(base.parent, self.path.name, missing)
            if record is not missing:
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

    def _backup_scope(self):
        try:
            if self.failed:
                raise LibraryChanged
            missing = object()
            current = document(self.base.parent, self.path.name, missing)
            if current is missing:
                if len(self.roots) != 1:
                    raise LibraryChanged
            elif (not isinstance(current,dict) or current.get("schema") != _SCHEMA or
                  current.get("roots") != self.paths(self.roots) or current.get("default") != self.default):
                raise LibraryChanged
            missing_ids = set()
            for key, path in self.roots.items():
                if key == "home":
                    continue
                try:
                    path.stat()
                except FileNotFoundError:
                    if key not in self.offline:
                        raise LibraryChanged
                    missing_ids.add(key)
                    continue
                self.checked(key)
            return frozenset(missing_ids)
        except (ValueError, OSError) as exc:
            raise LibraryChanged from exc

    def _registry_snapshot(self, budget, publish):
        from .project_snapshots import _copy
        from said.core.provenance import hash_file
        if not self.path.exists():
            return
        pin = hash_file(self.path)
        budget.members.add(("registry", pin))
        target = local_path(self.base.parent, ".said-history/locations/" + pin)
        before = budget.total
        budget.charge(target, self.path.stat().st_size)
        if publish:
            _copy(self.path, target, pin)
        else:
            device = self.path.stat().st_dev
            _, used = budget.volumes.get(device, (None, 0))
            budget.volumes[device] = self.base.parent, used + budget.total - before

    def _available_projects(self, excluded=None):
        for key in self.roots:
            if key in (self.offline if excluded is None else excluded):
                continue
            root = self.checked(key)
            if key == "home" and not root.exists():
                continue
            for folder in root.iterdir():
                if folder.is_dir() and self.identity(folder):
                    yield folder

    def _print_roots(self, excluded):
        for key in self.roots:
            if key not in excluded:
                yield self.base.parent if key=="home" else self.checked(key)

    @staticmethod
    def _check_languages(folder):
        from .project_create import BrowserProjects
        record = document(folder, "start.json")
        if not isinstance(record, dict) or record.get("schema") != "said.ui.start.v1":
            raise ValueError("Invalid project header")
        targets = record.get("targets", [record.get("target")])
        if (not isinstance(targets, list) or not 1 <= len(targets) <= 32 or
                "targets" in record and (not all(isinstance(t,str) for t in targets) or len(set(targets)) != len(targets))):
            raise ValueError("Invalid project languages")
        for index in range(len(targets)):
            try:
                BrowserProjects._checked_job(folder, record, index)
            except (TypeError, KeyError) as exc:
                raise ValueError("Invalid project configuration") from exc

    def backup_plan(self):
        from .project_snapshots import BackupBudget, checkpoint_print
        plan = BackupBudget()
        plan.excluded = self._backup_scope()
        self._registry_snapshot(plan, False)
        for root in self._print_roots(plan.excluded):
            checkpoint_print(root, plan, publish=False)
        for folder in self._available_projects(plan.excluded):
            self._check_languages(folder)
            plan.members.add(("project",folder))
            plan.estimate(folder)
        plan.check_space()
        plan.seen.clear()
        return plan

    def backup_bytes(self):
        return self.backup_plan().total

    def checkpoint(self, budget=None):
        from .project_snapshots import BackupBudget, snapshot, _generation, checkpoint_print, print_generation
        excluded = self._backup_scope()
        budget = budget if budget is not None else BackupBudget()
        if excluded != budget.excluded:
            raise LibraryChanged
        self._registry_snapshot(budget, True)
        books = {root: checkpoint_print(root,budget) for root in self._print_roots(excluded)}
        folders = tuple(self._available_projects(excluded))
        budget.members.update(("project",folder) for folder in folders)
        if budget.expected is not None and budget.expected != budget.members:
            raise LibraryChanged
        generations = {}
        for folder in folders:
            self._check_languages(folder)
            snapshot(folder, budget, generations=generations)
        # Another process can edit an earlier project during a long backup.
        # Avoid a third complete read of large recordings.
        if self._backup_scope() != excluded:
            raise LibraryChanged
        if (books != {root: print_generation(root) for root in self._print_roots(excluded)} or
                set(folders) != set(self._available_projects(excluded)) or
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
        if data.get("action") in ("catalog","rescue"):
            from .project_create import _PROJECT_DIR
            from .project_snapshots import project_catalog, recover
            if handler.server.device:
                return handler.deny()
            root = locations.checked(data["id"])
            if set(data)=={"action","id","offset"} and data["action"]=="catalog":
                result = project_catalog(root,data["offset"])
            elif set(data)=={"action","id","owner","pin"} and data["action"]=="rescue":
                owner = data["owner"]
                if not _PROJECT_DIR.fullmatch(owner) or len(data["pin"])!=64:
                    raise ValueError
                parent = choose("folder")
                if not parent:
                    return handler.json({"cancelled":True})
                if handler.server.retiring.is_set() or root!=locations.checked(data["id"]):
                    raise ValueError
                result = recover(local_path(root,owner),data["pin"],parent,from_catalog=True)
            else:
                raise ValueError
        elif data == {"action":"pick"}:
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
