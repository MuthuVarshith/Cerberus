"""Repository setup detection.

Reads repository metadata from the workspace (no commands are executed here)
and proposes dependency installation commands and a test command. The rules are
in the language packs (harness/languages/).
"""
from __future__ import annotations

from harness.docker_sandbox import Sandbox
from harness.languages import RepoSetupPlan, language_of

__all__ = ["RepoSetupAgent", "RepoSetupPlan"]


class RepoSetupAgent:
    """Detects install and test commands for a checked-out repository."""

    def __init__(self, sandbox: Sandbox):
        self.sandbox = sandbox

    def detect(self) -> RepoSetupPlan:
        return language_of(self.sandbox).setup_plan(self.sandbox)
