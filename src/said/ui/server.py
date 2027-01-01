"""Loopback HTTP surface with an in-memory browser session."""
from __future__ import annotations
from said._display_copy import messages as _said_display_copy

import hmac
import json
import math
import os
import socket
import re
import secrets
import uuid
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from threading import Condition, Event, Lock
from urllib.parse import parse_qs, urlsplit

from said import __version__
from said.core.jobs import JobLockedError
from said.game import plan as game_plan
from said.game.lines import page as lines_page
from said.text.job import TextJobError

from . import progress
from .assistant import TurnConflict
from .games import GameUnavailable
from . import bible_workspace
from .inbox import Conflict, Inbox, objects, short
from .project_create import ProjectInputError
from . import chat_api
from .assistant_store import AssistantStore
from .processes import ProcessConflict, ProcessReceiptWriteError
from .locales import interface_locales
from .sse import Events
from .workspaces import Workspace, local_path

LOOPBACK = "127.0.0.1"
SESSION = "ui-session.json"
MAX_BODY = 256 * 1024
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
       "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'none'; object-src 'none'")
ASSETS = {
    "/i18n/de/display.json": ("i18n/de/display.json", "application/json"),
    "/": ("static/index.html", "text/html"),
    "/style.css": ("static/style.css", "text/css"),
    "/startup.js": ("static/startup.js", "text/javascript"),
    **{f"/{name}.js": (f"static/{name}.js", "text/javascript")
       for name in ("app", "quick-audio", "mod-workspace", "role-voice", "project-plan", "voice-plan", "agent-links", "project-start", "project-external", "model-setup", "texture-models", "texture-preview", "dom", "audio", "feedback", "inbox", "bible", "games", "game-dialogues", "game-addons", "game-iostore", "game-wwise", "dash2", "addon-manager", "text-editor", "capabilities", "takes", "studio", "sound-studio", "smart-foley", "take-draft", "progress", "spectrogram", "spectrogram-worker")},
    "/mix-tracks.js": ("static/mix-tracks.js", "text/javascript"),
    "/game-mix.js": ("static/game-mix.js", "text/javascript"),
    "/share-clip.js": ("static/share-clip.js", "text/javascript"),
    "/scene-fetch.js": ("static/scene-fetch.js", "text/javascript"),
    "/scene-search.js": ("static/scene-search.js", "text/javascript"),
    "/project-storage.js": ("static/project-storage.js", "text/javascript"),
    "/project-format-export.js": ("static/project-format-export.js", "text/javascript"),
    "/project-portable.js": ("static/project-portable.js", "text/javascript"),
    "/diagnostic-log.js": ("static/diagnostic-log.js", "text/javascript"),
    "/mod-port.js": ("static/mod-port.js", "text/javascript"),
    "/print-reader.js": ("static/print-reader.js", "text/javascript"),
    "/print-region.js": ("static/print-region.js", "text/javascript"),
    "/print-studio.js": ("static/print-studio.js", "text/javascript"),
    "/visual-foley.js": ("static/visual-foley.js", "text/javascript"),
    **{f"/i18n/{lang}.json": (f"i18n/{lang}/strings.json", "application/json") for lang in interface_locales()},
}
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
CHAPTER = re.compile(r"[a-z0-9][a-z0-9_.-]{0,95}\Z")
CHAPTER_BLOCKS = ("crosswalk_unverified", "native_cut_unpinned", "no_jobs", "foreign_leases", "already_active",
                  "unavailable")
TAKE_STATES = ("rendered", "approved", "rejected", "working", "failed")
TAKE_BLOCKS = ("gpu_busy", "take_active", "tool_unavailable", "stale_take", "not_allowed")
TAKE_TOOL = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}\Z")
TAKE_QUERY = {"chapter", "after", "limit"}
MAX_TAKE_AUDIO = 64 * 1024 * 1024
PLAN_QUERY = {"target", "mode"}
OUTLINE_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/)[^\s,;]*")  # a validation message never carries a path
GAME_QUERY = {"scene", "speaker", "voiced", "category", "after", "limit"}
MEDIA = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".wav": "audio/wav"}


# https://fetch.spec.whatwg.org/#port-blocking
# Some Windows hosts allocate ephemeral ports in this range too.
_BROWSER_BLOCKED = frozenset({
    0, 1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37,
    42, 43, 53, 69, 77, 79, 87, 95, 101, 102, 103, 104, 109, 110, 111,
    113, 115, 117, 119, 123, 135, 137, 139, 143, 161, 179, 389, 427, 465, 512,
    513, 514, 515, 526, 530, 531, 532, 540, 548, 554, 556, 563, 587, 601, 636,
    989, 990, 993, 995, 1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566,
    6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080,
})


class Server(ThreadingHTTPServer):
    if os.name == "nt":
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    daemon_threads = True

    def __init__(self, address, workspaces, language="auto", *, process_controls=None, gpu_status_provider=None,
                 model_status_provider=None, project_creation=None, preview_binding=None, assistant=None, discovery_port=None,
                 chapter_binding=None, games=None, take_binding=None, model_setup=None):
        if address[0] != LOOPBACK:
            raise ValueError("The UI requires IPv4 loopback")
        if discovery_port is not None and (type(discovery_port) is not int or not 1 <= discovery_port <= 65535
                                           or discovery_port == address[1]):
            raise ValueError("Discovery requires a distinct local port from 1 through 65535")
        self.process_controls = dict(process_controls or {})
        for key, control in self.process_controls.items():
            workspace = workspaces[key]
            if workspace.kind != "project" or workspace.root != control.root:
                raise ValueError("Worker control requires its own registered project")
        from .dialogue_batch import DialogueBatch
        self.dialogue_batch = DialogueBatch()
        from .quick_audio import QuickBatch
        self.quick_batch = QuickBatch()
        self.disc = None
        self.sound_studio = None
        self.texture_preview = None
        self.project_creation = project_creation
        self.preview_binding = preview_binding
        self.games = games
        self.chapter_binding = chapter_binding
        if chapter_binding is not None:
            offer = _chapter_offer(chapter_binding, workspaces)
            if (offer is None or workspaces[offer["workspace"]].read_only
                    or not all(callable(getattr(chapter_binding, name, None)) for name in ("chapters", "launch"))):
                raise ValueError("Chapter controls require their own registered writable project")
        self.take_binding = take_binding
        if take_binding is not None:
            offer = _chapter_offer(take_binding, workspaces)
            if (offer is None or workspaces[offer["workspace"]].read_only
                    or not all(callable(getattr(take_binding, name, None)) for name in ("takes", "tools", "audio", "apply"))):
                raise ValueError("Take controls require their own registered writable project")
        if assistant is not None and workspaces.get(assistant.workspace) is not assistant.store.workspace:
            raise ValueError("Assistant requires its own registered project")
        from .diagnostic_log import IssueWindow
        self.issue_window = IssueWindow()
        self.assistant = assistant
        self.device = False
        self.retiring = Event()
        self._process_transition_lock = Lock()
        self._process_status_reads = Condition()
        self._active_process_status_reads = 0
        automatic = address[1] is None
        if automatic:
            # Browser preferences belong to an origin. Reuse the last automatic
            # port if possible, even after an application version switch.
            from .workspaces import data_dir, document
            try:
                record = document(data_dir(), SESSION)
            except (OSError, ValueError, RecursionError):
                record = None
            preferred = record.get("preferred_port") if isinstance(record, dict) else None
            if (type(preferred) is not int or not 1024 <= preferred <= 65535
                    or preferred in _BROWSER_BLOCKED or preferred == discovery_port):
                preferred = 8770 if discovery_port != 8770 else 0
            address = (address[0], preferred)
        if address[1] and address[1] in _BROWSER_BLOCKED:
            raise ValueError(f"Port {address[1]} is blocked by browsers. Use --port 0 for automatic selection.")
        for _ in range(16):
            super().__init__(address, Handler, bind_and_activate=False)
            try:
                try:
                    self.server_bind()
                except OSError as exc:
                    import errno
                    if not automatic or not address[1] or (
                            exc.errno not in (errno.EADDRINUSE, errno.EACCES)
                            and getattr(exc, "winerror", None) not in (10013, 10048)):
                        raise
                    super().server_close()
                    address = (address[0], 0)
                    continue
                if self.server_port not in _BROWSER_BLOCKED and self.server_port != discovery_port:
                    self.server_activate()
                    break
            except BaseException:
                super().server_close()
                raise
            # Never publish or listen on a rejected port. Closing a rejected
            # socket must not retire this workspace or its session.
            super().server_close()
        else:
            raise OSError("Could not allocate a browser-compatible loopback port")
        self.discovery_port = discovery_port
        self.workspaces = workspaces
        self.language = language
        self.model_status_provider = model_status_provider
        self.browser_projects = None
        self.model_setup = model_setup
        self.capabilities = None
        self.addon_manager = None
        self.draft_scope = secrets.token_hex(16)
        self.identity = secrets.token_hex(16)
        self.sid = secrets.token_hex(32)
        self.csrf = secrets.token_hex(32)
        self.boot = secrets.token_hex(32)
        self.events = Events(
            workspaces, gpu_status_provider=gpu_status_provider,
            model_status_provider=(lambda: _model_presets(model_status_provider)) if model_status_provider else None,
        )

    @property
    def host(self):
        return f"{LOOPBACK}:{self.server_port}"

    @property
    def url(self):
        return f"http://{self.host}"

    def preview_offer(self):
        if self.preview_binding is None:
            return None
        try:
            offer = self.preview_binding.describe()
        except (OSError, ValueError, RuntimeError):
            return None
        if (not isinstance(offer, dict) or offer.keys() != {"workspace", "revision"}
                or not isinstance(offer["workspace"], str) or not isinstance(offer["revision"], str)
                or not SHA256.fullmatch(offer["revision"])):
            return None
        workspace = self.workspaces.get(offer["workspace"])
        if workspace is not None and workspace.kind == "project" and not workspace.read_only:
            return offer
        return None

    def chapter_offer(self):
        return _chapter_offer(self.chapter_binding, self.workspaces) if self.chapter_binding is not None else None

    def take_offer(self):
        return _chapter_offer(self.take_binding, self.workspaces) if self.take_binding is not None else None

    def _retire(self):
        self.retiring.set()
        # Drain receipt users before another coordinator can take ownership.
        with self._process_transition_lock:
            pass
        with self._process_status_reads:
            self._process_status_reads.wait_for(lambda: self._active_process_status_reads == 0)
        if self.project_creation is not None:
            with self.project_creation.lock:
                pass

    def shutdown(self):
        self._retire()
        super().shutdown()

    def server_close(self):
        self._retire()
        self.quick_batch.close()
        if self.dialogue_batch.worker and self.dialogue_batch.worker.is_alive():
            self.dialogue_batch.worker.join()
        if self.capabilities:
            with self.capabilities.lock:
                for job in self.capabilities.jobs.values():
                    job.cancel()
        if hasattr(self, "events"):
            self.events.close()
        super().server_close()

    def process_status(self, control, **options):
        with self._process_status_reads:
            if self.retiring.is_set():
                return None
            self._active_process_status_reads += 1
        try:
            return control.status(**options)
        finally:
            with self._process_status_reads:
                self._active_process_status_reads -= 1
                if not self._active_process_status_reads:
                    self._process_status_reads.notify_all()

    def transition_process(self, control, action, revision):
        if not self._process_transition_lock.acquire(blocking=False):
            raise JobLockedError("Worker control transition in progress")
        try:
            if self.retiring.is_set():
                return None
            return control.transition(action, revision)
        finally:
            self._process_transition_lock.release()

    def handle_error(self, request, client_address):
        # Exception traces can include absolute paths or local dialogue.
        pass


