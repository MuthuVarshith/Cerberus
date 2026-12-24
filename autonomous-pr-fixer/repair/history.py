"""Earlier repair runs of the same repository, read from the agent_run.json files they left behind.

Off by default (REPAIR_HISTORY=1 turns it on) and always off in evaluations: a past run of the same issue can
contain its fix, which would turn a repair measurement into a lookup. Records are matched on the exact
repository path, so one repository's history is never shown to another.
"""
from __future__ import annotations

import json
import math
import os
from collections import Counter
from typing import Any, Dict, List

from repair.retrieval.bm25 import tokenize

MAX_SCANNED = 300        # newest runs read per lookup
MAX_PATCH_CHARS = 1500


def _records(runs_dir: str, repository: str, exclude_run_id: str) -> List[Dict[str, Any]]:
    found = []
    try:
        entries = [e for e in os.scandir(runs_dir) if e.is_dir() and e.name != exclude_run_id]
    except OSError:
        return []
    for e in entries:
        path = os.path.join(e.path, "agent_run.json")
        try:
            found.append((os.path.getmtime(path), path))
        except OSError:
            continue
    records = []
    for _mtime, path in sorted(found, reverse=True)[:MAX_SCANNED]:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("repository") == repository and data.get("attempts"):
            records.append(data)
    return records


def _document(run: Dict[str, Any]) -> str:
    parts = [run.get("issue_title") or "", run.get("issue_description") or ""]
    for a in run["attempts"]:
        parts += [a.get("reasoning") or "", " ".join(a.get("changed_files") or [])]
    return "\n".join(parts)


def _view(run: Dict[str, Any]) -> Dict[str, Any]:
    attempts = []
    for a in run["attempts"]:
        fb = a.get("feedback") or {}
        attempts.append({"files": a.get("changed_files") or [], "root_cause": (a.get("reasoning") or "")[:400],
                         "verdict": fb.get("status"), "failure_code": fb.get("failure_code"),
                         "message": (fb.get("message") or "")[:300]})
    out = {"run_id": run.get("run_id"), "issue": f"{run.get('issue_id')} {run.get('issue_title')}"[:300],
           "base_commit": run.get("commit_sha"), "final_status": run.get("final_status"), "attempts": attempts}
    if run.get("final_status") == "ADMITTED":
        out["admitted_patch"] = (run.get("generated_patch") or "")[:MAX_PATCH_CHARS]
    if run.get("review_decision") in ("reject", "request_changes"):
        out["human_review"] = {"decision": run["review_decision"], "comment": (run.get("review_comment") or "")[:300]}
    return out


def similar_repairs(runs_dir: str, repository: str, query: str, k: int, exclude_run_id: str = "") -> List[Dict[str, Any]]:
    """The k earlier runs whose issue, root cause and files share the most distinctive words with the query."""
    runs = _records(runs_dir, repository, exclude_run_id)
    docs = [set(tokenize(_document(r))) for r in runs]
    seen = Counter(term for d in docs for term in d)
    terms = set(tokenize(query))
    scored = [(sum(math.log(1 + len(docs) / seen[t]) for t in terms & d), i) for i, d in enumerate(docs)]
    best = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))[:k]
    return [_view(runs[i]) for _score, i in best]
