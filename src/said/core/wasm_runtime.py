"""SAID binary ABI. Only a fixed, trusted worker sees the module and one byte string."""
import base64
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
from threading import Event, Thread
from time import monotonic

from .capabilities import check, fields, label, name, read, read_bytes, local_path

RIGHT = "binary.transform"
LIMIT = 8 * 1024 * 1024
MODULE_LIMIT = 512 * 1024


def _system_node():
    """Only trust the machine-wide 64-bit installation, never PATH or user overrides."""
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion",
                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                root, kind = winreg.QueryValueEx(key, "ProgramFilesDir")
            if kind == winreg.REG_SZ:
                programs = Path(root)
                if programs.is_absolute() and re.fullmatch(r"[A-Za-z]:", programs.drive):
                    return programs / "nodejs" / "node.exe"
        except OSError:
            pass
    return Path()  # Directory sentinel fails the existing is_file() availability checks.


NODE = _system_node()

# Guest bytes never become source, paths or arguments. No WASI, host functions or import object.
_WORKER = r"""
"use strict";
const fs = require("node:fs");
const fail = code => process.exit(code);
if (!process.permission || ["fs.read","fs.write","child","worker","wasi","addons"].some(
      permission=>process.permission.has(permission))) fail(10);
function read(n){
  const b=Buffer.allocUnsafe(n);
  for(let i=0;i<n;){
    const got=fs.readSync(0,b,i,n-i,null);
    if(!got) fail(11);
    i+=got;
  }
  return b;
}
function write(b){
  for(let i=0;i<b.length;){
    const n=fs.writeSync(1,b,i,b.length-i);
    if(!n) fail(13);
    i+=n;
  }
}
const size=read(4).readUInt32LE();
if(size>524288) fail(11);
const code=read(size);
try {
  const mod=new WebAssembly.Module(code);
  if(WebAssembly.Module.imports(mod).length) fail(11);
  const api=WebAssembly.Module.exports(mod);
  if(api.length!==2 || !api.some(x=>x.kind==="memory" && x.name==="memory") ||
     !api.some(x=>x.kind==="function" && x.name==="said_run")) fail(11);
  const {memory,said_run}=new WebAssembly.Instance(mod).exports;
  const bytes=new Uint8Array(memory.buffer);
  if(bytes.length!==33554432 || said_run.length!==5) fail(11);
  const header=Buffer.alloc(4);
  for(;;){
    const message=read(8), op=message.readUInt32LE(), length=message.readUInt32LE(4);
    if(length>8388608) fail(11);
    const streaming=(op & 1024)!==0;
    bytes.fill(0,8388608);
    bytes.set(read(length),8388608);
    const n=said_run(op & 1023,8388608,length,16777216,8388608);
    if(!Number.isInteger(n) || n<0 || (!streaming && !n)) fail(12);
    if(n>8388608 || memory.buffer.byteLength!==33554432) fail(13);
    header.writeUInt32LE(n);
    write(header);
    write(Buffer.from(memory.buffer,16777216,n));
    if(!streaming || (op & 512)) break;
  }
} catch(e) {fail(e instanceof WebAssembly.RuntimeError ? 14 : 11);}
"""


def _validate_layout(data):
    """Check policy before handing untrusted bytes to V8's independent validator."""
    check(data[:8] == b"\0asm\1\0\0\0", "wasm_invalid")
    offset = 8
    sections = {}

    def unsigned():
        nonlocal offset
        value = 0
        for shift in range(0, 35, 7):
            check(offset < len(data), "wasm_invalid")
            byte = data[offset]
            offset += 1
            value |= (byte & 127) << shift
            if byte < 128:
                check(value <= 0xffffffff, "wasm_invalid")
                return value
        raise ValueError("wasm_invalid")

    while offset < len(data):
        kind = data[offset]
        offset += 1
        length = unsigned()
        end = offset + length
        check(end <= len(data) and (not kind or kind not in sections), "wasm_invalid")
        check(kind not in (2, 8), "wasm_import_or_start")
        if kind:
            sections[kind] = (offset, end)
        offset = end
    check(5 in sections, "wasm_memory")
    offset, end = sections[5]
    check([unsigned() for _ in range(4)] == [1, 1, 512, 512] and offset == end, "wasm_memory")
    # Only ordinary numeric signatures are allowed. With no imports function indices
    # refer directly to the function section. Require five i32 parameters and one i32.
    check({1, 3, 7} <= sections.keys(), "wasm_invalid")
    offset, end = sections[1]
    matches = set()
    for i in range(unsigned()):
        check(offset < end and data[offset] == 0x60, "wasm_invalid")
        offset += 1
        parts = []
        for _ in range(2):
            size = unsigned()
            check(offset + size <= end and all(0x7c <= b <= 0x7f for b in data[offset:offset+size]), "wasm_invalid")
            parts.append(data[offset:offset+size])
            offset += size
        if parts == [b"\x7f"*5, b"\x7f"]:
            matches.add(i)
    check(offset == end, "wasm_invalid")
    offset, end = sections[7]
    check(unsigned() == 2, "wasm_invalid")
    exports = {}
    for _ in range(2):
        size = unsigned()
        check(offset + size < end, "wasm_invalid")
        key = data[offset:offset+size]
        offset += size
        kind = data[offset]
        offset += 1
        exports[key] = (kind, unsigned())
    check(offset == end and exports.get(b"memory") == (2, 0) and exports.get(b"said_run", (-1,))[0] == 0, "wasm_invalid")
    offset, end = sections[3]
    index = exports[b"said_run"][1]
    check(index < unsigned() <= 16384, "wasm_invalid")
    for _ in range(index):
        unsigned()
    check(unsigned() in matches and offset <= end, "wasm_invalid")


