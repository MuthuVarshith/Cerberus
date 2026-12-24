"""
Persistent state for the GitHub App: deliveries and runs, in SQLite.

- Webhook deliveries are claimed atomically by X-GitHub-Delivery id, so a
  redelivered or duplicated webhook starts at most one run, across restarts.
- Every run has a row from queueing to its terminal state, which is the audit
  trail linking a GitHub event to a run.json artifact and a Check Run.
- Per-repository limits (runs per hour, concurrent runs) are read from here.
- Runs left `running` by a crashed process are marked ERROR on startup.
- Issue-triggered repair runs also get an `issue_runs` row that carries the
  human-review lifecycle (admitted -> approved -> pr_opened, or rejected), the
  recorded base SHA, the agent artifact path, the PR URL and the approver. The
  table is additive: missing columns are added in place, nothing is dropped.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id TEXT PRIMARY KEY,
    event TEXT NOT NULL,
    received_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    delivery_id TEXT,
    repo TEXT NOT NULL,
    kind TEXT NOT NULL,
    target INTEGER NOT NULL,
    head_sha TEXT,
    requested_by TEXT,
    status TEXT NOT NULL,
    final_state TEXT,
    refusal_code TEXT,
    check_run_id INTEGER,
    artifact_path TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS runs_repo_created ON runs(repo, created_at);
CREATE TABLE IF NOT EXISTS issue_runs (
    run_id TEXT PRIMARY KEY,
    repo TEXT NOT NULL,
    issue_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS issue_runs_repo_issue ON issue_runs(repo, issue_number, created_at);
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    service TEXT NOT NULL,
    key TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    exception TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    status TEXT NOT NULL,
    occurrences INTEGER NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    resolved_at REAL,
    previous_id TEXT,
    repo TEXT,
    issue_number INTEGER
);
CREATE INDEX IF NOT EXISTS incidents_service_key ON incidents(service, key, first_seen);
CREATE TABLE IF NOT EXISTS incident_events (
    incident_id TEXT NOT NULL,
    at REAL NOT NULL,
    text TEXT NOT NULL
);
"""

# Nullable issue_runs columns, added one by one so an older database is migrated in place.
ISSUE_RUN_COLUMNS: Dict[str, str] = {
    "installation_id": "INTEGER",
    "default_branch": "TEXT",
    "base_sha": "TEXT",
    "requested_by": "TEXT",
    "source": "TEXT",             # github | api
    "final_status": "TEXT",       # the agent's FinalStatus
    "agent_run_path": "TEXT",
    "result_path": "TEXT",        # RepairResult JSON written by github.repair_job
    "comment_id": "INTEGER",      # the issue comment Cerberus keeps updated
    "check_run_id": "INTEGER",    # Check Run on the base commit
    "pr_url": "TEXT",
    "pr_branch": "TEXT",
    "approver": "TEXT",
    "rejected_by": "TEXT",
    "review_note": "TEXT",
    "error": "TEXT",
    "attempts": "INTEGER",       # gate submissions
    "cost_usd": "REAL",          # NULL when the model has no known price
    "total_tokens": "INTEGER",
}

#: Review lifecycle of an issue-triggered repair run.
ISSUE_STATUSES = ("queued", "running", "admitted", "refused", "error", "approved", "rejected", "pr_opened")

ACTIVE_STATUSES = ("queued", "running")


@dataclass
class RunRow:
    run_id: str
    repo: str
    kind: str
    target: int
    status: str
    head_sha: Optional[str] = None
    requested_by: Optional[str] = None
    final_state: Optional[str] = None
    refusal_code: Optional[str] = None
    check_run_id: Optional[int] = None
    artifact_path: Optional[str] = None
    error: Optional[str] = None


