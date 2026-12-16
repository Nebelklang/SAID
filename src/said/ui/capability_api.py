"""Authenticated capability projections. The WebUI handler owns the session and CSRF checks."""
import re

BASE = "/api/v1"



UI_BASE = BASE + "/ui/"


def ui_path(path):
    """Preserve query encoding and dispatch through the ordinary WebUI checks."""
    if path.startswith(UI_BASE):
        suffix = path[len(UI_BASE):]
        if suffix.partition("?")[0] == "alive" or suffix.startswith("v1/"):
            return path
        return "/api/" + suffix
    return path


def ui_spec(port):
    """Transport catalogue. Availability depends on project, mode and installed tools."""
    paths = {}
    def register(method, prefix, names):
        for name in names.split():
            path = UI_BASE + prefix + name
            op = {"operationId":method+"_"+re.sub(r"[^a-zA-Z0-9]+","_",prefix+name).strip("_"),
                  "summary": method.upper()+" "+prefix+name,
                  "responses":{"200":{"description":"WebUI response. Inspect Content-Type."}}}
            params = [{"name":key,"in":"path","required":True,"schema":{"type":"string"}}
                      for key in re.findall(r"{(\w+)}",path)]
            if params:
                op["parameters"] = params
            if method == "post":
                op["security"] = [{"session":[],"csrf":[]}]
                params = op.setdefault("parameters",[])
                params.append({"name":"Origin","in":"header","required":True,"schema":{"type":"string"}})
                content = {"application/json":{"schema":{"type":"object"}}}
                if name in ("mix-store","share-clip","mod-port","print","project-portable"):
                    if name in ("mix-store","share-clip","mod-port"):
                        content.clear()
                    content["application/octet-stream"] = {"schema":{"type":"string","format":"binary"}}
                op["requestBody"] = {"required":True,"content":content}
            paths.setdefault(path,{})[method] = op

    register("get","","""session works model-inventory model-setup models/benchmark agent-launcher
        agent-tools sound-studio sound-studio/{job}/{clip}.wav disc texture texture/{name}
        events games games-overview games/{game} mix-media""")
    register("post","","""chat device-link diagnostics disc disc/dash2 games-overview games-overview/stop
        mix-store mod-port model-setup models/benchmark print profile-sync project-create project-external
        project-import project-locations project-media project-options project-plan project-portable
        project-recording project-storage scene-provider scene-rights share-clip sound-studio texture web-chat""")
    game = "games/{game}/"
    register("get",game,"""audio/{hash} packages packages/{package}/takes packages/{package}/takes/{take}/audio
        scenes lines profile-draft cast plan outline outline-input addon-source""")
    register("post",game,"iostore wwise rescan kind outline outline/clear packages packages/{package}/archive")
    ws = "workspaces/{workspace}/"
    register("get",ws,"""sandbox-pcm/{id}/{track} sandbox-thumb/{id} sandbox-live/{id} sandbox-video/{id}
        sandbox-cues sandbox-names/{id} sandbox-clip/{file} web-chat scene-register bible production-jobs
        chapters takes takes/tools takes/{take}/audio preview/queue preview assistant cover title-icon hero
        logo text-export process-control inbox progress inbox/{id} media/{id}/{file} audio/{id}/{file}""")
    register("post",ws,"""bible assistant text-editor format-export text-export process-control chapters/launch
        takes/{take}/apply preview preview/review preview/rerender inbox/{id}/decision inbox/{id}/dry-run inbox/{id}/play""")
    for endpoint, keys in (("works",["q"]),("mix-media",["workspace","file"])):
        paths[UI_BASE+endpoint]["get"]["parameters"] = [
            {"name":key,"in":"query","required":True,"schema":{"type":"string"}} for key in keys]
    def query(endpoint, name, schema, required=False):
        paths[UI_BASE+endpoint]["get"].setdefault("parameters",[]).append({
            "name":name,"in":"query","required":required,"schema":schema})

    def body(endpoint, fields, optional=()):
        op = paths[UI_BASE+endpoint]["post"]
        op["requestBody"]["content"]["application/json"]["schema"] = {
            "type":"object","properties":fields,"additionalProperties":False,
            "required":[key for key in fields if key not in optional]}
        op["responses"]["409"] = {"description":"Unavailable or changed. Read the current status before retrying."}
        return op

    pin = {"type":"string","pattern":"^[a-f0-9]{64}$"}
    preview = ws+"preview"
    for endpoint in (preview,preview+"/queue"):
        query(endpoint,"revision",pin,True)
    for endpoint, cursor, schema, maximum, default in (
            (preview+"/queue","after",pin,20,10),
            (ws+"production-jobs","before",{"type":"string","minLength":1},100,30)):
        query(endpoint,cursor,schema)
        query(endpoint,"limit",{"type":"integer","minimum":1,"maximum":maximum,"default":default})
    submit = body(preview,{"revision":pin})
    repeat = body(preview+"/rerender",{"revision":pin,"expected_job":pin,
        "request_id":{"type":"string","format":"uuid","description":"New UUID v4 per variation. Reuse it for retries."}})
    for op in (submit,repeat):
        del op["responses"]["200"]
        op["responses"]["202"] = {"description":"Queued. Poll the matching workspace preview revision.",
            "content":{"application/json":{"schema":{"type":"object","properties":{"job":pin},"required":["job"]}}}}
    body(preview+"/review",{"revision":pin,"job":pin},optional=("job",))["description"] = (
        "Open a completed preview. Only include job when preview_queue_available or "
        "preview_rerender_available is set in the session.")
    query("models/benchmark","model",{"type":"string","default":"drama3"})
    body("models/benchmark",{"model":{"type":"string"},"action":{"type":"string",
        "enum":["start","balance","disable","enable"]}})["description"] = (
        "Choose a model ID from GET models/benchmark. A successful start acknowledges the request. "
        "Poll the same model for completion before using the profile.")

    def header(endpoint, key, description, required=False, method="post"):
        paths[UI_BASE+endpoint][method].setdefault("parameters",[]).append({
            "name":key,"in":"header","required":required,"schema":{"type":"string"},
            "description":description})

    header("mix-store","X-SAID-Clip",
           "JSON object with workspace and action (load, save or remove). For writes send revision "
           "from load, including the empty string for a new comparison. Load and remove use one ASCII digit 0 as the entire body.",True)
    mix = paths[UI_BASE+"mix-store"]["post"]
    mix["requestBody"]["description"] = (
        "Save only: 4-byte big-endian JSON byte length, UTF-8 array of [name, MIME type, byte count, "
        "reference] entries, then bytes in order for entries without a reference. "
        "For load or remove send the single byte 0x30 with application/octet-stream.")
    mix["responses"]["409"] = {"description":"Revision changed. Reload and compare before saving again."}
    header("share-clip","X-SAID-Clip",
           "JSON object with bytes (source byte count), mb (8, 10, 20, 25 or 50), mode (audio, video, "
           "silent or dub) and optional start/end in seconds. Append dub audio after source only in dub mode.",True)
    header("project-portable","X-SAID-Portable",
           "Required for binary upload only. Printable ASCII JSON metadata including action preview or restore, at most 1024 characters.")
    header("print","X-SAID-Filename","Required for binary import. Percent-encoded file name.")
    header("print","X-SAID-Print-Medium","Optional medium for binary import.")
    header("print","X-SAID-Location","Optional project location ID for binary import.")
    paths[UI_BASE+"mod-port"]["post"]["requestBody"]["description"] = (
        "4-byte little-endian JSON byte length, UTF-8 request object, then payloads in files order.")
    header("mix-media","Range","Single byte range, for example bytes=0-1023.",method="get")
    paths[UI_BASE+"mix-media"]["get"]["responses"].update({
        "206":{"description":"Requested byte range."},"416":{"description":"Invalid or unavailable byte range."}})
    return {"openapi":"3.1.0","info":{"title":"SAID WebUI transport","version":"1.0.0"},
            "security":[{"session":[]}],"components":security(port),"paths":paths}