def _confine(process):
    """Bind the Windows child before sending any bytes. Failure is a hard stop."""
    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                    ("min_ws", c.c_size_t), ("max_ws", c.c_size_t), ("active", w.DWORD),
                    ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class Extended(c.Structure):
        _fields_ = [("basic", Basic), ("io", c.c_uint64*6), ("memory", c.c_size_t),
                    ("job_memory", c.c_size_t), ("peak", c.c_size_t), ("job_peak", c.c_size_t)]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    check(job, "wasm_isolation")
    limits = Extended()
    limits.basic.flags = 0x2000 | 0x100 | 0x8  # kill on close, process memory, active process limit
    limits.basic.active = 1
    limits.memory = 256 * 1024 * 1024
    if not (kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, int(process._handle))):
        kernel.CloseHandle(job)
        raise ValueError("wasm_isolation")
    return lambda: kernel.CloseHandle(job)


BLOCK = 4 * 1024 * 1024
STREAM = "said.wasm.stream.v1"


def identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _read_locked(path):
    """No concurrent writers or renames while processing a local Windows file."""
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt

    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN
    handle = create(str(path), 0x80000000, 1, None, 3, 0x08000000, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


class Archive:
    """Bind the physical file without loading its contents during discovery."""
    def __init__(self, path, roots):
        self.path = local_path(path, roots)
        self.token = identity(self.path.stat())
        self.size = self.token[2]
        check(0 < self.size <= 1 << 40, "wasm_source_size")

    def verify(self, handle):
        # Windows path stat and handle stat can expose different ctime semantics.
        check(identity(os.fstat(handle.fileno()))[:4] == self.token[:4]
              and identity(self.path.stat()) == self.token,
              "wasm_source_changed")

    def frames(self, op, digest):
        try:
            check(local_path(self.path, ()) == self.path and identity(self.path.stat()) == self.token,
                  "wasm_source_changed")
            with _read_locked(self.path) as handle:
                self.verify(handle)
                for pos in range(0, self.size, BLOCK):
                    count = min(self.size - pos, BLOCK)
                    chunk = handle.read(count)
                    check(len(chunk) == count, "wasm_source_changed")
                    digest.update(chunk)
                    flags = 1024 | (256 if not pos else 0) | (512 if pos+count == self.size else 0)
                    yield op | flags, chunk
                self.verify(handle)
        except OSError as exc:
            raise ValueError("wasm_source_changed") from exc


def _exchange(child, module, frames, accept):
    child.stdin.write(struct.pack("<I", len(module)))
    child.stdin.write(module)
    for code, chunk in frames:
        child.stdin.write(struct.pack("<II", code, len(chunk)))
        child.stdin.write(chunk)
        child.stdin.flush()
        header = child.stdout.read(4)
        if len(header) != 4:
            return False
        length, = struct.unpack("<I", header)
        check(length <= LIMIT, "wasm_output")
        result = child.stdout.read(length)
        if len(result) != length:
            return False
        accept(result, len(chunk))
    return True


def transform(module, source, op, progress, *, sink=None):
    check(os.name == "nt" and NODE.is_file(), "wasm_runtime")
    _validate_layout(module)
    streaming = isinstance(source, Archive)
    total = source.size if streaming else 2
    done = 0
    written = 0
    digest = hashlib.sha256()
    output_hash = hashlib.sha256()
    output = bytearray()
    started = monotonic()
    deadline = started + (10 if streaming else 5)
    progress(0, total)

    def accept(data, count):
        nonlocal written, done, deadline
        written += len(data)
        if sink is None:
            check(written <= LIMIT, "wasm_use_file")
            output.extend(data)
        else:
            check(written <= total * 2 + LIMIT, "wasm_output")
            check(sink.write(data) == len(data), "wasm_output_write")
        output_hash.update(data)
        if streaming:
            done += count
            deadline = monotonic() + 10
            progress(min(done, total - 1), total)

    command = [str(NODE), "--permission", "--max-old-space-size=64", "--wasm-max-mem-pages=512",
               "--wasm-max-table-size=1024", "--wasm-num-compilation-tasks=1", "--no-wasm-tier-up",
               "--wasm-max-code-space-size-mb=32", "-e", _WORKER]
    stop = Event()
    failure = []
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd=NODE.parent, env={"SystemRoot": os.environ["SystemRoot"]},
                          creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True) as child:
        release = None
        watcher = None
        try:
            release = _confine(child)
            if not streaming:
                done = 1
                progress(done, total)

            def watch():
                while not stop.wait(.05):
                    try:
                        check(monotonic() < deadline and monotonic() - started < 3600, "wasm_timeout")
                        progress(done, total)
                    except Exception as exc:
                        failure.append(exc)
                        child.kill()
                        return

            watcher = Thread(target=watch, daemon=True)
            watcher.start()
            frames = source.frames(op, digest) if streaming else iter([(op, source)])
            try:
                complete = _exchange(child, module, frames, accept)
            except (BrokenPipeError, OSError) as exc:
                if isinstance(exc, OSError) and not isinstance(exc, BrokenPipeError) and not failure:
                    raise
                complete = False
            finally:
                if streaming:
                    frames.close()
            child.wait()
        finally:
            stop.set()
            if watcher and watcher.ident is not None:
                watcher.join()
            if child.poll() is None:
                child.kill()
            if release:
                release()
    if failure:
        raise failure[0]
    errors = {10: "wasm_isolation", 11: "wasm_invalid", 12: "wasm_rejected",
              13: "wasm_output", 14: "wasm_trap"}
    check(child.returncode == 0, errors.get(child.returncode, "wasm_runtime"))
    check(complete and written > 0, "wasm_output")
    progress(total, total)
    if not streaming:
        return bytes(output)
    result = {"bytes":written, "sha256":output_hash.hexdigest(), "input_sha256":digest.hexdigest()}
    if sink is None:
        result["base64"] = base64.b64encode(output).decode("ascii")
    return result


