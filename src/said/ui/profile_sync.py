"""Opt-in signed catalogue checks. Local policy is outside the pack store."""
import re
import threading
import time
from ..core.jobs import write_receipt
from ..core.packs import PackStore, store_path
from .workspaces import document, local_path

_lock = threading.Lock()
_file = "profile-sync.json"


def settings():
    return document(store_path().parent, _file, {})


def status():
    state = settings()
    listing = PackStore().list()
    return {"enabled":bool(state.get("auto")), "result":state.get("result",""),
            "release":listing.get("release",""),"items":[p["id"] for p in listing["packs"]],
            "source":state["source"] if state.get("source","").startswith("https://") else "","key":state.get("key",""),
            "rollback":listing.get("rollback",False),"checked":state.get("checked",0),
            "configured":bool(state.get("source") and state.get("key") and listing["packs"])}


def sync(data):
    with _lock:
        state = settings()
        path = local_path(store_path().parent,_file)
        action = data.get("action")
        if action in ("startup","update"):
            if action=="startup" and not state.get("auto"):
                return
            if not state.get("source") or not state.get("key"):
                if action=="update":
                    raise ValueError("No signed profile source")
                return
        elif action=="set_auto":
            if type(data.get("auto")) is not bool:
                raise ValueError("Invalid preference")
            if data["auto"] and not (state.get("source") and state.get("key") and PackStore().list()["packs"]):
                raise ValueError("No signed profile source")
            write_receipt(path,{"auto":data["auto"],"result":"scheduled" if data["auto"] else "paused"})
            return
        elif action=="off":
            write_receipt(path,{"auto":False,"result":"paused"})
            return
        elif action=="rollback":
            PackStore().rollback()
            write_receipt(path,{"auto":False,"result":"rollback"})
            return
        elif action=="install":
            source = data["source"].strip()
            key = data["key"].strip()
            pin = data["pin"].strip()
            if source=="folder":
                from .disc_session import choose
                source = choose("folder")
                if not source:
                    return {"cancelled": True}
            elif re.match(r"^[A-Za-z]:[\\/]",source):
                from .disc_session import confirm_folder
                source = confirm_folder(source)
                if not source:
                    return {"cancelled": True}
            elif not re.fullmatch(r"https://raw\.githubusercontent\.com/[\w-]+/said-profiles/[\w.-]+",source,re.I):
                raise ValueError
            if not (key or pin) or data["auto"] and not key:
                raise ValueError
            state = {"source":source,"key":key,"auto":data["auto"] is True}
        else:
            raise ValueError
        store = PackStore(source=state["source"],public_key=state["key"] or None,
                          pin=(pin or None) if action=="install" else None)
        try:
            if action=="install":
                ids = list(dict.fromkeys(data["ids"].split()))
                if not ids or len(ids)>100:
                    raise ValueError
                result = store.install(ids)
            else:
                result = store.update()
        except Exception:
            if action=="startup":
                write_receipt(path,{"checked":int(time.time()),"result":"failed"})
                return
            raise
        write_receipt(path,{**state,"checked":int(time.time()),
                            "result":"updated" if result.get("changed") else "current"})


def startup():
    try:
        if settings().get("auto"):
            from ..core import diagnostics
            with diagnostics.job("profile_update") as run:
                run.step("verify")
                sync({"action":"startup"})
                if settings().get("result")=="failed":
                    run.failure("transport")
    except (OSError,ValueError,TypeError,KeyError):
        return


def handle(handler,data):
    projects=handler.server.browser_projects
    if not projects or projects.read_only or getattr(handler.server,"device",False) or handler.server.retiring.is_set():
        return handler.deny()
    try:
        if data.get("action")!="status":
            if data.get("action") not in ("install","rollback","off","set_auto","update"):
                raise ValueError
            response = sync(data)
            if response is not None:
                return handler.json(response)
        handler.json(status())
    except (OSError,ValueError,KeyError,TypeError,AttributeError,RuntimeError,ImportError):
        handler.json({"error":"profile_sync_failed"},422)
