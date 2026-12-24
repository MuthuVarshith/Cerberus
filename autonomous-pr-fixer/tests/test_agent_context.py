"""Dependency lookup, repair history, run statistics, risk rules and risk-based approval."""
from __future__ import annotations

import json
import os

import pytest

from repair.cli import _config, build_parser
from repair.config import RepairConfig
from repair.history import similar_repairs
from repair.llm.fake import FakeChatModel, call, respond
from repair.metrics.run_stats import run_stats
from repair.risk import assess_risk
from repair.runner import RepairTask, run_repair
from repair.state import FinalStatus
from repair.tools import build_registry
from repair.tools.dependencies import ImportGraph
from tests import repair_fixtures as fx

DIFF = ("diff --git a/{p} b/{p}\n--- a/{p}\n+++ b/{p}\n@@ -1,2 +1,2 @@\n{body}")


def _record(root, run_id, repository="/r", model="gemini-x", status="ADMITTED", title="percent of zero", cost=0.0, **extra):
    data = {"run_id": run_id, "repository": repository, "issue_id": "#1", "issue_title": title, "issue_description": "",
            "model": model, "final_status": status, "current_iteration": 1, "estimated_cost": cost, "generated_patch": "THE PATCH",
            "attempts": [{"attempt": 1, "diff": "", "changed_files": ["calc/rates.py"], "lines_added": 1, "lines_deleted": 0,
                          "reasoning": "division by zero",
                          "feedback": {"attempt": 1, "status": "ADMITTED" if status == "ADMITTED" else "REFUSED",
                                       "failure_code": None if status == "ADMITTED" else "REGRESSION"}}], **extra}
    os.makedirs(os.path.join(root, run_id))
    with open(os.path.join(root, run_id, "agent_run.json"), "w", encoding="utf-8") as f:
        json.dump(data, f)


# ------------------------------------------------------------ dependencies

def test_import_graph_resolves_absolute_relative_and_src_layout_imports():
    g = ImportGraph({
        "src/pkg/__init__.py": "from .core import run\n",
        "src/pkg/core.py": "import json\nfrom . import util\nfrom .sub.deep import x\n",
        "src/pkg/util.py": "",
        "src/pkg/sub/__init__.py": "",
        "src/pkg/sub/deep.py": "from ..util import helper\n",
        "tests/test_core.py": "import os\n\nfrom pkg.core import run\nimport pkg.util\n",
        "broken.py": "def (:\n",
    })
    assert set(g.edges["src/pkg/core.py"]) == {"src/pkg/util.py", "src/pkg/sub/deep.py"}
    assert g.edges["src/pkg/sub/deep.py"] == {"src/pkg/util.py": 1}
    assert g.edges["tests/test_core.py"] == {"src/pkg/core.py": 3, "src/pkg/util.py": 4}
    assert set(g.importers["src/pkg/core.py"]) == {"src/pkg/__init__.py", "tests/test_core.py"}
    assert g.edges["broken.py"] == {}


def test_agent_can_look_up_dependencies(tmp_path):
    seen = {}

    def look(messages):
        seen.update(json.loads(messages[-1].tool_results[0].content))
        return respond(text="done")

    model = FakeChatModel([respond(call("find_dependencies", path="calc/rates.py")), look, respond(text="x"), respond(text="x")])
    task = RepairTask(fx.make_repo(str(tmp_path)), "#1", fx.TITLE, fx.BODY, fx.REPRO)
    run_repair(task, fx.config(), model=model, out_root=str(tmp_path / "out"))
    assert "tests/test_rates.py" in [t["file"] for t in seen["tests"]]
    assert seen["imported_by"] == [] and "repair_history" not in model.seen_tools


# ----------------------------------------------------------------- history

def test_history_is_ranked_and_limited_to_the_same_repository(tmp_path):
    root = str(tmp_path)
    _record(root, "match")
    _record(root, "other_topic", title="login page colour")
    _record(root, "other_repo", repository="/someone-else")
    _record(root, "current")
    os.makedirs(os.path.join(root, "broken"))
    with open(os.path.join(root, "broken", "agent_run.json"), "w", encoding="utf-8") as f:
        f.write("{")
    found = similar_repairs(root, "/r", "percent zero", 5, exclude_run_id="current")
    assert [r["run_id"] for r in found] == ["match", "other_topic"]   # both mention zero; the title decides the order
    assert similar_repairs(root, "/r", "unrelated words", 5) == []
    assert found[0]["admitted_patch"] == "THE PATCH"


def test_refused_patches_are_not_offered_as_fixes(tmp_path):
    _record(str(tmp_path), "bad", status="MAX_ATTEMPTS_EXCEEDED")
    run = similar_repairs(str(tmp_path), "/r", "percent zero", 1)[0]
    assert "admitted_patch" not in run and run["attempts"][0]["failure_code"] == "REGRESSION"


