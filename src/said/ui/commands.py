"""The local server entry point and the shared chat bridge."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import json
import os
import sys
import time
import webbrowser
from pathlib import Path

from said.core.jobs import project_lock, write_receipt

from .games import GameCatalog
from .inbox import Conflict, Inbox, REQUEST_LIMIT, identifier
from .project_create import BrowserProjects, ProjectCreation
from .server import LOOPBACK, SESSION, make_server
from .workspaces import Workspace, data_dir, document, local_path, registered

MAX_LIBRARY_GAMES = 200


def status():
    offline = {"running": False}
    try:
        record = document(data_dir(), SESSION)
    except (OSError, ValueError, RecursionError):
        return offline
    if not isinstance(record, dict):
        return offline
    port, pid = record.get("port"), record.get("pid")
    if type(port) is not int or not 1 <= port <= 65535 or type(pid) is not int or pid <= 0:
        return offline
    client = http.client.HTTPConnection(LOOPBACK, port, timeout=0.4)
    try:
        instance = identifier(record.get("instance"))
        client.request("GET", "/api/alive?instance=" + instance)
        response = client.getresponse()
        if response.status != 200:
            return offline
        payload = response.read(4097)
        if len(payload) > 4096:
            return offline
        live = json.loads(payload)
        if not isinstance(live, dict) or live.get("instance") != instance:
            return offline
        workspaces = live.get("workspaces", record.get("workspaces"))
        if not isinstance(workspaces, list) or not all(isinstance(key, str) for key in workspaces):
            return offline
        return {"running": True, "url": f"http://{LOOPBACK}:{port}",
                "pid": pid, "port": port, "workspaces": workspaces}
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return offline
    finally:
        client.close()


@contextmanager
def session(workspaces, port, *, language="auto", process_controls=None, gpu_status_provider=None,
            model_status_provider=None, project_creation=None, preview_binding=None, assistant=None, discovery_port=None,
            chapter_binding=None, games=None, take_binding=None, model_setup=None):
    root = data_dir()
    with project_lock(root, "ui-session"), make_server(
        workspaces, port, language=language, process_controls=process_controls,
        gpu_status_provider=gpu_status_provider, model_status_provider=model_status_provider,
        project_creation=project_creation, preview_binding=preview_binding, assistant=assistant,
        discovery_port=discovery_port, chapter_binding=chapter_binding, games=games, take_binding=take_binding,
        model_setup=model_setup,
    ) as server:
        write_receipt(local_path(root, SESSION), {"schema": "said.ui.session.v1", "pid": os.getpid(),
                      "port": server.server_port, "instance": server.identity, "workspaces": list(workspaces),
                      **({"preferred_port": server.server_port} if port is None else {})})
        yield server


def serve(args, *, initialized=None, model_status_provider=None):
    target = Workspace(args.job) if initialized is not None else None
    workspaces = (registered((target.root,)) if target is not None else
                  registered(args.project, args.review_root, read_only=args.read_only))
    texture = None
    if getattr(args, "texture", None):
        from .texture_preview import TexturePreview

        if args.read_only:
            raise ValueError("--texture requires a writable preview session")
        texture = TexturePreview(args, data_dir())
    port = args.port
    creation = None
    if binding := getattr(args, "create_project", None):
        if args.read_only or len(binding) != 1:
            raise ValueError("--create-project requires one binding and a writable UI session")
        creation = ProjectCreation(binding[0], workspaces, data_dir())
        if creation.workspace is not None:
            workspaces.setdefault(creation.workspace.id, creation.workspace)
    roots = list(getattr(args, "game", None) or ())
    library = getattr(args, "library", None)
    if library is not None:
        from said.game import library as library_scan

        known = {Path(root).resolve() for root in roots}
        roots.extend(path for path in library_scan.candidates(library, limit=MAX_LIBRARY_GAMES, follow_links=True)[0]
                     if path.resolve() not in known)
    if getattr(args, "work_dir", None) and not roots:
        raise ValueError("--work-dir requires --game or --library")
    games = GameCatalog(roots, getattr(args, "voice_models", None) or (), getattr(args, "lang", None),
                        work_dir=getattr(args, "work_dir", None), read_only=args.read_only) if roots else None
    if games is not None and library is not None:
        games.attach_library([library])
    browser_projects = None
    media = getattr(args, "media", None)
    if target is None and creation is None and not args.project and not args.review_root:
        browser_projects = BrowserProjects(data_dir(), workspaces, games, args.read_only)
    disc = None
    if getattr(args, "disc", None):

        if browser_projects is None or args.read_only or media or texture:
            raise ValueError("--disc requires its own writable new-project session")

    elif getattr(args, "disc_output", None):
        raise ValueError("--disc-output requires --disc")
    if browser_projects is not None and not args.read_only and not media and not texture:
        from .disc_session import DiscSession
        disc = DiscSession(getattr(args, "disc", None), getattr(args, "disc_output", None) or data_dir() / "disc-imports")
        browser_projects.disc = disc
    if media is not None:
        if browser_projects is None or args.read_only:
            raise ValueError("--media requires a writable new-project session")
        browser_projects.bind_media(media)
    assistant = None
    if config := getattr(args, "assistant_config", None):
        from .assistant import configured_assistant

        assistant = configured_assistant(config, workspaces)
    from said.core.model_setup import ModelSetup

    setup = ModelSetup(local_path(data_dir(), "model-setup.json"),
                       base_provider=model_status_provider, read_only=args.read_only)
    with session(workspaces, port, language=args.lang or "auto",
                 model_status_provider=setup.model_presets, project_creation=creation, assistant=assistant,
                 discovery_port=getattr(args, "discovery_port", None), games=games, model_setup=setup) as server:
        from said.core.capabilities import configured
        server.capabilities = configured(args)
        if (server.capabilities is None and browser_projects is not None and not args.read_only
                and disc is not None and disc.picker and not texture):
            from .addon_manager import AddonManager
            server.addon_manager = AddonManager(data_dir(), server.workspaces)
            server.capabilities = server.addon_manager.registry
        if server.capabilities:
            server.capabilities.publish = lambda: server.events.publish("capabilities", "capability.changed", "webui")
        server.disc = disc
        server.texture_preview = texture
        server.browser_projects = browser_projects
        if browser_projects and not browser_projects.read_only:
            from threading import Thread
            from .profile_sync import startup
            Thread(target=startup,daemon=True,name="profile-sync").start()
        if browser_projects is not None and not args.read_only and not texture:
            from .sound_studio import SoundStudio
            server.sound_studio = SoundStudio(data_dir())
            browser_projects.sound_studio = server.sound_studio
            server.sound_studio.setup = setup
            server.sound_studio.workspaces = server.workspaces
        from .lifecycle import Lifecycle, watch_console
        server.lifecycle = Lifecycle(server, setup)
        if os.name=="nt" and server.sound_studio is not None:
            from .media_setup import MediaSetup
            server.lifecycle.media = MediaSetup(data_dir())
            server.sound_studio.media_setup = server.lifecycle.media
            server.lifecycle.media.start()
        setup.start()
        if disc and not getattr(args,"disc",None) and not getattr(args,"disc_output",None):
            server.dialogue_batch.attach(server,data_dir())
        startup = {"url": server.url + "/?boot=" + server.boot}
        if texture:
            startup["url"] += "#/texture"
        if target is not None:
            startup["url"] += f"#/p/{target.id}/progress"
            startup.update(workspace=target.id, status=initialized["status"], source_fresh=initialized["source_fresh"])
        print(json.dumps(startup), flush=True)
        if not args.no_open:
            webbrowser.open(startup["url"])
        try:
            watch_console(server.lifecycle.stop)
            server.serve_forever()
        except KeyboardInterrupt:
            server.lifecycle.drain()
    return {"ok": True}


def bridge(inbox, action, *, data=None, key=None, channel, since=None, timeout=60):
    if action == "add":
        result = inbox.add(data, channel=channel)
        running = status()
        if running.get("running") and inbox.ws.id in running["workspaces"]:
            result["url"] = f'{running["url"]}/#/p/{inbox.ws.id}/inbox/{result["id"]}'
        return result
    if action == "show":
        return inbox.card(key)
    if action == "answer":
        try:
            return inbox.decide(key, data, channel=channel)
        except Conflict as exc:
            return {"ok": False, "error": "conflict", **exc.card}
    if action == "dry-run":
        return inbox.dry_run(key, data)
    if action == "wait":
        if not 0 <= timeout <= 60:
            raise ValueError("Wait timeout must be between 0 and 60 seconds")
        deadline = time.monotonic() + timeout
        while True:
            card = inbox.card(key)
            if card["version"] != since or time.monotonic() >= deadline:
                return card
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    return inbox.items(pending=True)


def cli_inbox(args):
    from said.review.files import read_stable_bytes
    ws = Workspace(args.project or args.review_root, "project" if args.project else "review")
    inbox = Inbox(ws)
    if args.command == "mcp":
        return mcp(inbox)
    data = json.loads(read_stable_bytes(args.file, limit=REQUEST_LIMIT).decode("utf-8-sig")) if hasattr(args, "file") else None
    return bridge(inbox, args.command, data=data, key=getattr(args, "id", None), channel="cli",
                  since=getattr(args, "since", None), timeout=getattr(args, "timeout", 60))


_TOOL_SPECS = {
    "said_inbox_create": ("add", "Add one human review request", {"data": {"type": "object"}}, ["data"]),
    "said_inbox_status": ("status", "List pending human review requests", {}, []),
    "said_inbox_show": ("show", "Read one review card and its current version", {"key": {"type": "string"}}, ["key"]),
    "said_inbox_answer": ("answer", "Save an explicitly human-confirmed decision",
                          {"key": {"type": "string"}, "data": {"type": "object"}}, ["key", "data"]),
    "said_inbox_dry_run": ("dry-run", "Validate a proposed text without writing",
                           {"key": {"type": "string"}, "data": {"type": "object"}}, ["key", "data"]),
}


def inbox_tool_list():
    return [{"name": name, "description": description,
             "inputSchema": {"type": "object", "properties": props, "required": required,
                             "additionalProperties": False}}
            for name, (_, description, props, required) in _TOOL_SPECS.items()]


def mcp(inbox):
    from said import __version__
    tool_list = inbox_tool_list()
    for line in iter(lambda: sys.stdin.buffer.readline(REQUEST_LIMIT + 1), b""):
        if len(line) > REQUEST_LIMIT:
            break
        request = None
        try:
            request = json.loads(line)
            if request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid protocol")
            if "id" not in request:
                continue
            method = request["method"]
            if method == "initialize":
                version = request.get("params", {}).get("protocolVersion")
                result = {"protocolVersion": version if version in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
                          else "2025-11-25", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "said-inbox", "version": __version__}}
            elif method == "tools/list":
                result = {"tools": tool_list}
            elif method == "ping":
                result = {}
            elif method == "tools/call":
                name = request["params"]["name"]
                action, _, props, required = _TOOL_SPECS[name]
                args = request["params"].get("arguments", {})
                if set(args) - props.keys() or not set(required) <= args.keys():
                    raise ValueError("Invalid tool arguments")
                if action == "answer":
                    actor = args["data"].get("by", "")
                    if not actor.startswith("agent:") or not actor.endswith("+human-confirmed"):
                        raise ValueError("MCP decisions require an explicitly human-confirmed actor")
                row = bridge(inbox, action, channel="mcp", **args)
                result = {"content": [{"type": "text", "text": json.dumps(row, ensure_ascii=False)}],
                          "structuredContent": row, "isError": row.get("ok") is False}
            else:
                raise KeyError(method)
            output = {"result": result}
        except (ValueError, KeyError, TypeError, OSError, AttributeError, RuntimeError):
            output = {"error": {"code": -32602, "message": "Invalid request or workspace state"}}
        print(json.dumps({"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                          **output}), flush=True)
    # stdout is exclusively the protocol.
    return None
