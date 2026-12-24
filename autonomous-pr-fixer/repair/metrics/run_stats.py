"""Success rate, cost per fix and attempts over the repair runs saved on this machine.

Reads the `agent_run.json` files that every run already writes; there is no second store to keep in step.
These are operational numbers: the runs were not sampled and have no hidden check, so they say how often
the gate admitted a patch, not how often an admitted patch was correct.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterator, List, Tuple

from repair.metrics.repair_metrics import TaskResult, aggregate, task_result_from_state
from repair.state import RepairState

SCRIPTED_MODELS = {"scripted-demo", "fake-model"}   # no model was involved, so they are not counted
SUMMARY_KEYS = ("total_tasks", "successful_repairs", "fix_rate", "attempts_per_task", "attempts_per_successful_fix",
                "total_cost", "cost_per_successful_fix", "median_repair_time", "total_tokens", "tool_calls",
                "final_status_breakdown")


def iter_runs(runs_dir: str) -> Iterator[Tuple[str, RepairState]]:
    """(path, state) for every readable agent_run.json under runs_dir."""
    for root, dirs, files in os.walk(runs_dir):
        dirs[:] = sorted(d for d in dirs if d != "gate")
        if "agent_run.json" not in files:
            continue
        path = os.path.join(root, "agent_run.json")
        try:
            with open(path, encoding="utf-8") as f:
                yield path, RepairState.model_validate_json(f.read())
        except (OSError, ValueError):
            continue   # half-written or older incompatible record


def _summary(results: List[TaskResult]) -> Dict[str, Any]:
    from evaluation.benchmark import wilson

    m = aggregate(results)
    out = {k: m[k] for k in SUMMARY_KEYS}
    out["fix_rate_wilson_95"] = wilson(m["successful_repairs"], m["total_tasks"])
    out["runs_with_unknown_cost"] = sum(1 for r in results if r.cost_usd is None)
    return out


def run_stats(runs_dir: str) -> Dict[str, Any]:
    results: List[TaskResult] = []
    scripted = 0
    for _path, state in iter_runs(runs_dir):
        if state.model in SCRIPTED_MODELS:
            scripted += 1
            continue
        results.append(task_result_from_state(state.issue_id, state))
    models = sorted({r.model for r in results})
    return {
        "runs_dir": os.path.abspath(runs_dir),
        "scripted_runs_excluded": scripted,
        "overall": _summary(results),
        "by_model": {m: _summary([r for r in results if r.model == m]) for m in models},
        "false_admission_rate": "NOT_MEASURED (these runs have no hidden check; use `agent evaluate`)",
    }
