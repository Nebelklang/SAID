"""Private German address preferences. No model or catalogue may write these."""
from hashlib import sha256
from pathlib import Path
import re
import json
from functools import lru_cache
from .packs import store_path
from .jobs import write_receipt, project_lock
from .provenance import hash_json

EMPTY={"form":"inherit","note":""}


def policy(job):
    from ..ui.project_plan import latest
    from ..ui.workspaces import document
    root=Path(job).absolute()
    name=(latest(root) or {}).get("franchise","").strip()
    shared=store_path().parent/"personal-rules"
    file=sha256(name.casefold().encode()).hexdigest()+".json"
    family=document(shared,file,{}) if name else {}
    local=document(root,"address-policy.json",{})
    return {"franchise":name,"family":family.get("rule",EMPTY),
            "project":local.get("project",EMPTY),"lines":local.get("lines",{}),
            "revision":hash_json([name,family,local])}, shared, file


def resolve(state,identifier):
    for scope,rule in (("line",state["lines"].get(identifier,EMPTY)),
                       ("project",state["project"]),("family",state["family"])):
        if rule["form"]!="inherit":
            return {"scope":scope,**rule}


def update(job,identifier,data):
    if data["scope"] not in ("line","project","family") or data["form"] not in ("formal","informal","inherit"):
        raise ValueError
    note=data["note"]
    if not isinstance(note,str) or len(note)>500:
        raise ValueError
    rule={"form":data["form"],"note":note.strip()}
    if rule["form"]=="inherit" and rule["note"]:
        raise ValueError
    state,shared,file=policy(job)
    shared.mkdir(parents=True,exist_ok=True)
    with project_lock(shared,"address",write_status=False), project_lock(job,"address",write_status=False):
        state,shared,file=policy(job)
        if state["revision"]!=data["revision"]:
            raise ValueError
        if data["scope"]=="family":
            if not state["franchise"]:
                raise ValueError
            write_receipt(shared/file,{"rule":rule})
        else:
            if data["scope"]=="line":
                state["lines"][identifier]=rule
            else:
                state["project"]=rule
            write_receipt(Path(job)/"address-policy.json",{"project":state["project"],"lines":state["lines"]})


def apply(packet,rule):
    if not rule or packet["query"].get("conditions",{}).get("use","direct")!="direct":
        return
    packet["personal_address"]=rule
    def address(item):
        return item.get("check",{}).get("kind")=="address_form"
    packet["decisions"]=[x for x in packet["decisions"] if not address(x)]
    packet["conflicts"]=[x for x in packet["conflicts"] if not (
        x.get("kind")=="decisions" and x.get("material") and all(map(address,x["material"])))]


def check(rule,text,result):
    if not rule or not isinstance(text,str):
        return
    wrong = _patterns()[rule["form"]]
    if wrong.search(text):
        result["ok"]=False
        result.setdefault("errors",[]).append("Personal address rule: "+rule["form"])


@lru_cache(maxsize=1)
def _patterns():
    path=Path(__file__).parents[1]/"locales"/"de"/"address.json"
    values=json.loads(path.read_text(encoding="utf-8"))
    return {key:re.compile(value,re.I if key=="formal" else 0) for key,value in values.items()}
