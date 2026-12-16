import json
import os
import signal
import subprocess
import sys, os
import threading
from pathlib import Path

import pytest

from said.core import jobs


def test_receipt_write_failure_keeps_previous_json(tmp_path, monkeypatch):
    path = tmp_path / 'receipt.json'
    jobs.write_receipt(path, {'entries': [1], 'count': 1})
    previous = path.read_bytes()

    def fail(*args):
        raise OSError('injected replacement failure')

    monkeypatch.setattr(jobs.os, 'replace', fail)
    with pytest.raises(OSError):
        jobs.write_receipt(path, {'entries': [2]})
    assert path.read_bytes() == previous
    assert not list(tmp_path.glob('*.part'))
    assert json.loads(path.read_text())['entries'] == [1]


def test_receipt_replace_can_wait_for_a_windows_reader(tmp_path, monkeypatch):
    destination = tmp_path / "receipt.json"
    jobs.write_receipt(destination, {"state": "running"})
    original = jobs.os.replace
    calls = []

    def busy_once(source, target):
        calls.append(target)
        if len(calls) == 1:
            error = PermissionError("Reader still has the receipt open")
            error.winerror = 32
            raise error
        original(source, target)

    monkeypatch.setattr(jobs.os, "replace", busy_once)
    jobs.write_receipt(destination, {"state": "fresh"}, replace_wait=0.25)
    assert calls == [destination, destination]
    assert jobs.read_json(destination)["state"] == "fresh"


def test_project_status_reader_does_not_turn_completed_work_into_failure(tmp_path, monkeypatch):
    status = tmp_path / jobs.LOCK_NAME
    original = Path.unlink
    attempts, completed = [], []

    def delayed_close(path, *args, **kwargs):
        if path == status:
            attempts.append(path)
            if len(attempts) == 1:
                error = PermissionError("Status reader still active")
                error.winerror = 32
                raise error
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", delayed_close)
    with jobs.project_lock(tmp_path, "preview"):
        assert status.is_file()
        completed.append(1)
    assert completed == [1]
    assert attempts == [status, status]
    assert not status.exists()


def test_receipts_merge_existing_data_and_missing_default(tmp_path):
    path = tmp_path / 'receipt.json'
    assert jobs.read_json(path, {'missing': True}) == {'missing': True}
    jobs.write_receipt(tmp_path, 'receipt.json', {'entries': [1]})
    jobs.write_receipt(path, {'count': 1})
    assert jobs.read_json(path)['entries'] == [1]
    assert jobs.read_json(path)['count'] == 1


def test_exclusive_publication_cleans_failed_staging(tmp_path):
    target = tmp_path / 'out.txt'

    def fail(path):
        path.write_text('partial')
        raise OSError('injected write failure')

    with pytest.raises(OSError):
        jobs.atomic_new(target, fail)
    assert not target.exists() and not list(tmp_path.glob('*.part'))
    jobs.atomic_new(target, lambda path: path.write_text('complete'))
    with pytest.raises(FileExistsError):
        jobs.atomic_new(target, lambda path: path.write_text('other'))
    assert target.read_text() == 'complete'


def test_thread_reentry_is_owned_by_the_holding_thread(tmp_path):
    ready, release = threading.Event(), threading.Event()
    failures = []

    def worker():
        try:
            with jobs.project_lock(tmp_path, 'worker'):
                with jobs.project_lock(tmp_path, 'nested'):
                    ready.set()
                    release.wait(10)
        except Exception as exc:
            failures.append(exc)
            ready.set()

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert ready.wait(10)
        with pytest.raises(jobs.JobLockedError):
            with jobs.project_lock(tmp_path, 'contender'):
                pass
    finally:
        release.set()
        thread.join(10)
    assert not failures and not thread.is_alive()


def test_process_exclusion_and_recovery_without_optional_dependencies(tmp_path):
    script = '''
import sys, os
from said.core.jobs import project_lock
assert "psutil" not in sys.modules
with project_lock(sys.argv[1], "worker"):
    print(os.getpid(), flush=True)
    sys.stdin.read()
'''
    child = subprocess.Popen([sys.executable, '-B', '-c', script, str(tmp_path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True)
    try:
        worker_pid = int(child.stdout.readline().strip())
        holder = jobs.read_json(tmp_path / jobs.LOCK_NAME)
        assert holder['pid'] == worker_pid and jobs.holder_alive(holder)
        with pytest.raises(jobs.JobLockedError):
            with jobs.project_lock(tmp_path, 'contender'):
                pass
        os.kill(worker_pid, signal.SIGTERM)
        child.wait(timeout=10)
        assert not jobs.holder_alive(holder)
        with jobs.project_lock(tmp_path, 'recovered'):
            assert jobs.read_json(tmp_path / jobs.LOCK_NAME)['pid'] == os.getpid()
        assert not (tmp_path / jobs.LOCK_NAME).exists()
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)


def test_legacy_worker_is_respected_until_proven_dead(tmp_path):
    path = tmp_path / '.episode-run.lock'
    path.write_text(json.dumps({'pid': os.getpid(), 'stage': 'legacy'}), encoding='utf-8')
    before = path.read_bytes()
    with pytest.raises(jobs.JobLockedError, match='legacy project worker'):
        with jobs.project_lock(tmp_path, 'migration'):
            pass
    assert path.read_bytes() == before