def make_server(workspaces, port=8770, *, host=LOOPBACK, language="auto", process_controls=None,
                gpu_status_provider=None, model_status_provider=None, project_creation=None, preview_binding=None,
                assistant=None, discovery_port=None, chapter_binding=None, games=None, take_binding=None, model_setup=None):
    return Server((host, port), workspaces, language, process_controls=process_controls,
                  gpu_status_provider=gpu_status_provider, model_status_provider=model_status_provider,
                  project_creation=project_creation, preview_binding=preview_binding, assistant=assistant,
                  discovery_port=discovery_port, chapter_binding=chapter_binding, games=games, take_binding=take_binding,
                  model_setup=model_setup)


def _chapter_offer(binding, workspaces):
    try:
        offer = binding.describe()
    except (OSError, RuntimeError):
        return None
    if (not isinstance(offer, dict) or offer.keys() != {"workspace", "revision"}
            or not isinstance(offer["workspace"], str) or not isinstance(offer["revision"], str)
            or not SHA256.fullmatch(offer["revision"])):
        return None
    workspace = workspaces.get(offer["workspace"])
    return offer if workspace is not None and workspace.kind == "project" else None


def _model_presets(provider):
    """Project only availability for the two local presets into the session."""
    try:
        measured = provider() if provider else None
    except (OSError, ValueError, RuntimeError):
        measured = None
    values = measured if isinstance(measured, dict) else {}
    states = ("available", "unavailable")
    return {preset: values[preset] if values.get(preset) in states else "unmeasured"
            for preset in ("standard", "fast")}


