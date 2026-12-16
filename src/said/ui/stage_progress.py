"""Publish a measured stage through the existing workspace status receipt."""
from collections import deque
from contextlib import contextmanager
import time
from uuid import uuid4

from said.core.jobs import project_lock, write_receipt
from .progress import LOCK, PIPELINE, PIPELINE_SCHEMA, PIPELINE_STAGE_LIMIT, pipeline_stages
from .workspaces import Workspace, document, local_path


SAMPLE_INTERVAL_SECONDS = 4


class StageProgress:
    def __init__(self, workspace, stage, unit, *, source_roots=(), lock_replace_wait=0.0):
        self.stage = stage
        self.unit = unit
        self.lock_replace_wait = lock_replace_wait
        self.root = Workspace(workspace).root
        if any(self.root.is_relative_to(path.resolve()) for path in source_roots if path is not None):
            raise ValueError("The progress workspace must be outside the source roots")
        self.status_path = local_path(self.root, PIPELINE)
        for relative in (LOCK, ".said-project.guard"):
            local_path(self.root, relative)
        self.total = None
        self.done = 0

    @contextmanager
    def tracking(self):
        with project_lock(self.root, self.stage, replace_wait=self.lock_replace_wait):
            self.stages = pipeline_stages(self.root)
            positions = [i for i, row in enumerate(self.stages) if row.get("stage") == self.stage]
            self.position = positions[0] if positions else len(self.stages)
            if len(positions) > 1 or self.position >= PIPELINE_STAGE_LIMIT:
                raise ValueError("The pipeline status has no unique visible stage row")
            self.lock_since = document(self.root, LOCK)["since"]
            self.run_id = uuid4().hex
            self.total = None
            self.done = 0
            self.input_sha256 = None
            self.published = False
            self.samples = deque(maxlen=4)
            try:
                yield
            except (Exception, KeyboardInterrupt) as exc:
                if self.published:
                    try:
                        self._publish("paused" if isinstance(exc, KeyboardInterrupt) else "blocked")
                    except OSError:
                        exc.add_note("Could not finalize the stage progress receipt")
                raise

    def start(self, total, *, done=None, input_sha256=None):
        self.input_sha256 = input_sha256
        if done is not None:
            self.done = done
        self.total = total
        self._sample()

    def advance(self, done):
        self.done = done
        if self.samples and done > self.samples[-1]["done"] and time.monotonic() - self.last_sample_at >= SAMPLE_INTERVAL_SECONDS:
            self._sample()
        elif not self.samples and time.monotonic() - self.last_sample_at >= SAMPLE_INTERVAL_SECONDS:
            self.last_sample_at = time.monotonic()
            self._publish("running")

    def defer(self):
        if self.samples:
            self.samples.clear()
            self._publish("running")

    def finish(self, state):
        self._publish(state)

    def _sample(self):
        self.last_sample_at = time.monotonic()
        self.samples.append({"done": self.done, "observed_at": self.observation_time()})
        self._publish("running")

    def observation_time(self):
        return time.time()

    def details(self):
        return {}

    def _publish(self, state):
        row = {"stage": self.stage, "state": state, "run_id": self.run_id, **self.details()}
        if self.total is not None:
            row.update(done=self.done, total=self.total)
        if self.input_sha256 is not None:
            row["input_sha256"] = self.input_sha256
        if state == "running":
            row["lock_since"] = self.lock_since
            if self.samples:
                row["measurement"] = {"run_id": self.run_id, "total": self.total,
                                      "unit": self.unit, "samples": list(self.samples)}
        self.stages[self.position:self.position + 1] = [row]
        write_receipt(self.status_path, {"schema": PIPELINE_SCHEMA, "stages": self.stages}, replace_wait=0.25)
        self.published = True
