"""Model settings service. The browser never supplies executables or paths."""
from said._display_copy import messages as _said_display_copy
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..core import diagnostics
from ..core.jobs import project_lock
from ..core.packs import store_path
from . import model_benchmark as profiles
from . import runtime_tune as tune


def _failure_code(exc):
    # The runner can include local paths or sample text in a traceback.
    # Return only a known, exact final line. Never expose the traceback.
    if isinstance(exc, subprocess.CalledProcessError) and isinstance(exc.stderr, bytes):
        tail = exc.stderr[-512:].rstrip().splitlines()
        if tail:
            return {b"ValueError: no quiet window":"cpu_busy",
                    b"ValueError: busy":"busy",
                    b"ValueError: no output reserve":"space",
                    b"ValueError: measurement component changed":"changed",
                    b"ValueError: changed settings":"changed"}.get(tail[-1], "measurement")
    return "measurement"


class Host:
    def __init__(self, *, cpu_only=False):
        self.config_key = "SAID_CPU_BENCHMARK_CONFIG" if cpu_only else "SAID_BENCHMARK_CONFIG"
        self.runner = None
        self.models = ()
        self.minimum_vram = {}
        self.balance = False
        self._checked_scripts = {}
        self.outdated = False
        path = os.environ.get("SAID_BENCHMARK_RUNNER")
        if path and Path(path).is_absolute():
            self.runner = Path(path)
            config = self._configuration()
            if config:
                self.models = tuple(config["models"])
                self.minimum_vram = config.get("minimum_vram", {})
                self.balance = b"SAID_BALANCE_V1 = True" in self.runner.read_bytes()

    def _matching_scripts(self, raw):
        from ..core.provenance import file_generation
        # The adapter verifies its entire manifest again immediately before execution.
        for filename, expected in json.loads(raw).get("files", {}).items():
            path = Path(filename)
            if path.suffix.casefold() != ".py":
                continue
            stat = path.stat()
            if stat.st_size > 2**20:
                return False
            stamp = (file_generation(path, stat), expected)
            if self._checked_scripts.get(path) == stamp:
                continue
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                return False
            self._checked_scripts[path] = stamp
        return True

    def verified(self):
        return bool(self._configuration())

    def _configuration(self):
        try:
            config = Path(os.environ.get(self.config_key, ""))
            pinned = (self.runner is not None and config.is_absolute() and config.stat().st_size <= 65536
                    and hashlib.sha256(raw := config.read_bytes()).hexdigest() == os.environ.get(self.config_key + "_SHA256")
                    and self.runner.stat().st_size <= 262144
                    and hashlib.sha256(self.runner.read_bytes()).hexdigest() == os.environ.get("SAID_BENCHMARK_SHA256"))
            self.outdated = bool(pinned and not self._matching_scripts(raw))
            if pinned and not self.outdated:
                parsed = json.loads(raw)
                if (isinstance(parsed.get("models"), list)
                        and all(isinstance(name, str) for name in parsed["models"])
                        and isinstance(parsed.get("minimum_vram", {}), dict)
                        and all(type(n) is int and n >= 0 for n in parsed.get("minimum_vram", {}).values())):
                    return parsed
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            pass
        return None

    def measure(self, model, root, key, options, *, balance=False, model_sha256=None):
        if model not in self.models or not self.verified():
            raise ValueError("adapter unavailable")
        paths = root if model == "drama3" else [root]
        request = {"model": model, "paths": list(map(str, paths)), "key": key, "options": options}
        if model_sha256 is not None:
            if not self.balance or model != "drama3":
                raise ValueError("variant unavailable")
            request["model_sha256"] = model_sha256
        if balance:
            if not self.balance or model != "drama3":
                raise ValueError("balance unavailable")
            request["balance"] = True
        result = subprocess.run([sys.executable, "-I", "-B", str(self.runner)],
                                input=json.dumps(request).encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=True, shell=False,
                                env={**os.environ, "SAID_BENCHMARK_CONFIG": os.environ[self.config_key],
                                     "SAID_BENCHMARK_CONFIG_SHA256": os.environ[self.config_key + "_SHA256"]})
        return json.loads(result.stdout)


