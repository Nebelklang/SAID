"""Run a pinned Parakeet TDT checkpoint in an offline, optional NeMo environment."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from ..core.provenance import hash_file, hash_json
from ..core.model_setup import PARAKEET_SHA

LANGUAGES = frozenset("bg hr cs da nl en et fi fr de el hu it lv lt mt pl pt ro sk sl es sv ru uk".split())


def available():
    from importlib.util import find_spec
    python = os.environ.get("SAID_PARAKEET_PYTHON")
    return (Path(python).is_absolute() and Path(python).is_file()) if python else find_spec("nemo") is not None


class WorkerUnavailable(RuntimeError):
    """The isolated local recognizer did not return a usable response."""


class LocalEngine:
    def __init__(self, path, threads):
        self.path = Path(path).resolve(strict=True)
        self.python = Path(os.environ.get("SAID_PARAKEET_PYTHON") or sys.executable).absolute()
        self.worker = Path(__file__).with_name("nemo_worker.py")
        self.threads = min(32,max(1,int(threads)))
        self.identity = hash_json(["nemo-v3-1", PARAKEET_SHA, hash_file(self.worker),
                                   hash_file(self.python.resolve(strict=True)), self.threads])
        self.failed = False
        self.process = None
        self.lock = threading.RLock()
        self.depth = 0
        self.idle = None

    @contextmanager
    def resident(self, *, keep_warm=False):
        with self.lock:
            if self.idle:
                self.idle.cancel()
                self.idle = None
            self.depth += 1
            success = False
            try:
                yield self
                success = True
            finally:
                self.depth -= 1
                if not self.depth and self.process is not None:
                    if keep_warm and success:
                        self.idle = threading.Timer(90, self._expire)
                        self.idle.daemon = True
                        self.idle.start()
                    else:
                        self.close()

    def _expire(self):
        with self.lock:
            if self.idle is threading.current_thread() and not self.depth:
                self.idle = None
                self.close()

    def close(self):
        if self.process is not None:
            proc,self.process = self.process,None
            proc.stdin.close()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def decode(self, pcm):
        if not 0 < len(pcm) <= 300*32000 or len(pcm)%2:
            raise ValueError("Invalid audio window")
        with self.resident():
            if self.failed:
                raise WorkerUnavailable("Local Parakeet worker failed")
            if self.process is None:
                try:
                    self.process = subprocess.Popen(
                    [str(self.python),"-I","-B",str(self.worker),str(self.path),PARAKEET_SHA,str(self.threads)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                except OSError as exc:
                    self.failed = True
                    raise WorkerUnavailable("Local Parakeet worker could not start") from exc
            proc = self.process
            timer = threading.Timer(300,proc.kill)
            timer.start()
            try:
                proc.stdin.write(base64.b64encode(pcm)+b"\n")
                proc.stdin.flush()
                result = json.loads(proc.stdout.readline(2**20))
                return SimpleNamespace(text=result["text"],words=[SimpleNamespace(**w) for w in result["words"]])
            except (OSError,ValueError,TypeError,KeyError) as exc:
                self.failed = True
                self.close()
                raise WorkerUnavailable("Local Parakeet worker failed") from exc
            finally:
                timer.cancel()