def security(port):
    return {"securitySchemes":{
        "session":{"type":"apiKey","in":"cookie","name":f"said_sid_{port}"},
        "csrf":{"type":"apiKey","in":"header","name":"X-SAID-Token"}}}


def openapi(registry, port):
    def operation(method, summary, *, schema=None, inputs=None, code="200", stream=False, job=False):
        mime = "text/event-stream" if stream else "application/json"
        data = {"summary": summary, "responses": {code: {"description": "Success",
                "content": {mime: {"schema": schema or {"type": "object"}}}},
                "default": {"description": "Request failed"}}}
        if job:
            data["parameters"] = [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]
        if method == "post":
            data["security"] = [{"session": [], "csrf": []}]
            data["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": inputs or {"type": "object", "additionalProperties": False}}}}
        return {method: data}

    paths = {BASE + "/capabilities": operation("get", "Registered capabilities"),
             BASE + "/events": operation("get", "Capability status notifications", stream=True,
                                         schema={"type": "string"}),
             BASE + "/jobs/{id}": operation("get", "Job and result", job=True),
             BASE + "/jobs/{id}/cancel": operation("post", "Request cancellation", job=True)}
    for cap in registry.tools.values():
        info = cap.description
        prefix = BASE + "/capabilities/" + cap.id
        paths[prefix + "/run"] = operation("post", info["ui"]["label"], inputs=info["inputSchema"],
                                           schema=info["outputSchema"])
        paths[prefix + "/jobs"] = operation("post", info["ui"]["label"], inputs=info["inputSchema"], code="202")
    return {"openapi": "3.1.0", "info": {"title": "SAID local capabilities", "version": "1.0.0"},
            "security": [{"session": []}], "components": security(port), "paths": paths}