class Benchmarks:
    def __init__(self, setup, host=None):
        self.setup = setup
        self.host = host or Host()
        self.cpu_host = Host(cpu_only=True) if host is None and os.environ.get("SAID_CPU_BENCHMARK_CONFIG") else None
        self.lock = threading.RLock()
        self.running = None
        self.started = None
        self.balancing = False
        self.failed = set()
        self.failures = {}
        self.retained = set()
        self.hw = None

    def inputs(self, model):
        from ..core.model_setup import _local_path, _parakeet_path, _supported_asr_directory
        if model == "drama3":
            candidate = self.setup.benchmark_target()
            if candidate:
                provider = self.setup.provider or self.setup.base_provider
                if provider is not None:
                    return provider.benchmark_inputs(candidate[0])
                return None
            if self.setup.drama_install.get("state") in {"check_failed", "check_stale", "check_missing", "check_size", "check_mismatch"}:
                return None
            if self.setup.provider:
                return self.setup.provider.preview_inputs()
        elif model == "parakeet":
            return _parakeet_path(self.setup.settings["parakeet"])
        elif model == "asr":
            return _supported_asr_directory(self.setup.settings["asr"])
        else:
            location = self.setup.texture_paths[model]["existing"]
            if location:
                return Path(_local_path(location))
        return None

    def inspect(self, model, hw, *, profile_only=False):
        if model not in profiles.DEFAULT:
            return None, _said_display_copy['runtime_tune.service.message_2']
        host = self._host_for(model)
        if not profile_only and (model not in host.models or not host.verified()):
            if getattr(host, "outdated", False):
                return None, _said_display_copy['runtime_tune.service.message_8']
            return None, _said_display_copy['runtime_tune.service.message_3']
        reserve = getattr(host, "minimum_vram", {}).get(model, 0)
        if not profile_only and hw.gpu_mib < reserve:
            return None, f"{_said_display_copy['runtime_tune.service.message_4']}{reserve}{_said_display_copy['runtime_tune.service.message_5']}"
        options = profiles.candidates(model, hw)
        if not options:
            return None, _said_display_copy['runtime_tune.service.message_6']
        try:
            if not profile_only and model == "drama3" and self.setup.benchmark_target() and not getattr(self.host, "balance", False):
                return None, _said_display_copy['runtime_tune.service.message_9']
            root = self.inputs(model)
            if root:
                return (root, profiles.identity(model, root, hw), options), ""
        except (OSError, RuntimeError, ImportError, ValueError, TypeError, AttributeError):
            pass
        return None, _said_display_copy['runtime_tune.service.message_1']

    def _host_for(self, model):
        # A broken CPU manifest must not silently switch to another measurement recipe.
        if self.cpu_host and model in ("pp-ocrv6", "asr", "parakeet"):
            return self.cpu_host
        return self.host

    def status(self, model="drama3", action=None):
        with self.setup.lock, self.lock:
            self.setup._sync_settings()
            labels = {"drama3": "Drama 3 Q4", "parakeet": "Parakeet v3 · CPU", "asr": "Faster Whisper · CPU"}
            candidate = self.setup.benchmark_target()
            if candidate:
                labels["drama3"] = f"Drama 3 · {candidate[2].upper()} · {candidate[1][:10]}"
            labels.update({x["id"]: x["name"] for x in self.setup.textures})
            if not isinstance(model, str) or model not in labels:
                raise ValueError("invalid_model")
            balance = model == "drama3" and bool(getattr(self.host, "balance", False))
            if action == "balance" and not balance:
                raise ValueError("balance unavailable")
            if action is not None and (self.setup.read_only or action not in ("start", "balance", "disable", "enable")):
                raise ValueError("invalid_action")
            if self.hw is None or action or not self.running:
                self.hw = tune.detect(require_single_gpu=True)
            hw = self.hw
            models = []
            for name, label in labels.items():
                target, why = self.inspect(name, hw)
                models.append({"id": name, "label": label, "available": bool(target), "reason": why})
                if model == name:
                    selected, reason = target, why
            saved = None
            profile_target = selected or self.inspect(model, hw, profile_only=True)[0]
            if profile_target:
                _root, key, options = profile_target
                saved = profiles.load(model, key, options)
            if action:
                if action == "disable" and saved:
                    selected = profile_target
                if not selected or self.running or self.setup.installing is not None:
                    raise ValueError("benchmark_unavailable")
                if action in ("start", "balance"):
                    self.running = model
                    self.started = time.monotonic()
                    self.balancing = action == "balance"
                    self.failed.discard(model)
                    self.failures.pop(model, None)
                    self.retained.discard(model)
                    try:
                        threading.Thread(target=self.measure, args=(model, selected, self.balancing, candidate[1] if candidate and model == "drama3" else None), daemon=True).start()
                    except RuntimeError:
                        self.running = None
                        raise
                else:
                    if not saved or (action == "enable" and not saved[1]["improved"]):
                        raise ValueError("no_verified_gain")
                    with project_lock(policy_root(), "benchmark", write_status=False):
                        profiles.save(model, key, options, saved[0]["records"], action == "enable")
                    saved = profiles.load(model, key, options)
            state = ("running" if self.running == model else "unavailable" if not selected
                     else "failed" if model in self.failed else "ready" if saved else "idle")
            problem = self.failures.get(model) if state == "failed" else None
            if self.running and self.running != model:
                reason = _said_display_copy['runtime_tune.service.message_7']
            elif state == "failed":
                if problem == "cpu_busy":
                    reason = _said_display_copy['runtime_tune.service.message_10']
                elif problem == "busy":
                    reason = _said_display_copy['runtime_tune.service.message_12']
                elif problem == "space":
                    reason = _said_display_copy['runtime_tune.service.message_14']
                elif problem == "changed":
                    reason = _said_display_copy['runtime_tune.service.message_15']
                else:
                    reason = _said_display_copy['runtime_tune.service.message_16']
            elif model in self.retained and saved:
                reason = _said_display_copy['runtime_tune.service.message_11']
            elif saved and not saved[1]["improved"]:
                reason = _said_display_copy['runtime_tune.service.message_13']
            return {"model": model, "models": models, "running_model": self.running, "failure": problem, "available": bool(selected and self.running in (None, model)),
                        "hardware": {"gpu_name": hw.gpu_name, "gpu_mib": hw.gpu_mib, "ram_mib": hw.ram_mib,
                                      "physical_cores": hw.physical_cores},
                        "state": state, "reason": reason, "candidates": selected[2] if selected else [],
                        "variant_check": model == "drama3" and not self.setup.read_only,
                        "balance_available": bool(balance and selected),
                        "balancing": self.balancing and state == "running",
                        "elapsed": int(time.monotonic() - self.started) if state == "running" else None,
                        "profile": saved[1] if saved else None, "enabled": bool(saved and saved[0]["enabled"])}

    def measure(self, model, selected, balance=False, model_sha256=None):
        root, key, options = selected
        try:
            kind = {"drama3":"drama3_benchmark", "asr":"asr_benchmark", "parakeet":"parakeet_benchmark",
                    "pp-ocrv6":"ocr_benchmark"}.get(model)
            with diagnostics.job(kind) as run, project_lock(policy_root(), "benchmark", write_status=False):
                run.step("measure")
                params = {"balance": True} if balance else {}
                if model_sha256:
                    params["model_sha256"] = model_sha256
                records = self._host_for(model).measure(model, root, key, options, **params)
                if model == "drama3":
                    from ..core.expert_stats import unpack_benchmark
                    records = unpack_benchmark(records,run)
                run.step("validate")
                choice = profiles.select(key, options, records)
                if model_sha256 and choice.get("model_sha256") != model_sha256:
                    raise ValueError("wrong variant")
                if balance != ("cpu_layers" in choice):
                    raise ValueError("missing placement evidence")
                with self.setup.lock:
                    self.setup._sync_settings()
                    current, _ = self.inspect(model, tune.detect(require_single_gpu=True))
                    if current != selected:
                        raise ValueError("changed")
                    run.step("save")
                    previous = profiles.load(model, key, options)
                    if not choice["improved"] and previous and previous[0]["enabled"] and previous[1]["improved"]:
                        with self.lock:
                            self.retained.add(model)
                    else:
                        profiles.save(model, key, options, records, choice["improved"])
        except (OSError, RuntimeError, TypeError, ValueError, KeyError, OverflowError, subprocess.SubprocessError) as exc:
            with self.lock:
                self.failed.add(model)
                self.failures[model] = _failure_code(exc)
        finally:
            with self.lock:
                self.running = None


def policy_root():
    return store_path().parent / "runtime-profiles"