def test_history_is_opt_in_and_off_in_evaluations(tmp_path, monkeypatch):
    from repair.evaluation import evaluate

    monkeypatch.delenv("REPAIR_HISTORY", raising=False)
    assert RepairConfig.from_env().repair_history is False
    assert "repair_history" not in build_registry().tools
    monkeypatch.setenv("REPAIR_HISTORY", "1")
    config = RepairConfig.from_env()
    assert config.repair_history is True and "repair_history" in build_registry(history=True).tools
    evaluate(config, tasks=[], model_factory=lambda: None, results_root=str(tmp_path), experiment_id="e")
    with open(tmp_path / "e" / "config.json", encoding="utf-8") as f:
        assert json.load(f)["config"]["repair_history"] is False


# ------------------------------------------------------------------- stats

def test_run_stats_counts_real_runs_only(tmp_path):
    root = str(tmp_path)
    _record(root, "a", cost=0.5)
    _record(root, "b", cost=0.25, status="MAX_ATTEMPTS_EXCEEDED")
    _record(root, "demo", model="scripted-demo")
    s = run_stats(root)
    assert s["scripted_runs_excluded"] == 1
    assert (s["overall"]["total_tasks"], s["overall"]["fix_rate"]) == (2, 0.5)
    assert s["overall"]["cost_per_successful_fix"] == 0.75
    assert s["false_admission_rate"].startswith("NOT_MEASURED")
    _record(root, "c", cost=None)
    s = run_stats(root)
    assert s["overall"]["cost_per_successful_fix"] is None and s["overall"]["runs_with_unknown_cost"] == 1


def test_run_stats_without_runs(tmp_path):
    assert run_stats(str(tmp_path / "missing"))["overall"]["fix_rate"] is None


# -------------------------------------------------------------------- risk

def test_small_source_change_is_low_risk():
    assert assess_risk(DIFF.format(p="calc/rates.py", body="-    return a\n+    return b\n"), ["calc/rates.py"]).level == "low"


@pytest.mark.parametrize("path,body,expected", [
    ("app/auth/session.py", "-    a\n+    b\n", "security"),
    ("setup.cfg", "-a\n+b\n", "not Python source"),
    ("calc/rates.py", "-def percent(a, b):\n+def percent(a, b, c):\n", "public definitions"),
    ("calc/rates.py", "+    subprocess.run(cmd)\n", "runs commands"),
    ("calc/rates.py", "+    except Exception:\n", "broad except"),
    ("calc/rates.py", "+    x = 1\n" * 61, "61 lines"),
])
def test_risky_changes_are_flagged(path, body, expected):
    risk = assess_risk(DIFF.format(p=path, body=body), [path])
    assert risk.level == "high" and any(expected in r for r in risk.reasons)


def test_unreadable_patch_is_never_low_risk():
    assert assess_risk("", []).level == "high"


# --------------------------------------------------------- graph approval

def _graph_run(tmp_path, new_text, **cfg):
    pytest.importorskip("langgraph")
    model = FakeChatModel([
        respond(call("record_analysis", summary="percent of zero")),
        respond(call("record_localization", files=["calc/rates.py"])),
        respond(call("edit_file", path="calc/rates.py", old_text=fx.OLD, new_text=new_text)),
        respond(call("submit_patch", root_cause="whole can be zero")),
    ])
    task = RepairTask(fx.make_repo(str(tmp_path)), "#1", fx.TITLE, fx.BODY, fx.REPRO)
    out = str(tmp_path / "out")
    state = run_repair(task, fx.config(orchestrator="langgraph", review=True, **cfg), model=model, run_id="g1", out_root=out)
    return task, model, out, state


def test_low_risk_patch_needs_no_approval_and_says_so(tmp_path):
    _task, _model, _out, st = _graph_run(tmp_path, fx.GOOD, review_policy="risky")
    assert (st.final_status, st.review_decision, st.risk.level) == (FinalStatus.ADMITTED, "not_required", "low")
    assert "find_dependencies" in [c.tool for c in st.tool_calls]
    with open(os.path.join(st.pr_artifact, "PR_BODY.md"), encoding="utf-8") as f:
        body = f.read()
    assert "No human has reviewed this patch" in body and "Approved by human" not in body


def test_risky_patch_waits_and_a_resumed_decision_is_honoured(tmp_path):
    risky = "    try:\n        return part / whole * 100\n    except Exception:\n        return 0.0\n"
    task, model, out, st = _graph_run(tmp_path, risky, review_policy="risky")
    assert (st.final_status, st.review_decision, st.pr_artifact) == (FinalStatus.ADMITTED, "pending", None)
    assert st.risk.level == "high"
    # `agent resume RUN --decision approve` used to drop the decision unless --review was repeated.
    args = build_parser().parse_args(["resume", "g1", "--decision", "approve"])
    args.orchestrator = "langgraph"
    config = _config(args)
    assert config.review is True and config.review_policy == "all"
    st = run_repair(task, fx.config(orchestrator="langgraph", review=config.review, review_policy=config.review_policy),
                    model=model, run_id="g1", out_root=out, resume=True, review_decision={"decision": "approve"})
    assert st.review_decision == "approve" and os.path.exists(os.path.join(st.pr_artifact, "patch.diff"))