class WasmTool:
    def __init__(self, spec, digest, module, source):
        self.module = module
        self.source = source
        self.id = spec["id"]
        self.operations = spec["operations"]
        self.description = {key:spec[key] for key in ("id", "version", "title", "edition", "rights", "ui")}
        self.streaming = isinstance(source, Archive)
        self.description.update(module_sha256=digest, runtime="wasm-v1")
        if self.streaming:
            self.timeout = 3600
            self.description.update(input_bytes=source.size, block_bytes=BLOCK, runtime="wasm-stream-v1")
        else:
            self.description.update(input_sha256=hashlib.sha256(source).hexdigest(), input_bytes=len(source))
        self.description["inputSchema"] = {
            "type":"object", "additionalProperties":False, "required":["operation"],
            "properties":{"operation":{"type":"string", "title":"Operation", "enum":self.operations}}}
        self.description["outputSchema"] = {
            "type":"object", "required":["bytes","sha256","base64"],
            "properties":{"bytes":{"type":"integer"},"sha256":{"type":"string"},
                          "base64":{"type":"string","contentEncoding":"base64"}}}

        if self.streaming:
            self.description["outputSchema"]["properties"]["input_sha256"] = {"type":"string"}

    def arguments(self, provided):
        check(type(provided) is dict and set(provided)=={"operation"} and
              provided["operation"] in self.operations, "invalid_inputs")
        return self.operations.index(provided["operation"])

    def execute(self, tables, params, progress, *, sink=None):
        raw = transform(self.module, self.source, params, progress, sink=sink)
        if self.streaming:
            return raw
        return {"bytes": len(raw), "sha256":hashlib.sha256(raw).hexdigest(),
                "base64":base64.b64encode(raw).decode("ascii")}


def validate_manifest(spec):
    fields(spec, "schema id version title edition rights ui operations")
    check(spec["schema"] in ("said.wasm.v1", STREAM) and not name(spec["id"]).startswith("core_"))
    check(spec["rights"]==[RIGHT], "unsupported_rights")
    check(isinstance(spec["version"], str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",spec["version"]))
    fields(spec["ui"], "label description")
    for value in (spec["title"],spec["edition"],*spec["ui"].values()):
        label(value)
    ops = spec["operations"]
    check(isinstance(ops,list) and 1 <= len(ops) <= 12 and len({name(key) for key in ops})==len(ops))


def bind_input(spec, digest, module, input_path, roots=()):
    source = Archive(input_path, roots) if spec["schema"] == STREAM else read_bytes(input_path, LIMIT, roots)
    tool = WasmTool(spec, digest, module, source)
    tool.description["input_name"] = Path(input_path).name
    return tool


def register(registry, binding, approvals, grants, roots):
    manifest, binary, input_path = binding
    spec = read(manifest, 65536, roots)
    validate_manifest(spec)
    reason = next((key for key, value in registry.target.items() if spec[key]!=value),None)
    if not reason and RIGHT not in grants:
        reason = "wasm_denied"
    if not reason:
        module = read_bytes(binary, MODULE_LIMIT, roots)
        digest = hashlib.sha256(module).hexdigest()
        if not any(digest == allowed.lower() for allowed in approvals):
            reason = "wasm_approval"
    if not reason and (os.name != "nt" or not NODE.is_file()):
        reason = "wasm_runtime"
    if reason:
        registry.reasons.add(reason)
        registry.blocked += 1
        return
    check(spec["id"] not in registry.tools,"duplicate_id")
    registry.tools[spec["id"]] = bind_input(spec, digest, module, input_path, roots)
