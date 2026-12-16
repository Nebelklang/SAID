"""Publish the optional local dialogue-text verification stage."""

from said.ui.progress import DIALOGUE_VERIFY_STAGE
from said.ui.stage_progress import StageProgress


class VerificationProgress(StageProgress):
    def __init__(self, workspace, *, source_roots=()):
        super().__init__(workspace, DIALOGUE_VERIFY_STAGE, "reference_checks", source_roots=source_roots)

    def complete(self, ok):
        self.done = self.total
        self.finish("fresh" if ok else "blocked")
