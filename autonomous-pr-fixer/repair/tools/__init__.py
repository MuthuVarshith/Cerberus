"""The agent's tool set. `submit_patch` is declared here but handled by the agent loop."""
from __future__ import annotations

from typing import Any, List, Optional, Set

from pydantic import BaseModel, Field

from harness.languages import language_of, reproduction_test_path
from harness.languages.source_pack import SourcePack
from repair.tools.base import Tool, ToolContext, ToolRegistry  # noqa: F401
from repair.tools.dependencies import FindDependencies
from repair.tools.files import ReadFile, ReadTest
from repair.tools.git import GitDiff, GitStatus
from repair.tools.history import RepairHistory
from repair.tools.languages import adapted_tools
from repair.tools.patch import ApplyPatch, EditFile, ResetWorkspace
from repair.tools.retrieve import RetrieveCode
from repair.tools.search import FindReferences, FindSymbol, SearchCode
from repair.tools.tests import RunTest

SUBMIT_PATCH = "submit_patch"


class SubmitPatchInput(BaseModel):
    root_cause: str = Field(min_length=1, max_length=4000,
                            description="Root cause and why the change fixes it, in a few sentences")


class SubmitPatch(Tool):
    name = SUBMIT_PATCH
    description = ("Submit the current workspace diff (see git_diff) to the Cerberus verification gate. "
                   "Cerberus re-runs the reproduction test, the full regression suite and the scope check on a "
                   "fresh copy of the base commit and returns ADMITTED or a refusal with structured feedback. "
                   "Each call uses one of your limited attempts.")
    Input = SubmitPatchInput

    def run(self, ctx, args):  # pragma: no cover - intercepted by RepairAgent
        raise RuntimeError("submit_patch is handled by the agent loop")


def default_tools(retrieval: bool = False, history: bool = False, sandbox: Any = None) -> List[Tool]:
    """The tools for the language of `sandbox`; Python without one."""
    extra: List[Tool] = [RetrieveCode()] if retrieval else []
    extra += [RepairHistory()] if history else []
    tools = extra + [SearchCode(), ReadFile(), FindSymbol(), FindReferences(), FindDependencies(), ReadTest(), RunTest(),
            GitStatus(), GitDiff(), EditFile(), ApplyPatch(), ResetWorkspace(), SubmitPatch()]
    language = language_of(sandbox)
    return adapted_tools(tools, language, reproduction_test_path(sandbox)) if isinstance(language, SourcePack) else tools


def build_registry(allowed: Optional[Set[str]] = None, retrieval: bool = False, history: bool = False,
                   sandbox: Any = None) -> ToolRegistry:
    return ToolRegistry(default_tools(retrieval, history, sandbox), allowed=allowed)
