"""The agent's tools for a repository that is not Python: what differs from the Python ones."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from pydantic import BaseModel, Field, create_model

from harness.docker_sandbox import HARNESS_DIR
from harness.junit import FAILED, PASSED, JUnitReportError, read_workspace_report
from harness.languages.source_pack import SourcePack
from harness.scope_gate import is_test_path
from repair.tools.base import INVALID_ARGUMENT, NOT_FOUND, Tool, ToolContext, ToolError, bounded, check_readable
from repair.tools.dependencies import FindDependencies
from repair.tools.files import MAX_LINES_PER_READ, ReadFile, ReadTest
from repair.tools.search import FindReferences, FindSymbol, SearchCode, SearchCodeInput
from repair.tools.tests import RunTest

# The path is quoted for the shell as well; this keeps out what no test file is called.
_TARGET = re.compile(r"^[\w./@()\[\]$+-]+$")


class RunTestInput(BaseModel):
    target: str = Field(description="Repository-relative test file")
    timeout_seconds: int = Field(60, ge=5, le=300)


class RunTestFile(RunTest):
    description = ("Run one test file with the project's own test runner inside the Cerberus sandbox (offline, resource-limited). "
                   "Advisory only: passing here does not mean Cerberus will admit the patch.")
    Input = RunTestInput

    def run(self, ctx: ToolContext, args: Any) -> Dict[str, Any]:
        path = check_readable(args.target.strip().split("::", 1)[0])
        if not _TARGET.match(path) or not path.endswith(ctx.language.extensions):
            raise ToolError(INVALID_ARGUMENT, "target must be the path of one test file")
        if path != ctx.reproduction_test and not is_test_path(path):
            raise ToolError(INVALID_ARGUMENT, f"{path} is not a test file")
        try:
            ctx.sandbox.read_bytes(path, max_bytes=1)
        except FileNotFoundError:
            raise ToolError(NOT_FOUND, f"{path} does not exist") from None
        report_path = f"{HARNESS_DIR}/agent-run{ctx.language.report_suffix}"
        ctx.sandbox.remove_file(report_path)
        try:
            command = ctx.language.reproduction_command(ctx.sandbox, path, report_path)
        except ValueError as exc:
            raise ToolError(INVALID_ARGUMENT, str(exc)) from None
        res = ctx.sandbox.exec(command, timeout=min(args.timeout_seconds, ctx.timeout_seconds))
        failed: List[str] = []
        if res.timed_out:
            status = "TIMEOUT"
        else:
            try:
                report = ctx.language.parse_report(ctx.sandbox, read_workspace_report(ctx.sandbox, report_path), res.exit_code)
                cases = [c for c in report.cases if c.file in (None, path)]
                failed = [c.test_id for c in cases if c.outcome not in (PASSED, "skipped")]
                status = "NO_TESTS" if not cases else "PASSED" if not failed else "FAILED" if any(c.outcome == FAILED for c in cases) else "ERROR"
            except JUnitReportError:
                status = "ERROR"
        ctx.note(ctx.tests_seen, path)
        if path == ctx.reproduction_test:
            ctx.reproduction_runs.append(status == "PASSED")
        return {"target": path, "status": status, "failed_tests": failed[:20], "exit_code": res.exit_code, "timed_out": res.timed_out,
                "duration_seconds": round(res.duration_sec, 2), "stdout": bounded(res.stdout, 6000), "stderr": bounded(res.stderr, 6000)}


def adapted_tools(tools: List[Tool], language: SourcePack, reproduction_test: str) -> List[Tool]:
    """The same tools by name, with descriptions that fit. retrieve_code indexes Python only, so it is left out."""
    source = language.label.replace("/", " or ")
    search_input = create_model("SearchInput", __base__=SearchCodeInput, file_extension=(str, Field(
        "", description=f"Empty for all source files ({', '.join(language.extensions)}), or one of them, or .json, .md, .yml, .yaml, .txt")))
    path_input = create_model("PathInput", path=(str, Field(description=f"Repository-relative source file, e.g. '{language.example_source}'")))
    run_input = create_model("RunTestInput", __base__=RunTestInput, target=(str, Field(
        description=f"Repository-relative test file, e.g. '{language.example_test}'")))
    changes: Dict[str, Dict[str, Any]] = {
        SearchCode.name: {"Input": search_input},
        ReadFile.name: {"description": f"Read a bounded line range of a repository file (at most {MAX_LINES_PER_READ} lines). "
                                       f"Paths are repository-relative; '{reproduction_test}' is the reproduction test."},
        ReadTest.name: {"description": ReadTest.description.split("The reproduction test")[0]
                        + f"The reproduction test that Cerberus will hold the patch to is '{reproduction_test}'."},
        FindSymbol.name: {"description": FindSymbol.description.replace("a Python function", f"a {source} function")},
        FindReferences.name: {"description": FindReferences.description.replace("Python files", f"{source} files")},
        FindDependencies.name: {"description": FindDependencies.description.replace("one Python file", f"one {source} file"), "Input": path_input},
    }
    adapted: List[Tool] = []
    for tool in tools:
        if tool.name == RunTest.name:
            tool = RunTestFile()
            setattr(tool, "Input", run_input)
        for name, value in changes.get(tool.name, {}).items():
            setattr(tool, name, value)
        if tool.name != "retrieve_code":
            adapted.append(tool)
    return adapted
