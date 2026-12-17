"""Local owner actions and graceful shutdown of the WebUI."""
import os
import subprocess
import sqlite3
import sys
import threading
import time

from .project_locations import LibraryChanged


def supervise():
    # Keep console-close deadlines away from the process writing project data.
    if (os.name != "nt" or sys.argv[1:3] != ["ui", "serve"]
            or not sys.stdout or not sys.stdout.isatty() or not sys.orig_argv[1:]):
        return None
    import ctypes
    if not ctypes.windll.kernel32.GetConsoleWindow():
        return None
    child = subprocess.Popen([sys.executable, *sys.orig_argv[1:]],
        env=dict(os.environ, SAID_CONSOLE_OWNER=str(os.getpid())),
        creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for line in child.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        return child.wait()
    except KeyboardInterrupt:
        # The detached worker observes parent exit even on a window close.
        return 130


def watch_console(stop):
    pid = os.environ.pop("SAID_CONSOLE_OWNER", "")
    if os.name != "nt" or not pid.isdecimal():
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.OpenProcess(0x100000, False, int(pid)))
    def wait():
        if handle:
            try:
                kernel.WaitForSingleObject(handle, 0xffffffff)
            finally:
                kernel.CloseHandle(handle)
        stop()
    threading.Thread(target=wait, daemon=True).start()


class CheckpointFailed(ValueError):
    pass