def managed(handler, manager, body, key=None):
    from .addon_manager import Cancelled
    if handler.server.retiring.is_set():
        return handler.json({"error":"addon_stale"},409)
    if not manager.lock.acquire(blocking=False):
        return handler.json({"error":"addon_busy"},409)
    try:
        if key is not None:
            return handler.json(manager.start(key,body),202)
        return handler.json(manager.snapshot() if body is None else manager.change(body))
    except Cancelled:
        return handler.json({"cancelled":True})
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,RecursionError) as exc:
        known = {"addon_stale","addon_busy","addon_limit","unavailable","edition","wasm_approval",
                 "wasm_runtime","file_too_large","local_file_required","invalid_destination",
                 "destination_exists","wasm_source_size","wasm_import_or_start","wasm_memory",
                 "invalid_inputs","disc_picker_failed","unsupported_rights","wasm_invalid"}
        return handler.json({"error":str(exc) if str(exc) in known else "addon_invalid"},422)
    finally:
        manager.lock.release()


def handle(handler, path, body=None):
    registry = handler.server.capabilities
    manager = getattr(handler.server,'addon_manager',None)
    if manager and path == BASE + '/addons':
        return managed(handler,manager,body)
    if body is None:
        if path == BASE + "/capabilities":
            if manager:
                with manager.lock:
                    return handler.json(dict(registry.listing(), revision=manager.revision))
            return handler.json(registry.listing())
        if path == BASE + "/openapi.json":
            spec = openapi(registry, handler.server.server_port)
            if manager:
                paths = spec["paths"]
                paths[BASE+"/addons"] = {"get":{"summary":"Local add-on inventory and revision",
                    "responses":{"200":{"description":"Inventory"}}}}
                for key in list(paths):
                    if key.endswith("/run"):
                        del paths[key]
                    elif key.endswith("/jobs"):
                        schema=paths[key]["post"]["requestBody"]["content"]["application/json"]
                        schema["schema"]={"type":"object","required":["revision","inputs"],
                            "properties":{"revision":{"type":"string"},"inputs":schema["schema"]}}
            return handler.json(spec)
        if path == BASE + "/events":
            return handler.stream("capabilities", capabilities=True)
    job = re.fullmatch(BASE + r"/jobs/([0-9a-f]{32})(/cancel)?", path)
    if job and (body is not None) == bool(job[2]):
        with registry.lock:
            current = registry.jobs.get(job[1])
        if not current:
            return handler.json({"error": "job_not_found"}, 404)
        if body is not None:
            if body:
                return handler.json({"error": "invalid_body"}, 400)
            current.cancel()
        return handler.json(current.snapshot())
    call = re.fullmatch(BASE + r"/capabilities/([a-z][a-z0-9_]{0,47})/(jobs|run)", path)
    if call and body is not None:
        if manager:
            if call[2] != "jobs":
                return handler.json({"error":"unavailable"},403)
            return managed(handler,manager,body,call[1])
        try:
            if call[2] == "jobs":
                item = registry.start(call[1], body, background=True)
                return handler.json(item.snapshot(), 202)
            return handler.json(registry.run(call[1], body))
        except ValueError as exc:
            code = str(exc)
            return handler.json({"error": code}, {"busy": 409, "unavailable": 403, "worker_unavailable": 503}.get(code, 422))
    return handler.json({"error": "not_found"}, 404)
