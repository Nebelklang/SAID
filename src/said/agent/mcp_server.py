"""Model Context Protocol server over stdio for the read-only game-map operations.

The tools are derived from the real argparse tree of `said game ...`. A call is turned back into an argv list and
runs through the same code path as the command line, in this process. The server never installs anything and never
writes a file: operations or options that could do so are not offered.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys

from said import __version__

PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
MAX_RESULT_CHARS = 200000
NO_AUTO_INSTALL = "SAID_NO_AUTO_INSTALL"

# Read-only operations of the game group. `text` (writes a file), `package`, `mod`, `translation` and `profile`
# are left out on purpose.
ALLOWED_OPERATIONS = ("library", "survey", "assets", "evidence", "lines", "cast", "plan", "timeline", "outline", "adapters")
# Input files the agent supplies itself (read only, never inside a game): any readable file is allowed.
# Only the game folder argument stays pinned to `--root`.
INPUT_FILE_OPTIONS = {"outline"}
# Options that are never offered: they write files or install packages.
HIDDEN_OPTIONS = {"help", "out", "output", "install"}
# Options that every call receives, whatever the agent sends.
FORCED_FLAGS = {"no_auto_install": "--no-auto-install"}
# String options that name folders although they are not typed as paths.
FOLDER_OPTIONS = {"models"}
NARROWING = ("limit", "scene", "speaker", "voiced", "category", "chapter", "action", "kind", "summary",
             "max_cost", "provider")
DEFAULT_HELP = {"root": "Game install folder (local path)"}

INSTRUCTIONS = ("Start with game_library on a folder that holds several games, or game_survey on one game folder, "
                "then use game_lines to read the dialogue index. Every tool is read-only: nothing is written, "
                "installed or launched. Results are candidates derived from files; ask the person before relying on them.")


class ToolError(Exception):
    """Arguments do not fit the schema (reported as JSON-RPC -32602)."""


def _subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def _tool_name(operation):
    return "game_" + "".join(c if c.isalnum() else "_" for c in operation)


def _property(action):
    kind = {int: "integer", float: "number"}.get(action.type, "string")
    scalar = {"type": kind}
    if action.choices is not None:
        scalar["enum"] = list(action.choices)
    if isinstance(action, argparse._StoreTrueAction):
        return {"type": "boolean"}
    many = isinstance(action, argparse._AppendAction) or action.nargs in ("+", "*")
    prop = {"type": "array", "items": scalar} if many else dict(scalar)
    if not many and action.default is not None and action.default is not False:
        prop["default"] = action.default
    return prop


class Tool:
    def __init__(self, operation, parser):
        self.operation = operation
        self.name = _tool_name(operation)
        self.description = parser.description or operation
        self.options = []      # (property, flag, action)
        self.positionals = []  # (property, action)
        self.forced = []
        self.required = []
        self.schema_properties = {}
        for action in parser._actions:
            if isinstance(action, argparse._HelpAction):
                continue
            positional = not action.option_strings
            key = action.dest if positional else action.option_strings[-1].lstrip("-").replace("-", "_")
            if key in FORCED_FLAGS and not positional:
                self.forced.append(FORCED_FLAGS[key])
                continue
            if key in HIDDEN_OPTIONS:
                if action.required:
                    raise RuntimeError("Operation %s needs the hidden option %s" % (operation, key))
                continue
            prop = _property(action)
            prop["description"] = (action.help or DEFAULT_HELP.get(key) or key).replace("%%", "%")
            if positional:
                self.positionals.append((key, action))
                if action.nargs not in ("?", "*"):
                    self.required.append(key)
            else:
                self.options.append((key, action.option_strings[-1], action))
                if action.required:
                    self.required.append(key)
            self.schema_properties[key] = prop

    def schema(self):
        return {"type": "object", "properties": self.schema_properties, "required": list(self.required),
                "additionalProperties": False}

    def listing(self):
        return {"name": self.name, "description": self.description, "inputSchema": self.schema()}

    def path_keys(self):
        keys = []
        for key, _flag, action in self.options:
            if key in INPUT_FILE_OPTIONS:
                continue
            if action.type is Path or key in FOLDER_OPTIONS:
                keys.append(key)
        for key, action in self.positionals:
            if action.type is Path or key in FOLDER_OPTIONS:
                keys.append(key)
        return keys

    def validate(self, arguments):
        if not isinstance(arguments, dict):
            raise ToolError("arguments must be an object")
        for key in arguments:
            if key not in self.schema_properties:
                raise ToolError("Unknown argument: %s" % key)
        for key in self.required:
            if key not in arguments:
                raise ToolError("Missing argument: %s" % key)
        for key, value in arguments.items():
            _check(key, value, self.schema_properties[key])

    def argv(self, arguments):
        argv = ["game", self.operation]
        for key, flag, action in self.options:
            if key not in arguments:
                continue
            value = arguments[key]
            if isinstance(action, argparse._StoreTrueAction):
                if value:
                    argv.append(flag)
            elif self.schema_properties[key]["type"] == "array":
                if isinstance(action, argparse._AppendAction):
                    argv.extend("%s=%s" % (flag, item) for item in value)
                elif value:
                    argv.extend([flag, *[str(item) for item in value]])
            else:
                argv.append("%s=%s" % (flag, _text(value)))
        argv.extend(self.forced)
        values = []
        for key, _action in self.positionals:
            if key in arguments:
                value = arguments[key]
                values.extend(_text(item) for item in value) if isinstance(value, list) else values.append(_text(value))
        if values:
            argv.append("--")
            argv.extend(values)
        return argv


def _text(value):
    return str(value)


def _check(key, value, prop):
    kind = prop["type"]
    if kind == "boolean":
        ok = isinstance(value, bool)
    elif kind == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif kind == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif kind == "array":
        if not isinstance(value, list):
            raise ToolError("Argument %s must be an array" % key)
        for item in value:
            _check(key, item, prop["items"])
        return
    else:
        ok = isinstance(value, str) and "\0" not in value
    if not ok:
        raise ToolError("Argument %s must be of type %s" % (key, kind))
    if "enum" in prop and value not in prop["enum"]:
        raise ToolError("Argument %s must be one of %s" % (key, ", ".join(map(str, prop["enum"]))))


def build_tools():
    from said.cli import build_parser

    operations = _subparsers(_subparsers(build_parser(include_private=False))["game"])
    tools = {}
    for name in ALLOWED_OPERATIONS:
        tool = Tool(name, operations[name])
        tools[tool.name] = tool
    return tools


@contextlib.contextmanager
def _auto_install_off():
    previous = os.environ.get(NO_AUTO_INSTALL)
    os.environ[NO_AUTO_INSTALL] = "1"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(NO_AUTO_INSTALL, None)
        else:
            os.environ[NO_AUTO_INSTALL] = previous


def _error_document(message, kind="input"):
    return {"ok": False, "error": {"kind": kind, "message": message}}


def _compact(document):
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


def _result(document, failed):
    return {"content": [{"type": "text", "text": _compact(document)}], "isError": failed}


def _inside(path, roots):
    try:
        resolved = Path(path).resolve()
    except (OSError, ValueError):
        return False
    return any(resolved == root or root in resolved.parents for root in roots)


def _pinned(tool, arguments, roots):
    for key in tool.path_keys():
        if key not in arguments:
            continue
        values = arguments[key] if isinstance(arguments[key], list) else [arguments[key]]
        for value in values:
            if not _inside(value, roots):
                return "Path argument %s is outside the folders this server is pinned to" % key
    return None


def _narrowing_hint(tool):
    names = [key for key in NARROWING if key in tool.schema_properties]
    return (" Narrow the request with " + ", ".join(names) + ".") if names else " Narrow the request."


class RegisteredTool:
    def __init__(self, registry, capability):
        self.registry = registry
        self.capability = capability
        self.name = "said_" + capability.id

    def listing(self):
        info = self.capability.description
        return {"name": self.name, "inputSchema": info["inputSchema"],
                "description": " · ".join([info["title"], info["edition"], info["version"], info["ui"]["description"]]),
                "annotations": {"readOnlyHint": True, "openWorldHint": False}}

    def validate(self, arguments):
        try:
            self.capability.arguments(arguments)
        except ValueError as exc:
            raise ToolError("Invalid capability arguments") from exc


def call_tool(tool, arguments, roots=()):
    """Run one tool in this process and return the MCP tool result."""
    if isinstance(tool, RegisteredTool):
        try:
            report = tool.registry.run(tool.capability.id, arguments)
        except ValueError as exc:
            return _result(_error_document(str(exc)), True)
        if len(_compact(report)) > MAX_RESULT_CHARS:
            return _result(_error_document("Result too large. Narrow the filter."), True)
        return _result(report, False)
    if roots:
        refusal = _pinned(tool, arguments, roots)
        if refusal:
            return _result(_error_document(refusal), True)
    from said import cli

    out, err = io.StringIO(), io.StringIO()
    code = 1
    failure = None
    with _auto_install_off(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(tool.argv(arguments))
        except SystemExit as exit_request:
            failure = "The command was refused: " + (err.getvalue().strip().splitlines() or [str(exit_request.code)])[-1]
        except Exception as exc:  # a crash must never end the server
            failure = "%s: %s" % (type(exc).__name__, exc)
    if failure is not None:
        return _result(_error_document(failure, "internal"), True)
    try:
        document = json.loads(out.getvalue())
    except ValueError:
        return _result(_error_document("The command printed output that is not a JSON document", "internal"), True)
    text = _compact(document)
    if len(text) > MAX_RESULT_CHARS:
        message = "Result too large (%d characters, limit %d)." % (len(text), MAX_RESULT_CHARS) + _narrowing_hint(tool)
        return _result(_error_document(message), True)
    return {"content": [{"type": "text", "text": text}], "isError": bool(code)}


def _reply(ident, result=None, error=None):
    message = {"jsonrpc": "2.0", "id": ident}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return message


def _fail(ident, code, message):
    return _reply(ident, error={"code": code, "message": message})


def handle(message, tools, roots=()):
    """Return the reply for one parsed message, or None when none is due."""
    if isinstance(message, list):
        return _fail(None, -32600, "Batches are not supported")
    if not isinstance(message, dict):
        return _fail(None, -32600, "Invalid request")
    has_id = "id" in message
    ident = message.get("id")
    method = message.get("method")
    if not isinstance(method, str):
        return _fail(ident, -32600, "Invalid request") if has_id and "result" not in message and "error" not in message else None
    if not has_id:
        return None
    if isinstance(ident, bool) or not isinstance(ident, (str, int)):
        return _fail(None, -32600, "Invalid request id")
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _fail(ident, -32602, "params must be an object")
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _reply(ident, {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1],
                              "capabilities": {"tools": {}},
                              "serverInfo": {"name": "said", "version": __version__ or "0"},
                              "instructions": INSTRUCTIONS})
    if method == "ping":
        return _reply(ident, {})
    if method == "tools/list":
        return _reply(ident, {"tools": [tool.listing() for tool in tools.values()]})
    if method == "tools/call":
        name = params.get("name")
        tool = tools.get(name) if isinstance(name, str) else None
        if tool is None:
            return _fail(ident, -32602, "Unknown tool: %s" % (name,))
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        try:
            tool.validate(arguments)
        except ToolError as exc:
            return _fail(ident, -32602, str(exc))
        return _reply(ident, call_tool(tool, arguments, roots))
    return _fail(ident, -32601, "Method not found: %s" % method)


def serve(stdin, stdout, roots=(), *, registry=None):
    """Serve newline-delimited JSON-RPC until the input ends. Returns the exit code."""
    tools = build_tools()
    if registry:
        for cap in registry.tools.values():
            tool = RegisteredTool(registry, cap)
            if tool.name in tools:
                raise ValueError("Duplicate tool")
            tools[tool.name] = tool
    pinned = tuple(Path(root).resolve() for root in roots)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = _fail(None, -32700, "Parse error")
        else:
            try:
                reply = handle(message, tools, pinned)
            except Exception as exc:
                ident = message.get("id") if isinstance(message, dict) else None
                reply = _fail(ident if isinstance(ident, (str, int)) else None, -32603, "Internal error: %s" % type(exc).__name__)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=True, separators=(",", ":")) + "\n")
            stdout.flush()
    return 0


def serve_stdio(roots=(), *, registry=None):
    """Serve on the process streams; fd 1 is moved to stderr so that nothing else can reach the protocol stream."""
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace", newline="\n")
    sys.stdout.flush()
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    stdout = os.fdopen(protocol_fd, "w", encoding="utf-8", newline="\n")
    try:
        return serve(stdin, stdout, roots, registry=registry)
    finally:
        with contextlib.suppress(OSError):
            stdout.flush()
