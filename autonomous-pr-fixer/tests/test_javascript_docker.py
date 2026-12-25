"""The gate on JavaScript and TypeScript projects in real containers, one per supported runner.

Skipped without Docker or the image: docker build -t cerberus-sandbox:node22 -f sandbox/node.Dockerfile sandbox/
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from tests import js_fixtures as fx
from tests import repair_fixtures
import main
from agents.patch_sources import DiffPatchSource
from harness.languages.javascript import JavaScriptPack
from repair.llm.fake import FakeChatModel, call, respond
from repair.runner import RepairTask, run_repair
from repair.state import FinalStatus
from repair.tools import build_registry
from repair.tools.base import ToolContext
from repair.workspace import open_workspace

IMAGE = os.environ.get("CERBERUS_SANDBOX_IMAGE_JAVASCRIPT") or JavaScriptPack.image


def _ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = pytest.mark.skipif(not _ready(), reason=f"Docker engine or image {IMAGE} not available")


@pytest.fixture
def verify(tmp_path, monkeypatch):
    monkeypatch.setenv("RUN_ARTIFACTS_DIR", str(tmp_path / "runs"))

    def run(project, diff, repo=None, name="run"):
        main.run_pipeline(repo_dir=repo or project.write(str(tmp_path)), issue_number=1, issue_title=fx.TITLE, issue_body=fx.BODY,
                          repro_test_code=project.reproduction, repro_test_name=project.reproduction_name,
                          patch_source=DiffPatchSource([diff], name="test"), run_id=name, sandbox_isolation="docker")
        with open(tmp_path / "runs" / name / "run.json", encoding="utf-8") as f:
            result = json.load(f)
        return result["final_state"], (result.get("refusal") or {}).get("code")
    return run


@pytest.mark.parametrize("replacement, extra, expected", [
    (fx.FIXED, {}, ("ADMITTED", None)),
    (fx.WRONG, {}, ("REFUSED", "GREEN_NOT_REACHED")),
    (fx.BREAKS, {}, ("REFUSED", "REGRESSION")),
    (fx.FIXED, {"src/extra.js": "export const x = 1;\n"}, ("REFUSED", "SCOPE_VIOLATION")),
])
def test_node_test_runner(verify, replacement, extra, expected):
    project = fx.Project("node")
    assert verify(project, project.patch(replacement, extra)) == expected


@pytest.mark.parametrize("runner", ["mocha", "jest", "vitest"])
def test_installed_runners(verify, tmp_path, runner):
    project = fx.Project(runner)
    repo = project.write(str(tmp_path))
    assert verify(project, project.patch(fx.FIXED), repo, "fixed") == ("ADMITTED", None)
    assert verify(project, project.patch(fx.BREAKS), repo, "breaks") == ("REFUSED", "REGRESSION")


def test_a_patch_cannot_hide_a_file_from_the_diff(verify):
    project = fx.Project("node")
    project.files[".gitignore"] += "*.local.js\n"
    state, code = verify(project, project.patch(fx.FIXED, {"src/hidden.local.js": "export const x = 1;\n"}))
    assert state == "REFUSED" and code == "GREEN_NOT_REACHED"


def test_agent_tools_and_cleanup(tmp_path):
    project = fx.Project("node")
    repo = project.write(str(tmp_path))
    with open_workspace(repo, project.reproduction, isolation="docker", test_name=project.reproduction_name) as sb:
        workspace, ctx, tools = sb.workspace_dir, ToolContext(sandbox=sb), build_registry(sandbox=sb)

        def use(tool, **arguments):
            return json.loads(json.dumps(tools.execute(ctx, tool, arguments), default=lambda o: getattr(o, "__dict__", str(o))))

        assert ctx.reproduction_test == "test/cerberus-reproduce.test.js"
        assert '"status": "FAILED"' in json.dumps(use("run_test", target=ctx.reproduction_test))
        assert "src/intervals.js" in json.dumps(use("find_symbol", name="merge"))
        assert "src/intervals.js" in json.dumps(use("find_dependencies", path=project.test_path))
        assert "src/intervals.js" in json.dumps(use("search_code", query="sorted"))
        edit = use("edit_file", path=project.source, old_text=fx.BUGGY, new_text=fx.FIXED)
        assert '"status": "PASSED"' in json.dumps(use("run_test", target=ctx.reproduction_test)), edit
        diff = json.dumps(use("git_diff"))
        assert "Math.max" in diff and "cerberus" not in diff
    assert not os.path.exists(workspace)


@pytest.mark.parametrize("orchestrator", ["loop", "langgraph"])
def test_the_repair_agent_fixes_a_javascript_bug(tmp_path, orchestrator):
    steps = [respond(call("record_analysis", summary="the end shrinks")), respond(call("record_localization", files=["src/intervals.js"]))]
    model = FakeChatModel([
        *(steps if orchestrator == "langgraph" else []),
        respond(call("run_test", target="test/cerberus-reproduce.test.js")),
        respond(call("edit_file", path="src/intervals.js", old_text=fx.BUGGY, new_text=fx.BREAKS)),
        respond(call("submit_patch", root_cause="the end shrinks")),
        *([respond(call("record_diagnosis", root_cause="10 is wrong"))] if orchestrator == "langgraph" else []),
        respond(call("edit_file", path="src/intervals.js", old_text=fx.BREAKS, new_text=fx.FIXED)),
        respond(call("submit_patch", root_cause="the end shrinks")),
    ])
    project = fx.Project("node")
    task = RepairTask(project.write(str(tmp_path)), "#1", fx.TITLE, fx.BODY, project.reproduction, reproduction_name=project.reproduction_name)
    state = run_repair(task, repair_fixtures.config(isolation="docker", orchestrator=orchestrator), model=model, out_root=str(tmp_path / "out"))
    assert (state.final_status, state.current_iteration) == (FinalStatus.ADMITTED, 2), state.final_message
    assert "Math.max" in state.generated_patch and "cerberus" not in state.generated_patch
