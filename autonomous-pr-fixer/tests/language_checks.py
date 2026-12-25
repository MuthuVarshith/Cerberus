"""What the gate must do in every language: four patches to one small project, the agent's tools, and one repair.

The project has one source file with one bug. `Project` holds its files, a test suite that passes with the bug, and a
reproduction test that fails because of it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple, Type

import main
from agents.patch_sources import DiffPatchSource
from harness.languages.source_pack import SourcePack
from repair.llm.fake import FakeChatModel, call, respond
from repair.runner import RepairTask, run_repair
from repair.state import FinalStatus
from repair.tools import build_registry
from repair.tools.base import ToolContext
from repair.workspace import open_workspace
from tests import repair_fixtures

FIXED, WRONG, BREAKS, EXTRA = "fixed", "wrong", "breaks", "extra"
EXPECTED: Dict[str, Tuple[str, Optional[str]]] = {
    FIXED: ("ADMITTED", None),
    WRONG: ("REFUSED", "GREEN_NOT_REACHED"),
    BREAKS: ("REFUSED", "REGRESSION"),
    EXTRA: ("REFUSED", "SCOPE_VIOLATION"),
}


def image_ready(pack: Type[SourcePack]) -> bool:
    return docker_image(os.environ.get(f"CERBERUS_SANDBOX_IMAGE_{pack.name.upper()}") or pack.image)


def docker_image(image: str) -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@dataclass
class Project:
    title: str
    body: str
    files: Dict[str, str]
    source: str                 # path of the file with the bug
    test_path: str              # an existing test file that uses the source file
    reproduction: str
    reproduction_name: str
    symbol: str                 # the function with the bug
    buggy: str                  # the wrong line, with its line break
    fixed: str                  # what replaces it in a correct patch
    wrong: str                  # does not fix the bug
    breaks: str                 # passes the reproduction test, breaks an existing test
    extra_files: Dict[str, str] = field(default_factory=dict)  # a new source file no one needs
    linked_from: str = ""       # a file that names the source file, when the tests do not

    def write(self, root: str) -> str:
        repo = os.path.join(root, "project")
        for path, text in self.files.items():
            full = os.path.join(repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        return repo

    def patch(self, kind: str) -> str:
        lines = self.files[self.source].splitlines(keepends=True)
        n = lines.index(self.buggy)
        replacement = {FIXED: self.fixed, EXTRA: self.fixed, WRONG: self.wrong, BREAKS: self.breaks}[kind]
        diff = f"--- a/{self.source}\n+++ b/{self.source}\n@@ -{n},3 +{n},3 @@\n {lines[n - 1]}-{self.buggy}+{replacement} {lines[n + 1]}"
        for path, text in (self.extra_files if kind == EXTRA else {}).items():
            body = text.splitlines(keepends=True)
            diff += f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(body)} @@\n" + "".join(f"+{line}" for line in body)
        return diff


def gate(project: Project, root: str, diff: str, name: str = "run") -> Dict[str, Any]:
    """The run.json of one gate run in Docker."""
    before = os.environ.get("RUN_ARTIFACTS_DIR")
    os.environ["RUN_ARTIFACTS_DIR"] = os.path.join(root, "runs")
    try:
        repo = os.path.join(root, "project")
        main.run_pipeline(repo_dir=repo if os.path.isdir(repo) else project.write(root), issue_number=1, issue_title=project.title,
                          issue_body=project.body, repro_test_code=project.reproduction, repro_test_name=project.reproduction_name,
                          patch_source=DiffPatchSource([diff], name="test"), run_id=name, sandbox_isolation="docker")
    finally:
        os.environ.pop("RUN_ARTIFACTS_DIR") if before is None else os.environ.update(RUN_ARTIFACTS_DIR=before)
    with open(os.path.join(root, "runs", name, "run.json"), encoding="utf-8") as f:
        return json.load(f)


def check_gate(project: Project, root: str, kind: str) -> None:
    result = gate(project, root, project.patch(kind))
    refusal = result.get("refusal") or {}
    assert (result["final_state"], refusal.get("code")) == EXPECTED[kind], refusal or result.get("error_message")
    if kind == FIXED:
        assert project.symbol in json.dumps(result["blast_radius"]["changed_symbols"])


def check_agent_tools(project: Project, root: str) -> None:
    repo = project.write(root)
    with open_workspace(repo, project.reproduction, isolation="docker", test_name=project.reproduction_name) as sb:
        ctx, tools = ToolContext(sandbox=sb), build_registry(sandbox=sb)

        def use(tool: str, **arguments: Any) -> str:
            return json.dumps(tools.execute(ctx, tool, arguments), default=lambda o: getattr(o, "__dict__", str(o)))

        assert '"status": "FAILED"' in use("run_test", target=ctx.reproduction_test)
        assert project.source in use("find_symbol", name=project.symbol)
        assert project.source in use("find_dependencies", path=project.linked_from or project.test_path)
        assert project.source in use("search_code", query=project.symbol)
        edit = use("edit_file", path=project.source, old_text=project.buggy, new_text=project.fixed)
        assert '"status": "PASSED"' in use("run_test", target=ctx.reproduction_test), edit
        diff = use("git_diff")
        assert json.dumps(project.fixed.strip())[1:-1] in json.loads(json.dumps(diff)).replace("\\\\", "\\") or project.fixed.strip() in diff
        assert "cerberus" not in diff.lower()
        workspace = sb.workspace_dir
    assert not os.path.exists(workspace)


def check_repair_agent(project: Project, root: str) -> None:
    """A scripted model: a patch that breaks a test is refused, the next one is admitted."""
    model = FakeChatModel([
        respond(call("edit_file", path=project.source, old_text=project.buggy, new_text=project.breaks)),
        respond(call("submit_patch", root_cause="first idea")),
        respond(call("edit_file", path=project.source, old_text=project.breaks, new_text=project.fixed)),
        respond(call("submit_patch", root_cause="second idea")),
    ])
    task = RepairTask(project.write(root), "#1", project.title, project.body, project.reproduction, reproduction_name=project.reproduction_name)
    state = run_repair(task, repair_fixtures.config(isolation="docker", orchestrator="loop"), model=model, out_root=os.path.join(root, "out"))
    assert (state.final_status, state.current_iteration) == (FinalStatus.ADMITTED, 2), state.final_message
    assert "cerberus" not in state.generated_patch.lower()