def _uuid4(value):
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def matches(actual, secret):
    return isinstance(actual, str) and actual.isascii() and len(actual) == len(secret) and hmac.compare_digest(actual, secret)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_):
        pass

    def headers_for(self, status, kind, size=None, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if self.close_connection and "Connection" not in (headers or {}):
            self.send_header("Connection", "close")
        if getattr(self,"diagnostic_run",None):
            from .diagnostic_log import reply as log_reply
            diagnostic_id = log_reply(self.diagnostic_run,status)
            if diagnostic_id:
                self.send_header("X-SAID-Diagnostic-ID",diagnostic_id)
        if size is not None:
            self.send_header("Content-Length", str(size))
        for key, value in {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                           "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP,
                           "X-Frame-Options": "DENY", **(headers or {})}.items():
            self.send_header(key, value)
        self.end_headers()

    def reply(self, body, kind, status=200, headers=None):
        self.headers_for(status, kind, len(body), headers)
        if body:
            self.wfile.write(body)

    def json(self, data, status=200):
        if status >= 400:
            from ..core.diagnostics import public_error
            data = public_error(data)
        self.reply(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(),
                   "application/json; charset=utf-8", status)

    def one_header(self, name):
        values = self.headers.get_all(name, [])
        return values[0] if len(values) == 1 else None

    def has_session(self):
        if self.server.retiring.is_set():
            return False
        try:
            cookie = SimpleCookie(self.one_header("Cookie") or "")
            token = cookie[f"said_sid_{self.server.server_port}"].value
        except (CookieError, KeyError):
            return False
        return matches(token, self.server.sid)

    def session_cookie(self):
        return f"said_sid_{self.server.server_port}={self.server.sid}; HttpOnly; SameSite=Strict; Path=/" + ("; Secure" if self.server.device else "")

    def deny(self):
        self.close_connection = True
        if (self.command == "GET" and self.path.split("?", 1)[0] == "/" and self.host_valid()
                and self.one_header("Sec-Fetch-Mode") == "navigate"):
            de = self.server.language == "de"
            title = _said_display_copy['ui.server.message_1'] if de else "Reopen SAID"
            hint = (_said_display_copy['ui.server.message_2']
                    if de else "Open the WebUI from the local SAID launcher. The start link works once in the "
                    "browser that opens it. You can keep using an existing SAID window.")
            self.reply((f'<!doctype html><html lang="{"de" if de else "en"}"><meta charset="utf-8">'
                        '<meta name="viewport" content="width=device-width, initial-scale=1">'
                        '<meta name="color-scheme" content="dark light">'
                        f'<title>{title}</title><main><h1>{title}</h1><p>{hint}</p></main></html>').encode(),
                       "text/html; charset=utf-8", 403)
            return
        self.json({"error": "local_session_required"}, 403)

    def host_valid(self):
        return self.one_header("Host") == self.server.host and (self.server.device or self.client_address[0] == LOOPBACK)

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        if hasattr(self, "headers") and not self.host_valid():
            self.deny()
        else:
            self.json({"error": "invalid_request"}, code)

    def bootstrap(self, code):
        if self.server.retiring.is_set():
            self.deny()
            return
        if self.one_header("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            self.deny()
            return
        with self.server.events.condition:
            secret = self.server.boot
            if secret and matches(code, secret):
                self.server.boot = None
                if self.server.device:
                    self.server.paired()
                self.reply(b"", "text/plain", 303, {"Location": "/", "Set-Cookie":
                           self.session_cookie()})
                return
        self.deny()

    def do_GET(self):
        from .capability_api import ui_path, ui_spec
        self.path = ui_path(self.path)
        if not self.host_valid():
            self.deny()
            return
        try:
            url = urlsplit(self.path)
            query = parse_qs(url.query, max_num_fields=12,
                             keep_blank_values=url.path.endswith(("/production-jobs", "/takes")))
            if self.server.device and url.path == "/" and self.server.boot and not self.server.retiring.is_set():
                self.reply(b'<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">'
                           b'<h1>SAID</h1><form action="/pair" method="post"><label>Code '
                           b'<input name="code" type="password" maxlength="48" autocomplete="off"></label> '
                           b'<button>Verbinden / Connect</button></form>', "text/html; charset=utf-8",
                           headers={"Referrer-Policy":"same-origin", "Content-Security-Policy":
                                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
            elif url.path == "/" and "boot" in query:
                self.bootstrap(query["boot"][0])
            elif url.path == "/api/alive" and matches(query.get("instance", [None])[0], self.server.identity):
                record = {"instance": self.server.identity}
                if self.server.project_creation is not None:
                    record["workspaces"] = list(self.server.workspaces)
                self.json(record)
            elif not self.has_session():
                self.deny()
            elif url.path == "/api/openapi.json":
                self.json(ui_spec(self.server.server_port))
            elif url.path == "/api/mix-media":
                from .mix_store import media
                media(self, query)
            elif url.path == "/favicon.ico":
                self.reply(b"", "image/x-icon", 204)
            elif url.path in ASSETS:
                self.serve_asset(url.path)
            elif url.path.startswith("/api/v1/") and self.server.capabilities:
                from .capability_api import handle
                handle(self, self.path)
            elif url.path == "/api/session":
                self.get_session()
            elif url.path == "/api/works":
                projects = self.server.browser_projects
                if not projects or set(query) != {"q"} or len(query["q"]) != 1:
                    self.deny()
                    return
                try:
                    with projects.lock:
                        self.json(projects.works(query["q"][0]))
                except (RuntimeError, ValueError, OSError):
                    self.json({"error": "catalog_unavailable"}, 422)
            elif url.path == "/api/model-inventory":
                self.get_model_inventory()
            elif url.path == "/api/agent-launcher":
                from pathlib import Path
                import sys

                executable = Path(sys.executable)
                if executable.name.lower() == "pythonw.exe":
                    executable = executable.with_name("python.exe")
                base = Path(__file__).resolve().parents[2]
                if (not executable.is_absolute() or not executable.is_file() or getattr(sys, "frozen", False)
                        or not (base / "said" / "__main__.py").is_file()):
                    raise KeyError(url.path)
                self.json({"command": str(executable), "args": ["-B", "-P", "-m", "said"],
                           "env": {"PYTHONPATH": str(base)}})
            elif self.server.sound_studio and url.path == "/api/sound-studio":
                self.json(self.server.sound_studio.describe(query))
            elif self.server.sound_studio and re.fullmatch(r"/api/sound-studio/[a-f0-9]{32}/[0-4][.]wav", url.path):
                self.reply(self.server.sound_studio.audio(*url.path.split("/")[-2:]), "audio/wav")
            elif url.path == "/api/disc" and self.server.disc:
                self.json(self.server.disc.describe())
            elif url.path == "/api/texture" and self.server.texture_preview:
                self.json(self.server.texture_preview.describe())
            elif url.path.startswith("/api/texture/") and self.server.texture_preview:
                name = url.path.removeprefix("/api/texture/")
                body = self.server.texture_preview.asset(name)
                if name == "svg":
                    self.reply(body, "application/octet-stream", headers={
                        "Content-Disposition": 'attachment; filename="preview.svg"',
                        "Content-Security-Policy": "default-src 'none'; sandbox"})
                else:
                    self.reply(body, "image/png")
            elif url.path == "/api/agent-tools":
                from said.agent.mcp_server import build_tools
                from .commands import inbox_tool_list

                self.json({"game": list(build_tools()), "inbox": [tool["name"] for tool in inbox_tool_list()]})
            elif url.path == "/api/models/benchmark":
                setup = self.server.model_setup
                if setup is None:
                    raise KeyError(url.path)
                if set(query) - {"model"} or len(query.get("model", ["drama3"])) != 1:
                    self.json({"error": "invalid_model"}, 400)
                    return
                try:
                    self.json(setup.benchmarks.status(query.get("model", ["drama3"])[0]))
                except ValueError:
                    self.json({"error": "invalid_model"}, 400)
            elif url.path == "/api/model-setup":
                if self.server.model_setup is None:
                    raise KeyError(url.path)
                self.json(self.server.model_setup.describe())
            elif url.path == "/api/events":
                self.stream(query["project"][0])
            elif url.path == "/api/games":
                if self.server.games:
                    self.server.games.refresh_library()
                self.json(self.server.games.summary() if self.server.games else [])
            elif url.path == "/api/games-overview":
                if not self.server.games:
                    raise KeyError(url.path)
                self.server.games.refresh_library()
                self.json(self.server.games.overview_state())
            elif url.path.startswith("/api/games/"):
                self.get_game(url.path)
            else:
                self.get_workspace(url.path, query)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True
        except KeyError:
            self.json({"error": "not_found"}, 404)
        except (OSError, ValueError, TypeError, IndexError, AttributeError, RuntimeError):
            self.json({"error": "invalid_workspace_data"}, 422)

    def serve_asset(self, path, headers=None):
        resource, content_type = ASSETS[path]
        if path == "/scene-fetch.js":
            headers = {**(headers or {}), "Content-Security-Policy":
                       "default-src 'none'; connect-src https:; frame-ancestors 'none'"}
        body = files(__package__).joinpath(resource).read_bytes()
        if resource == "static/index.html":
            from html import escape
            labels = json.loads(files(__package__).joinpath("i18n/de/display.json").read_bytes())
            body = re.sub(rb"<!--startup:([a-z]+)-->", lambda match: escape(
                labels["startup." + match[1].decode("ascii")], quote=False
            ).encode("utf-8"), body)
        self.reply(body, content_type + "; charset=utf-8",
                   headers=headers)

    def get_model_inventory(self):
        """Only inspect sources registered with this UI. Never start ASR or synthesis."""
        from said.game.cast import scan_models
        from .workspaces import plain

        setup = self.server.model_setup
        result = {"setup": setup.inventory() if setup is not None else None, "voices": [],
                  "presets": _model_presets(self.server.model_status_provider)}
        if self.server.games is not None:
            for root in self.server.games.voice_models:
                try:
                    models = scan_models([plain(root)])
                    result["voices"].append({"root": str(root), "total": len(models),
                                             "names": [row["name"] for row in models if row["has_weights"]][:100]})
                except (OSError, ValueError):
                    result["voices"].append({"root": str(root), "error": True})
        self.json(result)

    def get_session(self):
        from .updates import can_rollback
        media = getattr(getattr(self.server, "lifecycle", None), "media", None)
        fonts = "paired" if self.server.device else "unsupported" if not media else "online" if media.online else "offline"
        result = {"font_setup": fonts, "rollback":can_rollback() and not self.server.device, "paired_device": self.server.device, "said_version": __version__, "token": self.server.csrf, "draft_scope": self.server.draft_scope, "lang": self.server.language, "locales": interface_locales(),
                  "model_presets": _model_presets(self.server.model_status_provider)}
        toolset = os.environ.get("SAID_TOOLSET")
        if toolset in ("text", "speech", "studio"):
            result["toolset"] = toolset
        if self.server.capabilities:
            result["capabilities"] = True
            if self.server.addon_manager:
                result["addon_manager"] = True
        if self.server.sound_studio:
            result["sound_studio"] = True
        if self.server.disc:
            result["disc"] = self.server.disc.current is not None
            result["disc_picker"] = self.server.disc.picker
        if self.server.texture_preview:
            result["texture"] = self.server.texture_preview.describe()
        if self.server.model_setup is not None:
            result["model_setup"] = {"needs_input": self.server.model_setup.needs_input,
                                     "read_only": self.server.model_setup.read_only}
        if self.server.discovery_port is not None:
            result["discovery_port"] = self.server.discovery_port
        creation = self.server.project_creation
        if creation is not None:
            with creation.lock:
                workspace = creation.recover()
                if workspace is not None:
                    self.server.workspaces.setdefault(workspace.id, workspace)
                result["project_create"] = creation.describe()
                workspaces = list(self.server.workspaces.values())
            if self.server.model_status_provider is not None:
                result["model_status_live"] = True
        else:
            workspaces = list(self.server.workspaces.values())
        result["workspaces"] = [ws.metadata() for ws in workspaces]
        if workspaces and all(hasattr(ws, "sandbox_names") for ws in workspaces):
            from ..core.model_readiness import asr_preset, drama_presets
            result["demo_models"] = {"drama_presets": drama_presets(), "asr_preset": asr_preset()}
        if models := chat_api.offered():
            result["chat_models"] = models
        if self.server.browser_projects and not self.server.browser_projects.read_only:
            result["browser_projects"] = True
            from importlib.util import find_spec
            from shutil import which
            result["studio_extensions"] = find_spec("game_dubbing_pipeline") is not None
            result["speech_missing"] = [name for name in ("ffmpeg","ffprobe") if not which(name)]
            if not find_spec("faster_whisper"):
                result["speech_missing"].append("faster-whisper")
            result["locations"] = self.server.browser_projects.locations.describe()
            from .mod_port import offer as port_offer
            result["mod_port"] = port_offer()
            from ..core import diagnostics
            result["diagnostics"] = {"enabled":diagnostics.enabled()}
            formats = getattr(self.server.browser_projects, "import_formats", {})
            for row in result["workspaces"]:
                if row["id"] in formats:
                    row["import_format"] = formats[row["id"]]
            if (self.server.chapter_binding is None and self.server.take_binding is None
                    and not self.server.process_controls):
                result["no_production_views"] = True
            if self.server.disc and self.server.disc.picker:
                result["media_picker"] = True
                result["external_import"] = True
            if self.server.browser_projects.media:
                result["media"] = self.server.browser_projects.media
        result["games"] = self.server.games.listing() if self.server.games else []
        result["library"] = bool(self.server.games and self.server.games.library)
        result["voice_models"] = len(self.server.games.voice_models) if self.server.games else 0
        result["work_dir"] = bool(self.server.games and self.server.games.work)
        if self.server.games is not None:
            result["games_read_only"] = self.server.games.read_only
        if self.server.assistant is not None:
            result["assistant"] = self.server.assistant.offer()
        if offer := self.server.preview_offer():
            result["preview"] = offer
            if callable(getattr(self.server.preview_binding, "status", None)):
                result["preview_status_available"] = True
                if callable(getattr(self.server.preview_binding, "rerender", None)):
                    result["preview_rerender_available"] = True
            if callable(getattr(self.server.preview_binding, "queue_page", None)):
                result["preview_queue_available"] = True
            if callable(getattr(self.server.preview_binding, "open_review", None)):
                result["preview_review_available"] = True
        self.json(result)

    def game_catalog(self, game_id):
        catalog = self.server.games
        if not catalog or game_id not in catalog.games:
            raise KeyError(game_id)
        return catalog

    def get_game(self, path):
        parts = path.split("/")
        if len(parts) == 6 and parts[4] == "audio" and SHA256.fullmatch(parts[5]):
            self.get_game_audio(parts[3], parts[5])
            return
        if len(parts) > 4 and parts[4] == "packages":
            self.get_game_package(parts)
            return
        if len(parts) not in (4, 5) or not parts[3]:
            raise KeyError(path)
        catalog = self.game_catalog(parts[3])
        route = parts[4] if len(parts) == 5 else None
        try:
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=12)
        except ValueError:
            query = None
        if route is None:
            catalog.autostart(parts[3])
            self.json(catalog.describe(parts[3]))
            return
        if route not in ("scenes", "lines", "profile-draft", "cast", "plan", "outline", "outline-input", "addon-source"):
            raise KeyError(path)
        options = {}
        if route == "addon-source":
            if query not in (None, {}) and (set(query) != {"offset"} or len(query["offset"]) != 1
                                           or not re.fullmatch(r"[0-9]{1,9}", query["offset"][0])):
                query = None
            if query is None:
                self.json({"error": "invalid_body"}, 400)
                return
            try:
                offset = int(query["offset"][0]) if query else None
                self.json(catalog.addon_source(parts[3], offset))
            except GameUnavailable as exc:
                self.json({"error": exc.code}, 409)
            except ValueError:
                self.json({"error": "invalid_body"}, 400)
            return
        if route == "lines":
            options = self.game_lines_query(query)
        elif route == "plan":
            options = self.game_plan_query(query)
        elif query is None or query:
            options = None
        if options is None:
            self.json({"error": "invalid_body"}, 400)
            return
        catalog.autostart(parts[3])
        try:
            if route == "profile-draft":
                self.json(catalog.draft(parts[3]))
                return
            if route == "cast":
                self.json(catalog.cast(parts[3]))
                return
            if route == "plan":
                self.json(catalog.plan(parts[3], **options))
                return
            if route == "outline-input":
                if catalog.read_only:
                    self.json({"error": "read_only"}, 403)
                else:
                    self.json(catalog.outline_input(parts[3]))
                return
            if route == "outline":
                self.json({"outline": catalog.outline_state(parts[3])})
                return
            document = catalog.lines_document(parts[3])
            if route == "scenes":
                self.json({"scenes": document["scenes"], "speakers": document["speakers"],
                           "languages": document["languages"]})
                return
            try:
                self.json(lines_page(document, **options))
            except ValueError:
                self.json({"error": "invalid_body"}, 400)
        except GameUnavailable as exc:
            self.json({"error": exc.code}, 409)

    def get_game_audio(self, game_id, asset_id):
        catalog = self.game_catalog(game_id)
        catalog.autostart(game_id)
        try:
            data, media = catalog.audio(game_id, asset_id)
        except GameUnavailable as exc:
            self.json({"error": exc.code}, 409)
            return
        self.reply(data, media)

    def get_game_package(self, parts):
        work = self.game_catalog(parts[3]).work
        try:
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=4)
        except ValueError:
            query = None
        audio = len(parts) == 9 and parts[6] == "takes" and parts[8] == "audio"
        allowed = {"target", "sha256"} if audio else {"target"}
        if not query or "target" not in query or query.keys() - allowed or any(len(values) != 1 for values in query.values()):
            self.json({"error": "invalid_body"}, 400)
            return
        target = query["target"][0]
        pin = query.get("sha256", [None])[0]
        if not game_plan.TARGET.fullmatch(target) or (pin is not None and not SHA256.fullmatch(pin)):
            self.json({"error": "invalid_body"}, 400)
            return
        if len(parts) == 5:
            self.json({"configured": work is not None, "packages": work.listing(parts[3], target, catalog=self.game_catalog(parts[3])) if work else []})
            return
        if len(parts) not in (7, 9) or parts[6] != "takes" or (len(parts) == 9 and parts[8] != "audio"):
            raise KeyError(self.path)
        try:
            if work is None:
                raise GameUnavailable("gameWorkDirMissing")
            if len(parts) == 7:
                self.json(work.take_listing(parts[3], target, parts[5]))
            else:
                self.reply(*work.take_audio(parts[3], target, parts[5], parts[7], expected_sha256=pin))
        except GameUnavailable as exc:
            self.json({"error": exc.code}, 409)

    def post_game_package(self, game_id, data, name=None):
        catalog = self.game_catalog(game_id)
        if catalog.read_only:
            self.json({"error": "read_only"}, 403)
            return
        keys = {"target", "mode", "chapter"} if name is None else {"target"}
        if name is not None:
            if data.get("adapt_wav") is True:
                keys.add("adapt_wav")
            if isinstance(data.get("unity_map"), str) and 0 < len(data["unity_map"]) <= 100 * 1024:
                keys.add("unity_map")
            if data.get("preview") is True:
                keys.add("preview")
            elif isinstance(data.get("revision"), str) and SHA256.fullmatch(data["revision"]):
                keys.add("revision")
        target, mode, chapter = data.get("target"), data.get("mode", "auto"), data.get("chapter", "x")
        if (data.keys() != keys or not isinstance(target, str) or not game_plan.TARGET.fullmatch(target)
                or mode not in game_plan.MODES or not isinstance(chapter, str) or not 0 < len(chapter) <= 200):
            self.json({"error": "invalid_body"}, 400)
            return
        try:
            if catalog.work is None:
                raise GameUnavailable("gameWorkDirMissing")
            if name is not None:
                preview = data.get("preview", False)
                result = catalog.work.archive(game_id, target, name, preview=preview, revision=data.get("revision"), catalog=catalog,
                                              unity_map=data.get("unity_map"), adapt_wav=data.get("adapt_wav", False))
                self.json({"preview" if preview else "archive": result})
                return
            catalog.autostart(game_id)
            self.json({"package": catalog.work.export(catalog, game_id, target, mode, chapter)})
        except GameUnavailable as exc:
            self.json({"error": exc.code}, 409)

    def game_lines_query(self, query):
        if query is None or query.keys() - GAME_QUERY or any(len(values) != 1 or not values[0] for values in query.values()):
            return None
        values = {name: query[name][0] for name in query}
        limit = values.get("limit", "50")
        if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 200 or values.get("voiced", "yes") not in ("yes", "no"):
            return None
        if values.get("category", "dialogue") not in ("dialogue", "interface", "direction"):
            return None
        return {"scene": values.get("scene"), "speaker": values.get("speaker"), "after": values.get("after"),
                "voiced": None if "voiced" not in values else values["voiced"] == "yes",
                "category": values.get("category"), "limit": int(limit)}

    def game_plan_query(self, query):
        if query is None or query.keys() - PLAN_QUERY or any(len(values) != 1 or not values[0] for values in query.values()):
            return None
        target, mode = query.get("target", [""])[0], query.get("mode", ["auto"])[0]
        if not game_plan.TARGET.fullmatch(target) or mode not in game_plan.MODES:
            return None
        return {"target": target, "mode": mode}

    def post_game_rescan(self, game_id, data):
        catalog = self.game_catalog(game_id)
        if data:
            self.json({"error": "invalid_body"}, 400)
        else:
            try:
                started = catalog.rescan(game_id)
            except GameUnavailable as exc:
                self.json({"error": exc.code}, 409)
                return
            self.json(catalog.describe(game_id) if started else {"error": "gameScanning"}, 200 if started else 409)

    def post_game_kind(self, game_id, data):
        catalog = self.game_catalog(game_id)
        if catalog.read_only:
            self.json({"error": "read_only"}, 403)
            return
        if data.keys() != {"kind"} or data["kind"] not in ("application", "game", None):
            self.json({"error": "invalid_body"}, 400)
            return
        self.json(catalog.set_kind(game_id, data["kind"]))

    def post_game_outline(self, game_id, data, *, clear):
        catalog = self.game_catalog(game_id)
        if catalog.read_only:
            self.json({"error": "read_only"}, 403)
            return
        try:
            if clear:
                if data:
                    self.json({"error": "invalid_body"}, 400)
                    return
                catalog.clear_outline(game_id)
                self.json({"outline": None})
                return
            catalog.autostart(game_id)
            try:
                summary = catalog.set_outline(game_id, data)
            except ValueError as exc:
                self.json({"error": "invalid_outline", "message": OUTLINE_PATH.sub("?", str(exc))[:300]}, 400)
                return
            self.json({"outline": summary})
        except GameUnavailable as exc:
            self.json({"error": exc.code}, 409)

    def post_games_overview(self, data, *, stop):
        catalog = self.server.games
        if not catalog:
            raise KeyError("games-overview")
        if data:
            self.json({"error": "invalid_body"}, 400)
        elif stop:
            catalog.overview_stop()
            self.json(catalog.overview_state())
        elif not catalog.overview_start():
            self.json({"error": "overviewRunning"}, 409)
        else:
            self.json(catalog.overview_state())

    def stream_preview(self, stream, size, mime="video/mp4"):
        """Serve the browser's single byte range without buffering the full export."""
        import re
        headers = {"Accept-Ranges": "bytes", "Cross-Origin-Resource-Policy": "same-origin"}
        start, end, status = 0, size - 1, 200
        if "Range" in self.headers:
            match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", self.one_header("Range") or "")
            if match:
                left, right = match.groups()
                start = int(left) if left else max(0, size - int(right or 0))
                if left and right:
                    end = min(end, int(right))
            if not match or start > end:
                self.reply(b"", mime, 416, {**headers, "Content-Range": f"bytes */{size}"})
                return
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            status = 206
        remaining = end - start + 1
        stream.seek(start)
        self.headers_for(status, mime, remaining, headers)
        try:
            while remaining:
                chunk = stream.read(min(remaining, 128 * 1024))
                if not chunk:
                    self.close_connection = True
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)
        except OSError:
            self.close_connection = True

    def get_workspace(self, path, query):
        parts = path.split("/")
        if parts[:3] != ["", "api", "workspaces"] or len(parts) < 5:
            raise KeyError(path)
        key = parts[3]
        ws = self.server.workspaces[key]
        route = parts[4:]
        if (len(route) == 3 and route[0] == "sandbox-pcm" and ws.read_only
                and getattr(ws, "video_previews", None) and re.fullmatch("[0-9]{1,2}", route[2])):
            stream, size = ws.video_previews.open_audio(route[1], int(route[2]))
            with stream:
                self.stream_preview(stream, size, "audio/wav")
            return
        if (len(route) == 2 and route[0] == "sandbox-thumb" and ws.read_only
                and getattr(ws, "video_previews", None)):
            self.reply(ws.video_previews.thumbnail(route[1]), "image/jpeg")
            return
        if (len(route) == 2 and route[0] == "sandbox-live" and ws.read_only
                and getattr(ws, "video_previews", None)):
            if (self.one_header("Sec-Fetch-Dest") != "video" or self.one_header("Sec-Fetch-Site") != "same-origin"
                    or query
                    or self.one_header("Range") not in (None, "bytes=0-")):
                self.deny()
                return
            try:
                with ws.video_previews.live(route[1]) as stream:
                    first = stream.read(8)
                    if first[4:] != b"ftyp":
                        raise ValueError("No decodable stream")
                    self.close_connection = True
                    self.headers_for(200, "video/mp4", headers={"Connection": "close", "Accept-Ranges": "none",
                                                              "Cross-Origin-Resource-Policy": "same-origin"})
                    self.wfile.write(first)
                    while chunk := stream.read1(65536):
                        self.wfile.write(chunk)
            except BlockingIOError:
                self.json({"error": "decoder_busy"}, 409)
            return
        if (len(route) == 2 and route[0] == "sandbox-video" and ws.read_only
                and getattr(ws, "video_previews", None)):
            stream, size = ws.video_previews.open(route[1])
            with stream:
                self.stream_preview(stream, size)
            return
        if route == ["sandbox-cues"] and ws.read_only and hasattr(ws, "sandbox_cues"):
            self.json(ws.sandbox_cues(query))
            return
        if len(route) == 2 and route[0] == "sandbox-names" and hasattr(ws, "sandbox_names"):
            self.json(ws.sandbox_names(route[1]))
            return
        if len(route) == 2 and route[0] == "sandbox-clip" and hasattr(ws, "sandbox_clip"):
            kind = {"original.wav": "audio/wav", "dub.wav": "audio/wav",
                    "alternate.wav": "audio/wav", "preview.mp4": "video/mp4"}.get(route[1])
            if not kind:
                raise KeyError("clip")
            self.reply(ws.sandbox_clip(route[1]), kind)
            return
        if route == ["web-chat"] and ws.kind == "project" and not hasattr(ws, "sandbox_names"):
            self.json(AssistantStore(ws).chat_history(key))
            return
        if route == ["scene-register"]:
            try:
                register = ws.scene_inventory()
            except FileNotFoundError:
                raise KeyError("scene-register") from None
            except (OSError, ValueError):
                self.json({"error": "sceneRegisterUnavailable"}, 409)
                return
            pilot = register["pilot"]
            target = self.server.workspaces.get(ws.scene_register.get("pilot_workspace"))
            manifest = pilot.pop("manifest_sha256")
            if target is not None and target.has_pilot_manifest(manifest, pilot["cases"]):
                pilot["workspace"] = target.id
            self.json(register)
            return
        if route == ["bible"]:
            try:
                self.json(bible_workspace.describe(ws))
            except bible_workspace.StaleBibleVersion:
                self.json({"error": "bibleConflict"}, 409)
            except (OSError, TextJobError, ValueError):
                self.json({"error": "bibleUnavailable"}, 422)
            return
        if route == ["production-jobs"]:
            self.get_production_jobs(key, query)
            return
        if route == ["chapters"]:
            self.get_chapters(key)
            return
        if route == ["takes"]:
            self.get_takes(key, query)
            return
        if route == ["takes", "tools"]:
            self.get_take_tools(key)
            return
        if len(route) == 3 and route[0] == "takes" and route[2] == "audio":
            self.get_take_audio(key, route[1])
            return
        if route == ["preview", "queue"]:
            self.get_preview_queue(key, query)
            return
        if route == ["preview"]:
            offer = self.server.preview_offer()
            status = getattr(self.server.preview_binding, "status", None)
            if not offer or offer["workspace"] != key or not callable(status):
                raise KeyError("preview")
            if query.get("revision") != [offer["revision"]]:
                self.json({"error": "alphaUnavailable"}, 409)
                return
            row = status(key, offer["revision"])
            if (not isinstance(row, dict) or row.keys() != {"job", "state"}
                    or row["state"] not in ("idle", "queued", "running", "expired", "failed", "qc", "ready")
                    or (row["state"] == "idle") != (row["job"] is None)
                    or (row["job"] is not None and
                        (not isinstance(row["job"], str) or not SHA256.fullmatch(row["job"])))):
                raise ValueError("Invalid preview status")
            self.json(row)
            return
        if route == ["assistant"]:
            self.json(self.project_assistant(key).history(key))
            return
        if route in (["cover"], ["title-icon"], ["hero"], ["logo"]):
            try:
                cover, mime = (ws.title_icon() if route == ["title-icon"] else
                               ws.cover_image() if route == ["cover"] else ws.title_art(route[0]))
            except (OSError, ValueError):
                self.json({"error": "not_found"}, 404)
                return
            self.reply(cover, mime)
            return
        if route == ["text-export"] and "subtitles" in query:
            try:
                formats = query["subtitles"]
                versions = query.get("version", [])
                if (len(formats)!=1 or set(query)-{"subtitles","version","original"}
                        or not (query.get("original")==["1"] and "version" not in query
                                or "original" not in query and len(versions)==1 and SHA256.fullmatch(versions[0]))):
                    raise ValueError("Invalid subtitle request")
                fmt = formats[0]
                payload, notes = progress.media_subtitles(ws, fmt, versions[0] if versions else None)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                self.json({"error":"exportUnavailable"}, 409)
                return
            name = "translation" if versions else "transcript"
            self.reply(payload, "application/octet-stream", headers={
                "Content-Disposition": f'attachment; filename="{name}.{fmt}"',
                "X-SAID-Subtitle-Checks": json.dumps(notes)})
            return
        if route == ["text-export"]:
            versions = query.get("version", [])
            if len(versions) != 1 or not SHA256.fullmatch(versions[0]):
                self.json({"error": "exportUnavailable"}, 409)
                return
            state, payload, extension = progress.read_text_export(ws, versions[0])
            if state != "fresh":
                self.json({"error": "exportUnavailable"}, 409)
            else:
                self.reply(payload, "application/octet-stream", headers={
                    "Content-Disposition": f'attachment; filename="translation.{extension}"'})
            return
        if route == ["process-control"]:
            control = self.server.process_controls.get(key)
            if control is None:
                self.json({"state": "unavailable"})
            else:
                try:
                    if self.one_header("X-SAID-Queue-Status") == "1":
                        result = self.server.process_status(control, include_queue=True)
                    else:
                        result = self.server.process_status(control)
                except JobLockedError:
                    self.json({"error": "process_busy"}, 409)
                else:
                    if result is None:
                        self.deny()
                    else:
                        self.json({**result, "action": None} if ws.read_only else result)
            return
        inbox = Inbox(ws, self.server.browser_projects)
        if route == ["inbox"]:
            self.json(inbox.items(kind=query.get("kind", [None])[0], offset=int(query.get("cursor", ["0"])[0]),
                                  limit=int(query.get("limit", ["50"])[0]),
                                  pending=query.get("pending", ["0"])[0] == "1", anchor=query.get("anchor", [None])[0],
                                  review_page=query.get("review_page", ["0"])[0] == "1"))
        elif route == ["progress"]:
            from contextlib import nullcontext
            from said.core.jobs import project_snapshot

            local_job = not ws.read_only and ws.kind == "project" and ws.start
            try:
                # A progress poll reads answers and translations together during fast saves.
                with project_snapshot(ws.root, thread_wait=2.0) if local_job else nullcontext():
                    status = {**progress.snapshot(ws, self.server.events.gpu), "blockers": inbox.blockers()}
            except JobLockedError:
                self.json({"error": "project_locked"}, 409)
                return
            status["activity"] = self.server.events.activity(key)
            self.json(status)
        elif len(route) == 2 and route[0] == "inbox":
            self.json(inbox.card(route[1]))
        elif len(route) == 3 and route[0] == "media":
            suffix, body = inbox.media(*route[1:])
            self.reply(body, MEDIA[suffix])
        elif len(route) == 3 and route[0] == "audio" and ws.review:
            target = inbox.listening_target(route[1])
            self.reply(ws.review.audio(target, route[2], query["version"][0]), "audio/wav")
        else:
            raise KeyError(path)

    def stream(self, key, *, capabilities=False):
        if not capabilities and key not in self.server.workspaces:
            raise KeyError(key)
        events = self.server.events
        last = self.one_header("Last-Event-ID")
        cursor = events.subscribe(key, int(last) if last and last.isdigit() else None)
        if cursor is None:
            self.json({"error": "stream_limit"}, 503)
            return
        self.close_connection = True
        try:
            self.headers_for(200, "text/event-stream; charset=utf-8", headers={"Connection": "close"})
            self.wfile.write(b"retry: 1000\n\n")
            while not events.stopped.is_set():
                cursor, changed = events.following(key, cursor)
                for seq, kind in changed:
                    self.wfile.write(f"id: {seq}\nevent: {kind}\ndata: {{}}\n\n".encode())
                if not changed:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        finally:
            events.unsubscribe(key)

    def discard_rejected_body(self, size, maximum=MAX_BODY):
        from ..core.http_body import discard_rejected_body
        discard_rejected_body(self, size, maximum)

    def do_POST(self):
        from contextlib import ExitStack
        self.diagnostic_run = None
        with ExitStack() as self.log_stack:
            owner = getattr(self.server, "lifecycle", None)
            if owner:
                if not owner.enter():
                    self.close_connection = True
                    return self.json({"error":"closing"}, 503)
                self.log_stack.callback(owner.leave)
            self._dispatch_post()

    def _dispatch_post(self):
        from .capability_api import ui_path
        self.path = ui_path(self.path)
        self.close_connection = True
        length = self.one_header("Content-Length")
        framed = length is not None and length.isascii() and length.isdigit() and not self.headers.get("Transfer-Encoding")
        size = int(length) if framed and len(length) <= (19 if self.path == "/api/mix-store" else 10 if self.path == "/api/share-clip" else 8 if self.path in ("/api/print","/api/mod-port") else 7) else None
        sites = self.headers.get_all("Sec-Fetch-Site", [])
        if (self.server.device and self.path == "/pair" and self.host_valid() and size and size <= 100
                and self.one_header("Origin") == self.server.url and sites == ["same-origin"]):
            return self.bootstrap(parse_qs(self.rfile.read(size).decode("ascii","ignore")).get("code", [""])[0])
        if (not self.host_valid() or not self.has_session()
                or not matches(self.one_header("X-SAID-Token"), self.server.csrf)
                or self.one_header("Origin") != self.server.url
                or (sites and sites != ["same-origin"])):
            try:
                self.deny()
                self.discard_rejected_body(size)
            except OSError:
                pass
            return
        if not framed:
            self.json({"error": "invalid_body"}, 400)
            return
        if self.path == "/api/mix-store" and self.headers.get_content_type() == "application/octet-stream":
            from .mix_store import handle as mix_store
            return mix_store(self, size)
        if self.path == "/api/share-clip" and self.headers.get_content_type() == "application/octet-stream":
            from .share_clip import handle as export_clip
            return export_clip(self, size)
        if self.path == "/api/mod-port":
            from .mod_port import handle
            handle(self,size)
            return
        if self.path == "/api/print" and self.headers.get_content_type() == "application/octet-stream":
            from .print_workspace import import_file
            import_file(self,size)
            return
        if self.path == "/api/project-portable" and self.headers.get_content_type() == "application/octet-stream":
            from .project_portable_web import read_binary
            from .diagnostic_log import begin as log_begin
            log_begin(self,{"action":"upload"})
            read_binary(self, size)
            return
        limit = 22 * 1024**2 if self.path == "/api/print" else MAX_BODY
        if self.path == "/api/quick-audio" and not self.server.device:
            limit = 8 * 1024**2
        if self.path == "/api/drama-preview" and not self.server.device:
            limit = 672 * 1024
        if self.path == "/api/sound-studio" and self.server.sound_studio:
            limit = 64 * 1024**2
        if size is None or size > limit:
            self.json({"error": "body_too_large"}, 413)
            self.discard_rejected_body(size, maximum=2 * MAX_BODY)
            return
        if self.headers.get_content_type() != "application/json":
            self.json({"error": "invalid_content_type"}, 415)
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Missing request bytes")
            data = objects(json.loads(body), "Request")
            from .diagnostic_log import begin as log_begin
            log_begin(self,data)
            if self.path == "/api/lifecycle" and getattr(self.server, "lifecycle", None):
                return self.server.lifecycle.handle(self, data)
            if self.path == "/api/diagnostics":
                from .diagnostic_log import handle as diagnose
                diagnose(self, data)
                return
            if self.path == "/api/print":
                from .print_workspace import handle as print_request
                print_request(self, data)
                return
            if self.path.startswith("/api/v1/") and self.server.capabilities:
                from .capability_api import handle
                handle(self, self.path, data)
                return
            if self.path == "/api/sound-studio":
                if not self.server.sound_studio or self.server.retiring.is_set():
                    self.deny()
                    return
                try:
                    if size > MAX_BODY and data.get("action") not in ("voice_finish","voice_take","voice_origin","voice_scene"):
                        self.json({"error":"body_too_large"}, 413)
                        return
                    response = self.server.sound_studio.action(data)
                    if isinstance(response, tuple):
                        kind, payload = response
                        self.reply(payload, kind)
                    else:
                        self.json(response)
                except (ValueError, TypeError, OSError, RuntimeError, KeyError):
                    self.json({"error": "sound_request_failed"}, 409)
                return
            if self.path == "/api/project-recording":
                from .dubforge_import import handle as recording
                recording(self, data)
                return
            if self.path == "/api/project-portable":
                from .project_portable_web import handle as portable_request
                portable_request(self, data)
                return
            if self.path == "/api/device-link":
                from .device_link import handle as pair_device
                return pair_device(self, data)
            if self.path in ("/api/scene-rights", "/api/scene-provider"):
                import hashlib as scene_hash
                from said.core.jobs import write_receipt as save_permission
                from . import workspaces as scene_store
                projects = self.server.browser_projects
                key = data.get("workspace")
                ws = self.server.workspaces.get(key) if isinstance(key, str) else None
                if not projects or projects.read_only or not ws or self.server.retiring.is_set():
                    return self.deny()
                try:
                    identity = scene_hash.sha256((key + "\0" + str(ws.root.resolve())).encode()).hexdigest()
                    name = "scene-rights-" + identity + ".json"
                    base = projects.root.parent
                    record = {"schema": "said.scene-rights.v1", "project": identity}
                    if self.path == "/api/scene-provider" and data.get("action") not in ("search", "download"):
                        return self.deny()
                    if data.get("action") == "set" and type(data.get("enabled")) is bool:
                        save_permission(scene_store.local_path(base, name), {**record, "enabled": data["enabled"]})
                    elif self.path == "/api/scene-rights" and data.get("action") != "status":
                        return self.deny()
                    saved = scene_store.document(base, name)
                    allowed = (isinstance(saved, dict) and saved.get("enabled") is True
                               and all(saved.get(k) == v for k, v in record.items()))
                    if self.path == "/api/scene-provider":
                        from .scene_provider import handle as provider
                        return provider(self, data, base, allowed)
                    self.json({"enabled": allowed})
                except (ValueError, OSError, RuntimeError):
                    self.json({"error": "scene_rights_unavailable"}, 409)
                return
            if self.path == "/api/profile-sync":
                from .profile_sync import handle as profile_request
                profile_request(self,data)
                return
            if self.path == "/api/project-locations":
                from .project_locations import handle as location_request
                location_request(self, data)
                return
            if self.path == "/api/project-storage":
                from .project_storage import handle as storage_request
                storage_request(self, data)
                return
            if self.path == "/api/disc/dash2":
                from .dash2 import action
                key = data.get("workspace")
                ws = self.server.workspaces.get(key) if isinstance(key, str) else None
                if not ws or ws.read_only or not self.server.disc or self.server.retiring.is_set():
                    self.deny()
                    return
                try:
                    self.json(action(self.server.disc, ws, data))
                except (ValueError, OSError, RuntimeError, TypeError, KeyError) as error:
                    code = str(error)
                    known = {"disc_changed", "disc_busy", "play_runtime", "play_running", "play_failed", "play_patch", "xa_wav", "xa_selection", "xa_stale", "xa_destination",
                             "xa_format", "xa_peak", "xa_duration", "xa_silent", "xa_converter",
                             "Master hash changed", "Overlapping XA edits", "Unrecognized DASH2-Studio codec",
                             "Edit changes decoded audio outside its allocation"}
                    self.json({"error": code if code in known else "xa_invalid"}, 409)
                return
            if self.path == "/api/quick-audio":
                if (self.server.device or self.server.retiring.is_set() or not self.server.disc
                        or not self.server.model_setup or self.server.model_setup.read_only):
                    return self.deny()
                from .quick_audio import handle
                return handle(self, data)
            if self.path == "/api/disc":
                if not self.server.disc or self.server.retiring.is_set():
                    self.deny()
                    return
                try:
                    if isinstance(data,dict) and ("voice" in data or "voices" in data or "line" in data or "edition" in data) and (
                            self.server.device or ("line" in data and (not self.server.model_setup or self.server.model_setup.read_only)) or
                            ("edition" in data and self.server.model_setup and self.server.model_setup.read_only)):
                        self.deny()
                        return
                    if isinstance(data,dict) and "dialogue_batch" in data:
                        if self.server.device or not self.server.model_setup or self.server.model_setup.read_only:
                            return self.deny()
                        return self.json(self.server.dialogue_batch.action(self.server,data))
                    self.json(self.server.disc.action(data))
                except (OSError, ValueError, RuntimeError) as error:
                    code = str(error)
                    known = {"edition_unavailable", "edition_changed", "edition_mapping", "voice_language", "line_conflict", "storage_error", "voice_length", "voice_review", "speech_setup", "no_speech", "steam_manifest", "steam_library", "disc_changed", "disc_busy", "insufficient_space", "invalid_disc_groups",
                             "disc_already_imported"}
                    self.json({"error": code if code in known else "disc_import_failed"}, 409)
                return
            if self.path == "/api/texture":
                if not self.server.texture_preview or data != {"action": "preview"} or self.server.retiring.is_set():
                    self.deny()
                    return
                self.json(self.server.texture_preview.render())
                return
            if self.path == "/api/web-chat":
                key = data.pop("workspace", None)
                ws = self.server.workspaces.get(key) if isinstance(key, str) else None
                if (not ws or ws.read_only or ws.kind != "project" or hasattr(ws, "sandbox_names")
                        or self.server.retiring.is_set()):
                    self.deny()
                    return
                try:
                    self.json(AssistantStore(ws).chat_turn(key, data))
                except (ValueError, RuntimeError, OSError):
                    self.json({"error": "chat_storage"}, 409)
                return
            if self.path == "/api/chat":
                if self.server.retiring.is_set():
                    self.deny()
                    return
                try:
                    self.json(chat_api.send(data))
                except ValueError:
                    self.json({"error": "invalid_chat"}, 422)
                except RuntimeError:
                    self.json({"error": "chat_unavailable"}, 502)
                return
            if self.path == "/api/project-plan":
                from .project_plan import save
                key = data.get("workspace")
                ws = self.server.workspaces.get(key) if isinstance(key, str) else None
                if (not ws or ws.read_only or ws.kind != "project" or hasattr(ws, "sandbox_names")
                        or self.server.retiring.is_set() or ws.metadata().get("sandbox")):
                    self.deny()
                    return
                try:
                    self.json(save(ws.root, data.get("plan"), data.get("version"),
                                   medium=(ws.start or {}).get("medium")))
                except (RuntimeError, FileExistsError):
                    self.json({"error": "plan_changed"}, 409)
                except (OSError, ValueError, RecursionError):
                    self.json({"error": "invalid_plan"}, 422)
                return
            if self.path == "/api/models/benchmark":
                setup = self.server.model_setup
                if setup is None:
                    raise KeyError(self.path)
                if setup.read_only:
                    self.json({"error": "read_only"}, 403)
                    return
                if (not isinstance(data, dict) or set(data) != {"action", "model"}
                        or data["action"] not in ("start", "balance", "disable", "enable")):
                    self.json({"error": "invalid_benchmark"}, 400)
                    return
                try:
                    self.json(setup.benchmarks.status(data["model"], data["action"]))
                except (ValueError, RuntimeError, OSError):
                    self.json({"error": "benchmark_unavailable"}, 409)
                return
            if self.path == "/api/drama-preview":
                setup = self.server.model_setup
                if not setup or setup.read_only or self.server.device:
                    return self.json({"error": "read_only"}, 403)
                backend = data.get("backend","cpu")
                batch = data.get("batch")
                if batch is not None and (not self.server.disc or not isinstance(batch,str)
                        or not batch.isascii() or not batch.isdigit() or len(batch)>9 or not data.get("reference")):
                    return self.json({"error":"invalid_preview"},400)
                if set(data) - {"text","backend","reference","batch"} or "text" not in data or backend not in ("cpu","vulkan","auto"):
                    return self.json({"error": "invalid_preview"}, 400)
                from .text_editor import speech_preview
                return speech_preview(self, setup, data["text"], backend, reference=data.get("reference"), batch=batch)
            if self.path == "/api/model-setup":
                if self.server.model_setup is None:
                    raise KeyError(self.path)
                if self.server.model_setup.read_only:
                    self.json({"error": "read_only"}, 403)
                    return
                try:
                    self.json(self.server.model_setup.update(data))
                except (OSError, ValueError, RuntimeError) as exc:
                    code = str(exc)
                    if code in {"model_setup_changed", "model_install_running", "model_install_occupied"}:
                        self.json({"error": code}, 409)
                    elif code == "model_install_location_required":
                        self.json({"error": code}, 400)
                    else:
                        self.json({"error": "invalid_model_location"}, 400)
                return
            if self.path == "/api/project-external":
                from .project_external import ModelMissing, ImportIssue
                projects = self.server.browser_projects
                if (not projects or projects.read_only or self.server.retiring.is_set()
                        or not self.server.disc or not self.server.disc.picker):
                    self.deny()
                    return
                try:
                    self.json(projects.external.action(data, disc_session=self.server.disc))
                except ImportIssue as exc:
                    self.json({"error": exc.code, **exc.details}, 422)
                except ModelMissing:
                    self.json({"error": "externalModel"}, 422)
                except (OSError, ValueError, RuntimeError, TypeError, KeyError, RecursionError, ImportError):
                    self.json({"error": "externalInvalid"}, 422)
                return
            if self.path == "/api/project-media":
                projects = self.server.browser_projects
                if (not projects or projects.read_only or self.server.retiring.is_set()
                        or not self.server.disc or not self.server.disc.picker):
                    self.deny()
                    return
                try:
                    self.json(projects.choose_media(data))
                except ProjectInputError as exc:
                    self.json({"error":str(exc)},409)
                except (OSError,ValueError,TypeError):
                    self.json({"error":"mediaInvalid"},422)
                return
            if self.path in ("/api/project-options", "/api/project-import"):
                projects = self.server.browser_projects
                if projects is None or projects.read_only or self.server.retiring.is_set():
                    self.deny()
                    return
                try:
                    with projects.lock:
                        if self.path == "/api/project-options":
                            result = projects.options(data["medium"], data["game"])
                        else:
                            result = projects.create(data)
                except ProjectInputError as exc:
                    self.json({"error": str(exc)}, 422)
                except (GameUnavailable, OSError, ValueError, TypeError, KeyError, AttributeError,
                        TextJobError, RecursionError):
                    self.json({"error": "mediaInvalid" if "track" in data else "startInvalid"}, 422)
                else:
                    self.json(result)
                return
            if self.path == "/api/project-create":
                self.post_project_create(data)
                return
            if self.path in ("/api/games-overview", "/api/games-overview/stop"):
                self.post_games_overview(data, stop=self.path.endswith("/stop"))
                return
            parts = self.path.split("/")
            if len(parts) == 5 and parts[:3] == ["", "api", "games"] and parts[4] in ("iostore", "wwise"):
                if parts[4] == "wwise":
                    from .wwise import action
                else:
                    from .iostore import action
                catalog = self.game_catalog(parts[3])
                if catalog.read_only:
                    self.json({"error": "read_only"}, 403)
                    return
                try:
                    self.json(action(catalog, parts[3], data))
                except (ValueError, KeyError, GameUnavailable, OSError, ImportError, OverflowError):
                    self.json({"error": parts[4] + "_unavailable"}, 409)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "games"] and parts[4] == "rescan":
                self.post_game_rescan(parts[3], data)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "games"] and parts[4] == "kind":
                self.post_game_kind(parts[3], data)
                return
            if parts[:3] == ["", "api", "games"] and (parts[4:] == ["outline"] or parts[4:] == ["outline", "clear"]):
                self.post_game_outline(parts[3], data, clear=len(parts) == 6)
                return
            if len(parts) in (5, 7) and parts[:3] == ["", "api", "games"] and parts[4] == "packages" and (
                    len(parts) == 5 or parts[6] == "archive"):
                self.post_game_package(parts[3], data, parts[5] if len(parts) == 7 else None)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "bible":
                self.post_bible(self.server.workspaces[parts[3]], data)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "assistant":
                self.post_assistant(parts[3], data)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "text-editor":
                from . import text_editor
                text_editor.handle(self, self.server.workspaces[parts[3]], data)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "format-export":
                from .project_format_export import handle
                handle(self, self.server.workspaces[parts[3]], data)
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "text-export":
                ws = self.server.workspaces[parts[3]]
                if ws.read_only:
                    self.json({"error": "read_only"}, 403)
                elif (data.keys() != {"version"} or not isinstance(data["version"], str)
                      or not SHA256.fullmatch(data["version"])):
                    self.json({"error": "invalid_body"}, 400)
                else:
                    if progress.write_text_export(ws, data["version"]):
                        self.server.events.publish(ws.id, "receipt.changed", "webui")
                    self.json({"status": "saved"})
                return
            if len(parts) == 5 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "process-control":
                self.post_process_control(parts[3], data)
                return
            if len(parts) == 6 and parts[:3] == ["", "api", "workspaces"] and parts[4:] == ["chapters", "launch"]:
                self.post_chapter_launch(parts[3], data)
                return
            if len(parts) == 7 and parts[:3] == ["", "api", "workspaces"] and parts[4] == "takes" and parts[6] == "apply":
                self.post_take_apply(parts[3], parts[5], data)
                return
            if parts[:3] == ["", "api", "workspaces"] and parts[4:] in (
                    ["preview"], ["preview", "review"], ["preview", "rerender"]):
                self.post_preview(parts[3], data, action=parts[5] if len(parts) == 6 else "submit")
                return
            if len(parts) != 7 or parts[:3] != ["", "api", "workspaces"] or parts[4] != "inbox":
                raise KeyError(self.path)
            key, ident, action = parts[3], parts[5], parts[6]
            ws = self.server.workspaces[key]
            inbox = Inbox(ws, self.server.browser_projects)
            if action == "decision":
                if ws.read_only:
                    self.json({"error": "read_only"}, 403)
                    return
                match = self.one_header("If-Match")
                if match is not None and match != '"' + data.get("expected_version", "") + '"':
                    self.json({"error": "invalid_precondition"}, 400)
                    return
                result = inbox.decide(ident, data, channel="webui")
                if result["status"] == "saved":
                    self.server.events.publish(key, "inbox.updated", "webui")
            elif action == "dry-run":
                result = inbox.dry_run(ident, data)
            elif action == "play":
                result = inbox.play(ident, data)
            else:
                raise KeyError(action)
            self.json(result)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Conflict as exc:
            self.json({"error": "conflict", **exc.card}, 409)
        except JobLockedError:
            self.json({"error": "project_locked"}, 409)
        except TextJobError as exc:
            from said.core.bible import ContextReviewRequired
            if isinstance(exc.__cause__, ContextReviewRequired):
                self.json({"error": "context_review", "id": exc.__cause__.units[0]}, 409)
            else:
                self.json({"error": "exportUnavailable"}, 409)
        except KeyError:
            self.json({"error": "not_found"}, 404)
        except (OSError, ValueError, TypeError, IndexError, AttributeError, RuntimeError):
            self.json({"error": "invalid_decision"}, 422)

    def post_bible(self, workspace, data):
        if workspace.read_only:
            self.json({"error": "read_only"}, 403)
            return
        try:
            editor = None
            if data.get("operation") == "decision":
                editor = "human:" + short(data.pop("by", None), 100, required=True).strip()
                if editor == "human:":
                    raise ValueError("An editor is required")
            result = bible_workspace.save(workspace, data, editor=editor)
        except bible_workspace.StaleBibleVersion:
            self.json({"error": "bibleConflict"}, 409)
            return
        except PermissionError:
            self.json({"error": "read_only"}, 403)
            return
        except (OSError, TextJobError, ValueError):
            self.json({"error": "bibleSaveFailed"}, 422)
            return
        if result["status"] == "saved":
            self.server.events.publish(workspace.id, "receipt.changed", "webui")
        self.json(result)

    def project_assistant(self, workspace):
        assistant = self.server.assistant
        if assistant is None or assistant.workspace != workspace:
            raise KeyError("assistant")
        return assistant

    def post_assistant(self, workspace, data):
        assistant = self.project_assistant(workspace)

        def changed():
            self.server.events.publish(workspace, "assistant.changed", "webui")

        try:
            with assistant.turn(workspace, data, changed=changed) as stream:
                self.headers_for(200, "application/x-ndjson; charset=utf-8", headers={"Connection": "close"})
                try:
                    for delta in stream:
                        self.assistant_event({"delta": delta})
                    self.assistant_event({"done": True})
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    return
                except (OSError, ValueError, RuntimeError):
                    self.assistant_event({"error": "assistant_failed"})
                finally:
                    if callable(close := getattr(stream, "close", None)):
                        close()
        except (TurnConflict, JobLockedError):
            self.json({"error": "assistant_conflict"}, 409)
        except (OSError, ValueError):
            self.json({"error": "invalid_assistant_request"}, 422)

    def assistant_event(self, data):
        self.wfile.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
        self.wfile.flush()

    def post_project_create(self, data):
        creation = self.server.project_creation
        if creation is None:
            raise KeyError("project-create")
        if set(data) - {"plan"}:
            self.json({"error": "invalid_body"}, 400)
            return
        from . import project_plan
        try:
            plan = project_plan.validate(data["plan"]) if data else None
            with creation.lock:
                if self.server.retiring.is_set():
                    self.deny()
                    return
                workspace = creation.confirm()
                self.server.workspaces.setdefault(workspace.id, workspace)
                state = creation.describe()
                if plan and not workspace.read_only:
                    current = project_plan.latest(workspace.root)
                    if current is None:
                        project_plan.save(workspace.root, plan, 0)
                    elif {k: current[k] for k in plan} != plan:
                        raise RuntimeError("Plan changed")
        except RuntimeError:
            self.json({"error": "plan_changed"}, 409)
        except TextJobError as exc:
            if exc.kind == "stale":
                self.json({"error": "alphaCreateSourceChanged"}, 409)
            else:
                self.json({"error": "alphaCreateFailed"}, 422)
        except (OSError, ValueError):
            self.json({"error": "alphaCreateFailed"}, 422)
        else:
            self.json(state)

    def get_production_jobs(self, key, query):
        page = getattr(self.server.process_controls.get(key), "production_page", None)
        if not callable(page):
            raise KeyError("production-jobs")
        limits = query.get("limit", ["30"])
        cursors = query.get("before", [])
        if (query.keys() - {"limit", "before"} or len(limits) != 1
                or not re.fullmatch(r"[1-9][0-9]?|100", limits[0])
                or ("before" in query and (len(cursors) != 1 or not cursors[0]))):
            self.json({"error": "invalid_body"}, 400)
            return
        limit = int(limits[0])
        try:
            result = page(before=cursors[0] if cursors else None, limit=limit)
        except ValueError:
            self.json({"error": "invalid_body"}, 400)
            return
        if (not isinstance(result, dict)
                or result.keys() != {"workspace", "tracked", "jobs", "next_cursor"}
                or result["workspace"] != key or type(result["tracked"]) is not bool
                or not isinstance(result["jobs"], list) or len(result["jobs"]) > limit):
            raise ValueError("Invalid production job page")
        ids = set()
        for row in result["jobs"]:
            if (not isinstance(row, dict)
                    or row.keys() != {"job", "generation", "category", "attempts", "state", "selected"}
                    or not isinstance(row["job"], str) or not SHA256.fullmatch(row["job"])
                    or type(row["generation"]) is not int or not 1 <= row["generation"] < 2**63
                    or type(row["attempts"]) is not int or row["attempts"] < 0
                    or type(row["selected"]) is not bool
                    or row["category"] not in ("story_cutscene", "mission", "phone", "ambient")
                    or row["state"] not in ("queued", "running", "expired", "failed", "done")):
                raise ValueError("Invalid production job item")
            identity = (row["job"], row["generation"])
            if identity in ids:
                raise ValueError("Duplicate production job item")
            ids.add(identity)
        cursor = result["next_cursor"]
        if not result["tracked"] and (ids or cursor is not None):
            raise ValueError("Invalid untracked production job page")
        if cursor is not None:
            if len(ids) != limit or cursor in cursors:
                raise ValueError("Invalid production job cursor")
            last = result["jobs"][-1]
            if cursor != f'{key}:{last["job"]}:{last["generation"]}':
                raise ValueError("Invalid production job cursor")
        self.json(result)

    def get_preview_queue(self, key, query):
        offer = self.server.preview_offer()
        page = getattr(self.server.preview_binding, "queue_page", None)
        if not offer or offer["workspace"] != key or not callable(page):
            raise KeyError("preview")
        if query.get("revision") != [offer["revision"]]:
            self.json({"error": "alphaUnavailable"}, 409)
            return
        limits = query.get("limit", ["10"])
        cursors = query.get("after", [])
        if (query.keys() - {"revision", "limit", "after"}
                or len(limits) != 1 or not re.fullmatch(r"[1-9]|1[0-9]|20", limits[0])
                or ("after" in query and (len(cursors) != 1 or not SHA256.fullmatch(cursors[0])))):
            self.json({"error": "invalid_body"}, 400)
            return
        limit = int(limits[0])
        try:
            result = page(key, offer["revision"], after=cursors[0] if cursors else None, limit=limit)
        except (OSError, ValueError, RuntimeError):
            self.json({"error": "alphaUnavailable"}, 409)
            return
        if (not isinstance(result, dict) or result.keys() != {"items", "next_cursor"}
                or not isinstance(result["items"], list) or len(result["items"]) > limit):
            raise ValueError("Invalid preview queue page")
        jobs = set()
        for row in result["items"]:
            if (not isinstance(row, dict) or row.keys() != {"job", "state"}
                    or not isinstance(row["job"], str) or not SHA256.fullmatch(row["job"])
                    or row["job"] in jobs
                    or row["state"] not in ("queued", "running", "expired", "failed", "qc", "ready")):
                raise ValueError("Invalid preview queue item")
            jobs.add(row["job"])
        cursor = result["next_cursor"]
        if cursor is not None and (not jobs or cursor != result["items"][-1]["job"] or cursor in cursors):
            raise ValueError("Invalid preview queue cursor")
        self.json(result)

    def get_chapters(self, key):
        offer = self.server.chapter_offer()
        if offer is None or offer["workspace"] != key:
            raise KeyError("chapters")
        try:
            result = self.server.chapter_binding.chapters(key, offer["revision"])
        except (OSError, RuntimeError):
            self.json({"error": "chapterUnavailable"}, 409)
            return
        if (not isinstance(result, dict) or result.keys() != {"items", "active"}
                or not isinstance(result["items"], list) or len(result["items"]) > 200):
            raise ValueError("Invalid chapter page")
        counts = ("jobs", "queued", "running", "done", "failed")
        chapters = set()
        for row in result["items"]:
            if (not isinstance(row, dict) or row.keys() != {"chapter", "title", "launchable", "blocked", *counts}
                    or not isinstance(row["chapter"], str) or not CHAPTER.fullmatch(row["chapter"])
                    or row["chapter"] in chapters
                    or not isinstance(row["title"], str) or not 1 <= len(row["title"]) <= 140
                    or not row["title"].isprintable()
                    or any(type(row[name]) is not int or row[name] < 0 for name in counts)
                    or row["queued"] + row["running"] + row["done"] + row["failed"] > row["jobs"]
                    or type(row["launchable"]) is not bool
                    or (row["blocked"] is not None and row["blocked"] not in CHAPTER_BLOCKS)
                    or (row["launchable"] and (row["blocked"] is not None or row["jobs"] < 1))):
                raise ValueError("Invalid chapter item")
            chapters.add(row["chapter"])
        if result["active"] is not None and result["active"] not in chapters:
            raise ValueError("Invalid active chapter")
        self.json({"workspace": key, "revision": offer["revision"], **result,
                   "read_only": self.server.workspaces[key].read_only})

    def take_binding_for(self, key):
        offer = self.server.take_offer()
        if offer is None or offer["workspace"] != key:
            raise KeyError("takes")
        return offer

    def get_takes(self, key, query):
        offer = self.take_binding_for(key)
        allowed = TAKE_QUERY
        if getattr(self.server.take_binding, "supports_collections", False) is True:
            allowed = allowed | {"group", "search"}
        if (query is None or query.keys() - allowed or any(len(values) != 1 for values in query.values())):
            self.json({"error": "invalid_body"}, 400)
            return
        values = {name: query[name][0] for name in query}
        limit = values.get("limit", "30")
        if (not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 100
                or ("chapter" in values and not CHAPTER.fullmatch(values["chapter"]))
                or ("group" in values and ("chapter" in values or not CHAPTER.fullmatch(values["group"])))
                or ("search" in values and (not 1 <= len(values["search"]) <= 80 or not values["search"].isprintable()))
                or ("after" in values and not SHA256.fullmatch(values["after"]))):
            self.json({"error": "invalid_body"}, 400)
            return
        limit = int(limit)
        try:
            filters = {name: values[name] for name in ("group", "search") if name in values}
            result = self.server.take_binding.takes(key, offer["revision"], chapter=values.get("chapter"),
                                                    after=values.get("after"), limit=limit, **filters)
        except ValueError:
            self.json({"error": "invalid_body"}, 400)
            return
        except (OSError, RuntimeError):
            self.json({"error": "takesUnavailable"}, 409)
            return
        if (not isinstance(result, dict) or result.keys() != {"items", "next_cursor"}
                or not isinstance(result["items"], list) or len(result["items"]) > limit):
            raise ValueError("Invalid take page")
        fields = {"take", "chapter", "speaker", "text", "state", "generation", "seconds", "repairs", "audio"}
        takes = set()
        for row in result["items"]:
            if (not isinstance(row, dict) or row.keys() != fields
                    or not isinstance(row["take"], str) or not SHA256.fullmatch(row["take"]) or row["take"] in takes
                    or ("group" in values and row["chapter"] is not None)
                    or (row["chapter"] is not None and (not isinstance(row["chapter"], str)
                                                        or not CHAPTER.fullmatch(row["chapter"])))
                    or (row["speaker"] is not None and (not isinstance(row["speaker"], str)
                                                        or not 1 <= len(row["speaker"]) <= 80
                                                        or not row["speaker"].isprintable()))
                    or not isinstance(row["text"], str) or not 1 <= len(row["text"]) <= 400
                    or not row["text"].isprintable()
                    or not isinstance(row["state"], str) or row["state"] not in TAKE_STATES
                    or type(row["generation"]) is not int or row["generation"] < 1
                    or type(row["repairs"]) is not int or row["repairs"] < 0
                    or (row["seconds"] is not None and (type(row["seconds"]) is not float
                                                        or not math.isfinite(row["seconds"])
                                                        or not 0 < row["seconds"] <= 3600))
                    or type(row["audio"]) is not bool):
                raise ValueError("Invalid take item")
            takes.add(row["take"])
        cursor = result["next_cursor"]
        if cursor is not None and (len(result["items"]) != limit or cursor != result["items"][-1]["take"]):
            raise ValueError("Invalid take cursor")
        self.json({"workspace": key, "revision": offer["revision"], **result,
                   "read_only": self.server.workspaces[key].read_only})

    def get_take_tools(self, key):
        offer = self.take_binding_for(key)
        try:
            tools = self.server.take_binding.tools(key, offer["revision"])
        except (OSError, RuntimeError):
            self.json({"error": "takesUnavailable"}, 409)
            return
        if not isinstance(tools, list) or len(tools) > 40:
            raise ValueError("Invalid take tools")
        names = set()
        for row in tools:
            if (not isinstance(row, dict) or row.keys() != {"tool", "title", "kind", "needs_gpu"}
                    or not isinstance(row["tool"], str) or not TAKE_TOOL.fullmatch(row["tool"])
                    or row["tool"] in names
                    or not isinstance(row["title"], str) or not 1 <= len(row["title"]) <= 80
                    or not row["title"].isprintable()
                    or row["kind"] not in ("rerender", "repair") or type(row["needs_gpu"]) is not bool):
                raise ValueError("Invalid take tool")
            names.add(row["tool"])
        self.json({"tools": tools})

    def get_take_audio(self, key, take):
        offer = self.take_binding_for(key)
        if not SHA256.fullmatch(take):
            raise KeyError(take)
        try:
            audio = self.server.take_binding.audio(key, offer["revision"], take)
        except KeyError:
            raise
        except (OSError, ValueError, RuntimeError):
            self.json({"error": "takesUnavailable"}, 409)
            return
        if (type(audio) is not bytes or not 12 <= len(audio) <= MAX_TAKE_AUDIO
                or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE"):
            raise ValueError("Invalid take audio")
        self.reply(audio, "audio/wav")

    def post_take_apply(self, key, take, data):
        workspace = self.server.workspaces[key]
        offer = self.server.take_offer()
        if offer is None or offer["workspace"] != key or not SHA256.fullmatch(take):
            raise KeyError(key)
        if workspace.read_only:
            self.json({"error": "read_only"}, 403)
            return
        if (data.keys() != {"revision", "tool", "request_id"}
                or not isinstance(data["revision"], str) or not SHA256.fullmatch(data["revision"])
                or not isinstance(data["tool"], str) or not TAKE_TOOL.fullmatch(data["tool"])
                or not isinstance(data["request_id"], str) or not _uuid4(data["request_id"])):
            self.json({"error": "invalid_body"}, 400)
            return
        if data["revision"] != offer["revision"]:
            self.json({"error": "takesUnavailable"}, 409)
            return
        if self.server.retiring.is_set():
            self.deny()
            return
        try:
            result = self.server.take_binding.apply(
                key, data["revision"], take=take, tool=data["tool"], request_id=data["request_id"])
        except ValueError as exc:
            reason = exc.args[0] if exc.args else None
            if isinstance(reason, str) and reason in TAKE_BLOCKS:
                self.json({"error": "takeBlocked", "reason": reason}, 409)
            else:
                self.json({"error": "takeActionFailed"}, 502)
            return
        except (OSError, RuntimeError):
            self.json({"error": "takeActionFailed"}, 502)
            return
        if (not isinstance(result, dict) or result.keys() != {"take", "job", "state"}
                or result["take"] != take or not isinstance(result["job"], str)
                or not SHA256.fullmatch(result["job"]) or result["state"] != "working"):
            self.json({"error": "takeActionFailed"}, 502)
            return
        self.json(result, 202)

    def post_chapter_launch(self, key, data):
        workspace = self.server.workspaces[key]
        offer = self.server.chapter_offer()
        if offer is None or offer["workspace"] != key:
            raise KeyError(key)
        if workspace.read_only:
            self.json({"error": "read_only"}, 403)
            return
        if (data.keys() != {"revision", "chapter", "request_id"}
                or not isinstance(data["revision"], str) or not SHA256.fullmatch(data["revision"])
                or not isinstance(data["chapter"], str) or not CHAPTER.fullmatch(data["chapter"])
                or not isinstance(data["request_id"], str) or not _uuid4(data["request_id"])):
            self.json({"error": "invalid_body"}, 400)
            return
        if data["revision"] != offer["revision"]:
            self.json({"error": "chapterUnavailable"}, 409)
            return
        if self.server.retiring.is_set():
            self.deny()
            return
        try:
            result = self.server.chapter_binding.launch(
                key, data["revision"], chapter=data["chapter"], request_id=data["request_id"])
        except ValueError as exc:
            reason = exc.args[0] if exc.args else None
            if isinstance(reason, str) and reason in CHAPTER_BLOCKS:
                self.json({"error": "chapterBlocked", "reason": reason}, 409)
            else:
                self.json({"error": "chapterLaunchFailed"}, 502)
            return
        except (OSError, RuntimeError):
            self.json({"error": "chapterLaunchFailed"}, 502)
            return
        if (not isinstance(result, dict) or result.keys() != {"chapter", "jobs", "receipt"}
                or result["chapter"] != data["chapter"] or type(result["jobs"]) is not int or result["jobs"] < 1
                or not isinstance(result["receipt"], str) or not SHA256.fullmatch(result["receipt"])):
            self.json({"error": "chapterLaunchFailed"}, 502)
            return
        self.json(result, 202)

    def post_preview(self, key, data, *, action):
        workspace = self.server.workspaces[key]
        if workspace.read_only:
            self.json({"error": "read_only"}, 403)
            return
        offer = self.server.preview_offer()
        if offer is None or offer["workspace"] != key:
            raise KeyError(key)
        binding = self.server.preview_binding
        callback = getattr(binding, "open_review" if action == "review" else action, None)
        if not callable(callback):
            raise KeyError(key)
        fields = {"revision"}
        if action == "rerender":
            fields |= {"expected_job", "request_id"}
        elif action == "review" and "job" in data and any(
                callable(getattr(binding, name, None)) for name in ("rerender", "queue_page")):
            fields.add("job")
        if (data.keys() != fields or not isinstance(data["revision"], str) or not SHA256.fullmatch(data["revision"])
                or any(not isinstance(data[name], str) or not SHA256.fullmatch(data[name])
                       for name in fields & {"expected_job", "job"})
                or ("request_id" in fields and (not isinstance(data["request_id"], str)
                                               or len(data["request_id"]) != 36))):
            self.json({"error": "invalid_body"}, 400)
            return
        error = "alphaUnavailable" if action == "review" else "previewSubmissionFailed"
        if data["revision"] != offer["revision"]:
            self.json({"error": error}, 409)
            return
        if self.server.retiring.is_set():
            self.deny()
            return
        try:
            result = callback(key, data["revision"], **{name: data[name] for name in fields - {"revision"}})
        except (OSError, ValueError, RuntimeError):
            self.json({"error": error}, 409)
            return
        if action == "review":
            self.register_preview_review(workspace, result, data.get("job"))
            return
        job = result.get("job") if isinstance(result, dict) else None
        if not isinstance(job, str) or not SHA256.fullmatch(job):
            self.json({"error": "previewSubmissionFailed"}, 502)
            return
        self.json({"job": job}, 202)

    def register_preview_review(self, workspace, result, expected_job=None):
        if (not isinstance(result, dict) or result.keys() != {"review_root", "request_id"}
                or not isinstance(result["review_root"], str) or not isinstance(result["request_id"], str)):
            self.json({"error": "alphaUnavailable"}, 502)
            return
        folder, separator, job = result["review_root"].partition("/")
        if (folder != "preview-review" or not separator or not SHA256.fullmatch(job)
                or (expected_job is not None and job != expected_job)
                or result["request_id"] != f"preview-{job}"):
            self.json({"error": "alphaUnavailable"}, 502)
            return
        try:
            target = Workspace(local_path(workspace.root, result["review_root"]), "review", read_only=True)
            card = Inbox(target).card(result["request_id"])
            if card["kind"] != "listening_ab" or card["detail"]["blocked"]:
                raise ValueError("Unusable preview comparison")
        except (KeyError, OSError, ValueError, RuntimeError):
            self.json({"error": "alphaUnavailable"}, 409)
            return
        with self.server.events.condition:
            if self.server.retiring.is_set():
                self.deny()
                return
            registered = self.server.workspaces.setdefault(target.id, target)
        if registered.kind != "review" or registered.root != target.root or not registered.read_only:
            self.json({"error": "alphaUnavailable"}, 409)
            return
        self.json({"workspace": registered.id, "request_id": result["request_id"]})

    def post_process_control(self, key, data):
        workspace = self.server.workspaces[key]
        control = self.server.process_controls.get(key)
        if workspace.read_only:
            self.json({"error": "read_only"}, 403)
        elif control is None:
            self.json({"error": "process_unavailable"}, 409)
        elif data.keys() != {"action", "revision"}:
            self.json({"error": "process_invalid"}, 422)
        else:
            try:
                result = self.server.transition_process(control, data["action"], data["revision"])
            except ProcessConflict as exc:
                self.json({"error": "process_conflict", "status": exc.status}, 409)
            except JobLockedError:
                self.json({"error": "process_busy"}, 409)
            except ProcessReceiptWriteError:
                error = {"error": "process_save_failed"}
                try:
                    current = self.server.process_status(control)
                except (JobLockedError, OSError, ValueError):
                    current = None
                if current is not None:
                    error["status"] = current
                self.json(error, 422)
            except (OSError, ValueError):
                self.json({"error": "process_invalid"}, 422)
            else:
                if result is None:
                    self.deny()
                else:
                    self.json(result)
