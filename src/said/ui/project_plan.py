"""User intent, independent of production identity and media evidence."""
from said.core.jobs import project_lock, write_receipt
from .workspaces import document, local_path

GOALS = ("dub", "voice", "translate", "subtitles", "sync", "text", "texture", "frames")
SCHEMA = "said.ui.plan.v1"
METHODS = ("seed_vc", "rvc", "record", "import", "infill", "render", "edit", "timing", "repair", "original", "bypass")


def _defaults(value):
    if not isinstance(value, dict) or set(value) - {"franchise", "series", "project"}:
        raise ValueError("Invalid default scope")
    for chain in value.values():
        if (not isinstance(chain, dict) or set(chain) != {"source", "conversion"}
                or chain["source"] not in ("", "original", "render", "infill", "record", "import")
                or chain["conversion"] not in ("", "bypass", "rvc", "seed_vc")
                or not any(chain.values())):
            raise ValueError("Invalid voice chain")
    return value


def _task(row):
    fields = {"character", "chapter", "take", "all", "methods", "note", "range_ms"}
    if not isinstance(row, dict) or set(row) != fields or type(row["all"]) is not bool:
        raise ValueError("Invalid task")
    result = dict(row)
    for key in ("character", "chapter", "take", "note"):
        value = row[key]
        if (not isinstance(value, str) or len(value) > (400 if key == "note" else 160)
                or (value and not value.isprintable())):
            raise ValueError("Invalid task label")
        result[key] = value.strip()
    if row["all"] == bool(result["character"] or result["chapter"] or result["take"]):
        raise ValueError("Choose a scope")
    methods = row["methods"]
    if (not isinstance(methods, list) or not methods or any(key not in METHODS for key in methods)
            or len(set(methods)) != len(methods)):
        raise ValueError("Invalid task methods")
    if (("original" in methods and set(methods) & {"render", "infill", "record", "import"})
            or ("bypass" in methods and set(methods) & {"seed_vc", "rvc"})):
        raise ValueError("Conflicting voice methods")
    result["methods"] = [method for method in METHODS if method in methods]
    span = row["range_ms"]
    if span is not None and (not result["take"] or not isinstance(span, list) or len(span) != 2
                             or any(type(ms) is not int for ms in span)
                             or not 0 <= span[0] < span[1] <= 86400000):
        raise ValueError("Invalid take interval")
    return result


def validate(value, *, medium=None):
    """Treat the same selection and methods as one task unless directed differently."""
    plan = _normalise(value, medium=medium)
    seen = []
    for task in plan.get("tasks", []):
        if task in seen:
            raise ValueError("Duplicate project task")
        seen.append(task)
    return plan


def _normalise(value, *, medium=None):
    if not isinstance(value, dict) or set(value) - {"tasks", "defaults"} != {"goals", "franchise", "series"}:
        raise ValueError("Invalid plan")
    goals = value["goals"]
    tasks = value.get("tasks", [])
    defaults = _defaults(value.get("defaults", {}))
    if not isinstance(tasks, list) or len(tasks) > 32:
        raise ValueError("Invalid task list")
    if (not isinstance(goals, list) or not (goals or tasks or defaults) or any(key not in GOALS for key in goals)
            or len(set(goals)) != len(goals) or ("sync" in goals and "subtitles" not in goals)):
        raise ValueError("Invalid goals")
    if ((medium == "game" and "frames" in goals)
            or (medium in ("film", "episode") and any(k in goals for k in ("text", "texture")))):
        raise ValueError("Goal does not match medium")
    for label in (value["franchise"], value["series"]):
        if not isinstance(label, str) or len(label) > 100 or (label and not label.isprintable()):
            raise ValueError("Invalid collection")
    if any(key in defaults and not value[key].strip() for key in ("franchise", "series")):
        raise ValueError("Missing collection name")
    return {"goals": [key for key in GOALS if key in goals],
            **({"defaults": defaults} if defaults else {}),
            **({"tasks": [_task(row) for row in tasks]} if tasks else {}),
            "franchise": value["franchise"].strip(), "series": value["series"].strip()}


def latest(root):
    folder = local_path(root, "project-plans")
    if not folder.exists():
        return None
    version = max((int(p.stem) for p in folder.glob("[0-9]" * 8 + ".json")), default=0)
    if not version:
        return None
    data = document(root, f"project-plans/{version:08}.json")
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("version") != version:
        raise ValueError("Unreadable plan")
    # Earlier versions allowed repeats. Keep them editable so the user can
    # distinguish alternatives or remove the extra task on the next save.
    return {**_normalise(data.get("plan")), "version": version}


def describe(root):
    try:
        plan = latest(root)
    except (OSError, ValueError, RecursionError):
        return {"plan_error": True}
    return {"plan": plan} if plan else {}


def save(root, plan, expected, *, medium=None):
    plan = validate(plan, medium=medium)
    with project_lock(root, "project-plan", write_status=False, thread_wait=2.0):
        version = (latest(root) or {}).get("version", 0)
        if type(expected) is not int or expected != version or version >= 99999999:
            raise RuntimeError("Plan changed")
        version += 1
        write_receipt(local_path(root, f"project-plans/{version:08}.json"),
                      {"schema": SCHEMA, "version": version, "plan": plan}, create_only=True)
        return {**plan, "version": version}
