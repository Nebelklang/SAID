"""Local diagnostics. All inbound UI telemetry is a short allowlisted enum, never text."""
from collections import deque
from threading import Lock
from time import monotonic

from ..core import diagnostics


def handle(handler, data):
    server = handler.server
    projects = server.browser_projects
    if not projects or projects.read_only or server.retiring.is_set():
        handler.deny()
        return
    action = data.get("action")
    if data == {"action":"overview"}:
        handler.json({"enabled":diagnostics.enabled(), **diagnostics.overview(100)})
        return
    if action == "detail" and set(data)=={"action","job_id"}:
        handler.json(diagnostics.detail(data["job_id"]))
        return
    if action == "report" and set(data)=={"action","job_id","confirmed"}:
        result = diagnostics.for_export(data["job_id"],confirmed=data["confirmed"])
        if result:
            from said import __version__
            handler.json({"schema":"said.diagnostics.job.v1","said_version":__version__,**result})
            return
    if (action=="issue" and set(data)=={"action","view","problem"}
            and data["problem"] in ("unhandled","rejection","timeout","service","conflict","unavailable","stuck","unclear","slow")
            and data["view"] in diagnostics._VIEWS):
        if diagnostics.enabled() and server.issue_window.allow(data["problem"]):
            with diagnostics.job("ui") as run:
                run.failure(data["problem"],view=data["view"])
            handler.json({"received":bool(diagnostics.detail(run.job_id)["events"]),"id":run.job_id})
            return
        handler.json({"received":False})
        return
    handler.json({"error":"invalid_body"},400)


class IssueWindow:
    """Bound notifications per server. Group repeated failures within a burst."""
    def __init__(self):
        self.lock = Lock()
        self.recent = deque(maxlen=8)

    def allow(self, problem):
        with self.lock:
            now = monotonic()
            if self.recent and ((self.recent[-1][1]==problem and self.recent[-1][0] > now - 2) or
                                len(self.recent)==self.recent.maxlen and self.recent[0][0] > now - 60):
                return False
            self.recent.append((now,problem))
            return True

# Only these transitions have a lasting effect or invoke expensive analysis.
# Polling, typing, chat messages and paths must never become event payloads.
def track(handler, data):
    path = handler.path
    action = data.get("action")
    if type(action) is not str:
        action = ""
    if path == "/api/lifecycle" and action in ("check","prepare_install","prepare_auto","prepare_rollback",
                                                "confirm_switch","set_auto_update","install","rollback"):
        step = "verify" if action=="check" else "prepare" if action.startswith("prepare_") else "save" if action=="set_auto_update" else "publish"
        return "software_update",step
    if path == "/api/profile-sync" and action in ("install","update","rollback","set_auto","off"):
        return "profile_update", "save" if action in ("set_auto","off") else "publish"
    if path == "/api/project-external" and action in ("pick","path","preview","group"):
        return "external_import", "analyze" if action in ("preview","group") else "select"
    if path == "/api/project-portable" and action in ("download","restore","preview","upload"):
        return "portable", "export" if action=="download" else "validate" if action=="preview" else "import"
    if path in ("/api/chat","/api/texture"):
        return ("chat","infer") if path=="/api/chat" else ("texture","render")
    if path == "/api/disc":
        if data.get("edition") in ("pick","languages","animations"):
            return "game_scan","analyze"
        if data.get("edition") in ("export","build_archives"):
            return "game_package","export"
    if path == "/api/project-plan":
        return "project_plan","save"
    if path == "/api/project-recording" and action=="connect":
        return "recordings","load"
    parts = path.split("/")
    if len(parts)==5 and parts[:3]==["","api","workspaces"]:
        section=parts[4]
        if section=="assistant":
            return "chat","infer"
        if section in ("text-export","format-export") and action!="options":
            return "text_export","export"
        if section=="text-editor" and action=="save":
            return "text_edit","save"
        if section=="bible":
            return "bible","review"
    if len(parts)==5 and parts[:3]==["","api","games"]:
        if parts[4]=="packages":
            return "game_package","export"
        if parts[4] in ("wwise","iostore","rescan"):
            return "game_scan","analyze"
    return None


def begin(handler, data):
    projects = handler.server.browser_projects
    if not projects or projects.read_only or not diagnostics.enabled():
        return
    selected = track(handler,data)
    if selected:
        kind, phase = selected
        handler.diagnostic_run = handler.log_stack.enter_context(diagnostics.job(kind))
        handler.diagnostic_run.step(phase)


def reply(run, status):
    if status >= 400:
        problem = {403:"access",404:"missing",408:"timeout",409:"conflict",412:"mismatch",
                   415:"unsupported",422:"invalid",429:"busy",502:"service",503:"unavailable",
                   504:"timeout"}.get(status,"service" if status>=500 else "invalid")
        run.failure(problem)
    return run.job_id

