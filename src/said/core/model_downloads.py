"""Persist explicit download approvals, never external credentials or arbitrary URLs."""
import json
import os
from pathlib import Path
from uuid import uuid4

from .jobs import project_lock, write_receipt
from .model_readiness import _check_download_receipt, _identity
from .pack_catalog import plain_path, safe_relative_path
from .provenance import hash_json


def item(kind, variant, parent, folder, files):
    first = files[0]
    revision = first.get("revision") or first["url"].partition("/resolve/")[2].partition("/")[0]
    return {"id":uuid4().hex, "kind":kind, "variant":variant, "parent":str(parent),
            "folder":folder, "pin":hash_json(files), "release":revision or hash_json(files),
            "total":sum(row["size"] for row in files), "state":"queued", "done":0}


class Downloads:
    def __init__(self, path):
        self.path = path.with_suffix(".downloads.json")
        self.rows = []
        self.version = 0
        self.started = False

    def _read(self):
        if not os.path.lexists(self.path):
            return {"version":0, "rows":[]}
        info = plain_path(self.path)
        if info.st_nlink != 1 or info.st_size > 2**20:
            raise ValueError("invalid_model_setup")
        state = json.loads(self.path.read_bytes())
        if state.get("schema") != "said.downloads.v1" or not isinstance(state.get("rows"), list):
            raise ValueError("invalid_model_setup")
        return state

    def load(self):
        state = self._read()
        self.version = state["version"]
        self.rows = state["rows"]

    def save(self):
        guard = self.path.parent / ".model-setup-lock"
        guard.mkdir(parents=True, exist_ok=True)
        plain_path(guard, directory=True)
        if guard.resolve() != guard.absolute():
            raise ValueError("invalid_model_location")
        with project_lock(guard, "model-queue", write_status=False):
            if self._read()["version"] != self.version:
                raise ValueError("model_setup_changed")
            write_receipt(self.path, {"schema":"said.downloads.v1","version":self.version+1,
                                      "rows":self.rows}, replace_wait=1)
            self.version += 1


def remove_owned(job, pin, files, *, installed):
    """Refuse extra files, changed identities, links and unmanaged trees."""
    parent = Path(job["parent"])
    folder = job["folder"]
    drama = job["kind"] == "drama3"
    guard = parent / (("." if drama else ".said-")+folder+".lock")
    root = parent / folder if installed else guard / "pending"
    if not os.path.lexists(root) and not installed:
        return
    if root.resolve() != root or guard.resolve() != guard:
        raise ValueError("invalid_model_location")
    plain_path(guard, directory=True)
    with project_lock(guard, "model-remove", write_status=False):
        info = plain_path(root, directory=True)
        if not info.st_ino:
            raise ValueError("invalid_model_location")
        receipt = root / "said-install.json"
        records, directories = {}, {root}
        identities = {}
        for entry in files:
            if not safe_relative_path(entry["filename"]):
                raise ValueError("invalid_model_location")
            path = root / entry["filename"]
            for directory in path.parents:
                if directory == root:
                    break
                plain_path(directory, directory=True)
                directories.add(directory)
            if not installed and not os.path.lexists(path):
                path = path.with_suffix(path.suffix+".part")
            stamp = _identity(path)
            if not stamp[1] or plain_path(path).st_nlink != 1 or stamp[2] > entry["size"]:
                raise ValueError("invalid_model_location")
            if installed and list(stamp) != job["stamps"][entry["filename"]]:
                raise ValueError("model_setup_changed")
            records[path] = stamp
            identities[entry["filename"]] = list(stamp[:2])
        owner = None
        if drama:
            _check_download_receipt(receipt, {"schema":"said.drama3.install.v1","model":pin,
                                              "identity":next(iter(identities.values()))})
        else:
            owner = guard / f"pending-{info.st_dev:x}-{info.st_ino:x}.json"
            _check_download_receipt(owner, {"schema":f"said.{job['kind']}.pending.v1","model":pin,
                                            "root":[info.st_dev,info.st_ino],"files":identities})
            if installed or os.path.lexists(receipt):
                _check_download_receipt(receipt, {"schema":f"said.{job['kind']}.install.v1",**pin})
        if os.path.lexists(receipt):
            records[receipt] = _identity(receipt)
        if {p for d in directories for p in d.iterdir()} != (directories-{root}) | records.keys():
            raise ValueError("invalid_model_location")
        if owner:
            records[owner] = _identity(owner)
        for file, stamp in records.items():
            if _identity(file) != stamp or plain_path(file).st_nlink != 1:
                raise ValueError("model_setup_changed")
            file.unlink()
        for directory in sorted(directories, key=lambda p:-len(p.parts)):
            directory.rmdir()