class RunStore:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate_issue_runs()

    def _migrate_issue_runs(self) -> None:
        """Add any missing nullable issue_runs column (additive, idempotent)."""
        existing = {r["name"] for r in self._conn.execute("PRAGMA table_info(issue_runs)").fetchall()}
        for name, kind in ISSUE_RUN_COLUMNS.items():
            if name not in existing:
                self._conn.execute(f"ALTER TABLE issue_runs ADD COLUMN {name} {kind}")

    def claim_delivery(self, delivery_id: str, event: str) -> bool:
        """True exactly once per delivery id."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO deliveries (delivery_id, event, received_at) VALUES (?, ?, ?)",
                (delivery_id, event, time.time()),
            )
            return cur.rowcount == 1

    def create_run(self, run_id: str, delivery_id: str, repo: str, kind: str, target: int,
                   head_sha: Optional[str], requested_by: Optional[str]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs (run_id, delivery_id, repo, kind, target, head_sha, requested_by, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                (run_id, delivery_id, repo, kind, int(target), head_sha, requested_by, time.time()),
            )

    def update_run(self, run_id: str, **fields: Any) -> None:
        allowed = {"status", "final_state", "refusal_code", "check_run_id", "artifact_path", "error", "started_at", "finished_at", "head_sha"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE runs SET {assignments} WHERE run_id = ?", (*fields.values(), run_id))

    def get_run(self, run_id: str) -> Optional[RunRow]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        return RunRow(**{k: data[k] for k in RunRow.__dataclass_fields__})

    def runs_since(self, repo: str, seconds: float) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM runs WHERE repo = ? AND created_at >= ?", (repo, time.time() - seconds)
            ).fetchone()
        return int(row[0])

    def active_runs(self, repo: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM runs WHERE repo = ? AND status IN ('queued', 'running')", (repo,)
            ).fetchone()
        return int(row[0])

    def last_trigger_by(self, user: str) -> Optional[float]:
        """When `user` last started a run in any repository (per-user cooldown)."""
        with self._lock:
            row = self._conn.execute("SELECT MAX(created_at) FROM runs WHERE requested_by = ?", (user,)).fetchone()
        return float(row[0]) if row and row[0] is not None else None

    def recover_interrupted(self) -> List[str]:
        """Mark runs left active by a previous process as ERROR. Returns their ids."""
        with self._lock:
            rows = self._conn.execute("SELECT run_id FROM runs WHERE status IN ('queued', 'running')").fetchall()
            ids = [r["run_id"] for r in rows]
            now = time.time()
            self._conn.execute(
                "UPDATE runs SET status = 'finished', final_state = 'ERROR', error = 'interrupted: service restarted', finished_at = ? "
                "WHERE status IN ('queued', 'running')",
                (now,),
            )
            self._conn.execute(
                "UPDATE issue_runs SET status = 'error', error = 'interrupted: service restarted', updated_at = ? "
                "WHERE status IN ('queued', 'running')",
                (now,),
            )
            # The next repeat of the alert investigates these again.
            self._conn.execute("UPDATE incidents SET status = 'error' WHERE status = 'investigating'")
        return ids

    # ------------------------------------------------------- issue runs

    def create_issue_run(self, run_id: str, repo: str, issue_number: int, **fields: Any) -> None:
        unknown = set(fields) - set(ISSUE_RUN_COLUMNS)
        if unknown:
            raise ValueError(f"unknown issue run fields: {sorted(unknown)}")
        now = time.time()
        columns = ["run_id", "repo", "issue_number", "status", "created_at", "updated_at", *fields]
        values = [run_id, repo, int(issue_number), "queued", now, now, *fields.values()]
        with self._lock:
            self._conn.execute(
                f"INSERT INTO issue_runs ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})", values)

    def update_issue_run(self, run_id: str, **fields: Any) -> None:
        unknown = set(fields) - set(ISSUE_RUN_COLUMNS) - {"status"}
        if unknown:
            raise ValueError(f"unknown issue run fields: {sorted(unknown)}")
        if "status" in fields and fields["status"] not in ISSUE_STATUSES:
            raise ValueError(f"unknown issue run status {fields['status']!r}")
        if not fields:
            return
        fields["updated_at"] = time.time()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE issue_runs SET {assignments} WHERE run_id = ?", (*fields.values(), run_id))

    def transition_issue_run(self, run_id: str, from_statuses: Tuple[str, ...], to_status: str, **fields: Any) -> bool:
        """Atomically move a run to `to_status` only if it is in one of `from_statuses`."""
        unknown = set(fields) - set(ISSUE_RUN_COLUMNS)
        if unknown or to_status not in ISSUE_STATUSES:
            raise ValueError("invalid issue run transition")
        fields["updated_at"] = time.time()
        assignments = ", ".join(["status = ?", *(f"{k} = ?" for k in fields)])
        marks = ", ".join("?" for _ in from_statuses)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE issue_runs SET {assignments} WHERE run_id = ? AND status IN ({marks})",
                (to_status, *fields.values(), run_id, *from_statuses),
            )
            return cur.rowcount == 1

    def get_issue_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM issue_runs WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_issue_run(self, repo: str, issue_number: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM issue_runs WHERE repo = ? AND issue_number = ? ORDER BY created_at DESC LIMIT 1",
                (repo, int(issue_number)),
            ).fetchone()
        return dict(row) if row else None

    def installation_for_repo(self, repo: str) -> Optional[int]:
        """The installation id seen most recently for a repository (used by the REST API)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT installation_id FROM issue_runs WHERE repo = ? AND installation_id IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 1", (repo,)).fetchone()
        return int(row[0]) if row else None

    def issue_runs_for(self, repo: str, issue_number: int) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM issue_runs WHERE repo = ? AND issue_number = ? ORDER BY created_at",
                                      (repo, int(issue_number))).fetchall()
        return [dict(r) for r in rows]

    # -------------------------------------------------------- incidents
    # Status: investigating -> open -> resolved, or error (investigated again when the alert repeats).

    def _event(self, incident_id: str, text: str) -> None:
        self._conn.execute("INSERT INTO incident_events (incident_id, at, text) VALUES (?, ?, ?)", (incident_id, time.time(), text))

    def record_alert(self, incident_id: str, service: str, key: str, severity: str, title: str, exception: str,
                     commit_sha: str, max_new_per_hour: int) -> Tuple[Optional[Dict[str, Any]], bool]:
        """Count a repeat, or open `incident_id`. Returns (row, investigate it now); (None, False) when over the limit."""
        now = time.time()
        with self._lock:
            def last() -> Optional[sqlite3.Row]:
                return self._conn.execute("SELECT * FROM incidents WHERE service = ? AND key = ? "
                                          "ORDER BY first_seen DESC, rowid DESC LIMIT 1", (service, key)).fetchone()

            old = last()
            if old is not None and old["status"] != "resolved":
                again = old["status"] == "error"
                self._conn.execute("UPDATE incidents SET occurrences = occurrences + 1, last_seen = ?, status = ? WHERE incident_id = ?",
                                   (now, "investigating" if again else old["status"], old["incident_id"]))
                return dict(last() or old), again
            recent = self._conn.execute("SELECT COUNT(*) FROM incidents WHERE service = ? AND first_seen >= ?",
                                        (service, now - 3600)).fetchone()[0]
            if recent >= max_new_per_hour:
                return None, False
            self._conn.execute(
                "INSERT INTO incidents (incident_id, service, key, severity, title, exception, commit_sha, status, occurrences, "
                "first_seen, last_seen, previous_id) VALUES (?, ?, ?, ?, ?, ?, ?, 'investigating', 1, ?, ?, ?)",
                (incident_id, service, key, severity, title, exception, commit_sha, now, now, old["incident_id"] if old else None))
            self._event(incident_id, "Alert received")
            return dict(last() or {}), True

    def update_incident(self, incident_id: str, **fields: Any) -> None:
        unknown = set(fields) - {"status", "repo", "issue_number", "exception"}
        if unknown or not fields:
            raise ValueError(f"unknown incident fields: {sorted(unknown)}")
        with self._lock:   # an incident resolved while it was being investigated stays resolved
            if "status" in fields:
                self._conn.execute("UPDATE incidents SET status = ? WHERE incident_id = ? AND status != 'resolved'",
                                   (fields["status"], incident_id))
            others = {k: v for k, v in fields.items() if k != "status"}
            if others:
                sets = ", ".join(f"{k} = ?" for k in others)
                self._conn.execute(f"UPDATE incidents SET {sets} WHERE incident_id = ?", (*others.values(), incident_id))

    def add_incident_event(self, incident_id: str, text: str) -> None:
        with self._lock:
            self._event(incident_id, text)

    def _resolve(self, where: str, args: Tuple[Any, ...], why: str) -> List[str]:
        with self._lock:
            ids = [r[0] for r in self._conn.execute(f"SELECT incident_id FROM incidents WHERE status != 'resolved' AND {where}", args)]
            for i in ids:
                self._conn.execute("UPDATE incidents SET status = 'resolved', resolved_at = ? WHERE incident_id = ?", (time.time(), i))
                self._event(i, f"Resolved: {why}")
        return ids

    def resolve_incidents(self, service: str, key: str, why: str) -> List[str]:
        return self._resolve("service = ? AND key = ?", (service, key), why)

    def resolve_incident_issue(self, repo: str, issue_number: int, why: str) -> List[str]:
        return self._resolve("repo = ? AND issue_number = ?", (repo, issue_number), why)

    def get_incident(self, incident_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        return dict(row) if row else None

    def incident_for_issue(self, repo: str, issue_number: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM incidents WHERE repo = ? AND issue_number = ? LIMIT 1",
                                     (repo, int(issue_number))).fetchone()
        return dict(row) if row else None

    def incident_events(self, incident_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT at, text FROM incident_events WHERE incident_id = ? ORDER BY at, rowid", (incident_id,)).fetchall()
        return [dict(r) for r in rows]

    def recent_incidents(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM incidents ORDER BY first_seen DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def ping(self) -> None:
        with self._lock:
            self._conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone()

    def metrics_snapshot(self) -> Dict[str, Any]:
        """Totals for github.monitoring. No repository, issue or user names, so they cannot leak through it."""
        now = time.time()
        with self._lock:
            def rows(sql: str, *args: Any) -> List[Tuple[Any, ...]]:
                return [tuple(r) for r in self._conn.execute(sql, args).fetchall()]

            runs = rows("SELECT kind, status, final_state, COUNT(*) FROM runs GROUP BY 1, 2, 3 ORDER BY 1, 2, 3")
            issue_runs = rows("SELECT status, COUNT(*) FROM issue_runs GROUP BY 1 ORDER BY 1")
            incidents = rows("SELECT status, COUNT(*) FROM incidents GROUP BY 1 ORDER BY 1")
            oldest = rows("SELECT MIN(created_at) FROM runs WHERE status IN ('queued', 'running')")[0][0]
            wait = rows("SELECT MAX(started_at - created_at), AVG(started_at - created_at) FROM runs "
                        "WHERE started_at IS NOT NULL AND created_at >= ?", now - 86400)[0]
            duration = rows("SELECT AVG(finished_at - started_at) FROM runs "
                            "WHERE finished_at IS NOT NULL AND started_at IS NOT NULL AND created_at >= ?", now - 86400)[0][0]
            # An approved, rejected or published run was admitted first.
            repairs = rows("SELECT COUNT(*), SUM(status IN ('admitted', 'approved', 'rejected', 'pr_opened')), SUM(attempts), "
                           "SUM(cost_usd), SUM(cost_usd IS NULL) FROM issue_runs WHERE status NOT IN ('queued', 'running')")[0]
        return {"runs": runs, "issue_runs": issue_runs, "incidents": incidents, "oldest_active_seconds": now - oldest if oldest else 0,
                "queue_wait_max": wait[0] or 0, "queue_wait_avg": wait[1] or 0, "duration_avg": duration or 0,
                "repairs_finished": repairs[0], "repairs_admitted": repairs[1] or 0, "attempts": repairs[2] or 0,
                "cost_usd": repairs[3] or 0, "cost_unknown": repairs[4] or 0}

    def recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]
