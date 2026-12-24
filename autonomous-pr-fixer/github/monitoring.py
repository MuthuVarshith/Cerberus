"""Service metrics in Prometheus text format, computed from the run store on each request."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

Sample = Tuple[Dict[str, str], float]


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render_metrics(snapshot: Dict[str, Any]) -> str:
    lines: List[str] = []

    def metric(name: str, kind: str, text: str, samples: List[Sample]) -> None:
        lines.append(f"# HELP {name} {text}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            tags = ",".join(f'{k}="{_escape(v)}"' for k, v in labels.items())
            lines.append(f"{name}{{{tags}}} {value:g}" if tags else f"{name} {value:g}")

    def one(name: str, kind: str, text: str, key: str) -> None:
        metric(name, kind, text, [({}, float(snapshot[key]))])

    metric("cerberus_runs", "gauge", "Runs in the store by kind, status and final state.",
           [({"kind": k, "status": s, "final_state": f or "none"}, n) for k, s, f, n in snapshot["runs"]])
    metric("cerberus_issue_runs", "gauge", "Issue repairs by review status.",
           [({"status": s}, n) for s, n in snapshot["issue_runs"]])
    metric("cerberus_incidents", "gauge", "Incidents by status.", [({"status": s}, n) for s, n in snapshot["incidents"]])
    one("cerberus_oldest_active_run_seconds", "gauge", "Age of the oldest queued or running run.", "oldest_active_seconds")
    one("cerberus_queue_wait_seconds_max_24h", "gauge", "Longest wait between queueing and starting, last 24 hours.", "queue_wait_max")
    one("cerberus_queue_wait_seconds_avg_24h", "gauge", "Mean wait between queueing and starting, last 24 hours.", "queue_wait_avg")
    one("cerberus_run_duration_seconds_avg_24h", "gauge", "Mean run time of finished runs, last 24 hours.", "duration_avg")
    one("cerberus_repairs_finished", "gauge", "Issue repairs that reached a verdict or an error.", "repairs_finished")
    one("cerberus_repairs_admitted", "gauge", "Issue repairs whose patch the gate admitted.", "repairs_admitted")
    one("cerberus_repair_attempts", "gauge", "Gate submissions over finished issue repairs with a record.", "attempts")
    one("cerberus_repair_cost_usd", "gauge", "Known model cost over finished issue repairs.", "cost_usd")
    one("cerberus_repairs_cost_unknown", "gauge", "Finished issue repairs whose cost is not known.", "cost_unknown")
    return "\n".join(lines) + "\n"