class Lifecycle:
    def __init__(self, server, setup):
        self.server = server
        self.setup = setup
        self.lock = threading.Condition()
        self.pending = 0
        self.closing = False
        self.update_lock = threading.Lock()
        self.offer = None
        self.media = None
        self.font_offers = {}
        self.backup_offer = None
        self.prepared = None
        self.switch_ticket = None

    def enter(self):
        with self.lock:
            if self.closing:
                return False
            self.pending += 1
            return True

    def leave(self):
        with self.lock:
            self.pending -= 1
            self.lock.notify_all()

    def drain(self):
        with self.lock:
            self.closing = True
            self.lock.wait_for(lambda: not self.pending)
        self.setup.close_downloads()
        if self.media:
            self.media.close()
        studio = getattr(self.server, "sound_studio", None)
        if studio is not None:
            with studio.busy:
                pass
        while self.setup.benchmarks.running:
            time.sleep(.2)

    def switch(self, target, budget=None, *, deferred=False):
        # The current lifecycle POST owns one pending slot. Keep it open until
        # the checkpoint succeeds so a full disk leaves the current UI usable.
        with self.lock:
            if self.closing:
                raise RuntimeError("closing")
            self.closing = True
            self.lock.wait_for(lambda: self.pending <= 1)
        try:
            batch = getattr(self.server,"dialogue_batch",None)
            if batch and batch.worker and batch.worker.is_alive():
                raise CheckpointFailed("Dialogue batch is still running")
            projects = getattr(self.server,"browser_projects",None)
            if projects:
                try:
                    projects.locations.checkpoint(budget)
                except (ValueError, sqlite3.Error) as exc:
                    raise CheckpointFailed from exc
            pin = None
            if target != "rollback":
                from . import updates
                if not self.prepared or self.prepared[1] != target:
                    raise ValueError("Missing update candidate")
                pin = self.prepared[2]
                try:
                    updates.check_prepared(target, pin)
                except (OSError,ValueError):
                    self.prepared = None
                    raise
        except BaseException:
            with self.lock:
                self.closing = False
            raise
        if deferred:
            self._finish(target, pin, deferred=True)
        else:
            self._finish(target, pin)

    def stop(self):
        with self.lock:
            if self.closing:
                return
            self.closing = True
        self._finish(None)

    def _finish(self, switch, pin=None, *, deferred=False):
        def finish():
            from said.core import diagnostics
            try:
                with diagnostics.job("software_update" if switch else None) as run:
                    if switch:
                        run.step("prepare")
                    self.drain()
                    if switch:
                        from . import updates
                        run.step("publish")
                        if deferred:
                            updates.publish(switch, pin, deferred=True)
                        else:
                            updates.publish(switch, pin)
            except (OSError,ValueError,RuntimeError):
                # The launcher keeps its current version when publishing fails.
                # The diagnostic context has already recorded a safe error code.
                if not switch:
                    raise
            finally:
                self.server.shutdown()
        threading.Thread(target=finish, daemon=True).start()

    def handle(self, handler, data):
        from . import updates
        if handler.server.device or handler.client_address[0] not in ("127.0.0.1", "::1"):
            return handler.json({"error":"local_only"}, 403)
        if data.get("action") in ("offer_font", "install_font"):
            from said.game import print_fonts
            projects = getattr(handler.server, "browser_projects", None)
            if not self.media or not projects or projects.read_only or handler.server.retiring.is_set():
                return handler.json({"error":"local_only"}, 403)
            import secrets
            family = data.get("font")
            offer = data["action"] == "offer_font"
            fields = {"action","font","revision"} if offer else {"action","font","revision","ticket"}
            if (set(data) != fields or data["revision"] != print_fonts.REVISION
                    or not isinstance(family, str) or family not in print_fonts.CATALOG):
                return handler.json({"error":"invalid_action"}, 400)
            if not self.media.online:
                return handler.json({"error":"unavailable"}, 409)
            if offer:
                try:
                    if print_fonts.conflict(family):
                        return handler.json({"conflict":True})
                except OSError:
                    return handler.json({"conflict":True})
                ticket = secrets.token_hex(16)
                with self.lock:
                    self.font_offers[family] = (ticket, time.monotonic()+120)
                return handler.json({"ticket":ticket})
            with self.lock:
                saved = self.font_offers.get(family)
                if not saved or data["ticket"] != saved[0] or time.monotonic() >= saved[1]:
                    return handler.json({"error":"expired"}, 409)
                del self.font_offers[family]
            try:
                self.media.queue_font(family)
            except ValueError:
                return handler.json({"error":"invalid_action"}, 400)
            except RuntimeError:
                return handler.json({"error":"unavailable"}, 409)
            return handler.json({"queued":True})
        from .project_snapshots import AUTO_BYTES, BackupBudget
        if data.get("action") in ("update_settings","set_auto_update"):
            if not self.update_lock.acquire(False):
                return handler.json({"error":"busy"},409)
            try:
                if data["action"]=="set_auto_update":
                    if set(data)!={"action","auto"}:
                        return handler.json({"error":"invalid_action"},400)
                    updates.set_auto(data["auto"])
                elif set(data)!={"action"}:
                    return handler.json({"error":"invalid_action"},400)
                return handler.json({"auto":updates.auto_enabled(),"supported":updates.auto_supported()})
            except (OSError,ValueError):
                return handler.json({"error":"update_failed"},503)
            finally:
                self.update_lock.release()
        deferred = data.get("action") == "prepare_auto"
        staged = deferred or data.get("action") in ("prepare_install", "prepare_rollback")
        confirming = data.get("action") == "confirm_switch"
        if confirming:
            if set(data) != {"action","ticket"} or not isinstance(data["ticket"],str):
                return handler.json({"error":"invalid_action"},400)
            token = data["ticket"]
            data = {"action":"confirm_switch"}
        if staged:
            version = data.get("version")
            data = dict(data, action="install" if deferred else data["action"].removeprefix("prepare_"))
            data.pop("version",None)
        consent = data.get("offline_ticket")
        if "offline_ticket" in data:
            if not isinstance(consent,str) or not consent or "backup_bytes" not in data:
                return handler.json({"error":"invalid_action"},400)
            data = {k:v for k,v in data.items() if k != "offline_ticket"}
        limit = data.get("backup_bytes", AUTO_BYTES)
        if (type(limit) is not int or limit < 0 or limit > 2**53-1 or
                set(data) != {"action"} and (set(data)!={"action","backup_bytes"}
                or data.get("action") not in ("install","rollback"))):
            return handler.json({"error":"invalid_action"}, 400)
        action = data["action"]
        if self.media and action in ("dependencies","media","lava","moss"):
            if action!="dependencies":
                self.media.enqueue(action)
            with self.media.lock:
                status={"dependencies":dict(self.media.states),"offline":not self.media.online,
                        "progress":dict(self.media.progress)}
            return handler.json(status)
        if not self.update_lock.acquire(False):
            return handler.json({"error":"busy"}, 409)
        try:
            if action == "shutdown":
                self.stop()
                return handler.json({"closing":True})
            if confirming:
                saved = self.switch_ticket
                if not saved or token != saved[0] or time.monotonic() >= saved[1]:
                    return handler.json({"error":"expired"},409)
                self.switch_ticket = None
                _,_,target,candidate,limit,plan,deferred = saved
                if target == "rollback":
                    if not updates.can_rollback():
                        return handler.json({"error":"unavailable"},409)
                else:
                    if not updates.enabled() or self.prepared != candidate or self.offer != candidate[0]:
                        return handler.json({"error":"expired"},409)
                    updates.check_prepared(target,candidate[2])
                if deferred and not (updates.auto_supported() and updates.auto_enabled()):
                    return handler.json({"error":"expired"},409)
                plan.check_space()
                if deferred:
                    self.switch(target,BackupBudget.for_switch(limit,plan),deferred=True)
                else:
                    self.switch(target,BackupBudget.for_switch(limit,plan))
                return handler.json({"closing":True})
            if action == "check":
                self.switch_ticket = None
                self.offer = None
                self.offer = updates.check()
                return handler.json({"version":self.offer, "installable":bool(self.offer and updates.enabled())})
            if ((action == "install" and self.offer and updates.enabled())
                    or (action == "rollback" and updates.can_rollback())):
                if deferred and not (updates.auto_supported() and updates.auto_enabled()):
                    return handler.json({"error":"unavailable"},409)
                if staged and action == "install" and version != self.offer:
                    return handler.json({"error":"expired"},409)
                self.switch_ticket = None
                projects = getattr(self.server,"browser_projects",None)
                offered,self.backup_offer = self.backup_offer,None
                if "backup_bytes" in data and offered and offered[:3]==(action,self.offer,limit):
                    plan, ticket, expires = offered[3:]
                    if consent != ticket or time.monotonic() >= expires:
                        return handler.json({"error":"expired"},409)
                elif consent is not None:
                    return handler.json({"error":"expired"},409)
                else:
                    try:
                        plan = projects.locations.backup_plan() if projects else BackupBudget()
                    except (ValueError, sqlite3.Error) as exc:
                        raise CheckpointFailed from exc
                    offline = len(getattr(plan,"excluded",()))
                    if plan.total > AUTO_BYTES or offline:
                        if deferred:
                            return handler.json({"deferred":True})
                        import secrets
                        ticket = secrets.token_hex(24) if offline else None
                        self.backup_offer = (action,self.offer,plan.total,plan,ticket,time.monotonic()+300)
                        answer = {"closing":False,"backup_bytes":plan.total}
                        if offline:
                            answer.update(offline_count=offline,offline_ticket=ticket)
                        return handler.json(answer)
                    limit = AUTO_BYTES
                target = "rollback"
                if action=="install":
                    if self.prepared and self.prepared[0]==self.offer:
                        _,target,pin = self.prepared
                        try:
                            updates.check_prepared(target,pin)
                        except (OSError,ValueError):
                            self.prepared = None
                            raise
                    else:
                        target, pin = updates.prepare(self.offer)
                        self.prepared = (self.offer,target,pin)
                plan.check_space()
                if staged:
                    import secrets
                    ticket = secrets.token_hex(24)
                    self.switch_ticket = (ticket,time.monotonic()+120,target,self.prepared,limit,plan,deferred)
                    return handler.json({"closing":False,"ticket":ticket})
                self.switch(target,BackupBudget.for_switch(limit,plan))
                return handler.json({"closing":True})
            return handler.json({"error":"unavailable"}, 409)
        except CheckpointFailed as exc:
            if isinstance(exc.__cause__, LibraryChanged):
                return handler.json({"error":"backup_library"},409)
            return handler.json({"error":"backup_changed"}, 409)
        except OSError as exc:
            import errno
            if exc.errno==errno.ENOSPC or getattr(exc,"winerror",None)==112:
                return handler.json({"error":"backup_space"}, 507)
            return handler.json({"error":"update_failed"}, 503)
        except Exception:
            return handler.json({"error":"update_failed"}, 503)
        finally:
            self.update_lock.release()
