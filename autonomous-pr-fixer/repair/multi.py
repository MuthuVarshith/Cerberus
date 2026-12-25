"""Several repositories in one run: repair or verify each, and say whether the whole set was admitted.

Every repository gets its own ordinary gate run, and the set is admitted only when every member is. That does NOT
show that the patches work together: each gate run uses the other repositories as they are installed today. A task
that names others in `uses` is therefore tested once more against their patched code (repair/together.py), and the
set is admitted only when those checks pass too.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from repair.config import RepairConfig
from repair.llm.provider import ChatModel, LLMError
from repair.runner import RepairTask, run_repair
from repair.state import GateStatus
from repair.together import COULD_NOT_RUN, NOT_RUN, PASSED, Admitted, check_together
from repair.verification.adapter import CerberusGate

NOTE = "Each repository was verified on its own. The patches were not tested together."
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class ManifestError(ValueError):
    pass


class MultiTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=_ID.pattern)
    repo: str
    title: str = Field(min_length=1)
    body: str = ""
    reproduction_test: str = Field(description="Path of the test file")
    patch: Optional[str] = Field(None, description="Path of a diff to verify; without it the agent writes the patch")
    base: Optional[str] = None
    uses: List[str] = Field(default_factory=list, description="Ids of tasks whose patched code this repository imports")


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    tasks: List[MultiTask] = Field(min_length=1, max_length=50)


def load_manifest(path: str) -> Manifest:
    """Read and check everything first, so a typo in the last entry does not surface after hours of runs."""
    try:
        with open(path, encoding="utf-8") as f:
            manifest = Manifest.model_validate(json.load(f))
    except OSError as exc:
        raise ManifestError(f"{path}: {exc.strerror}") from None
    except ValidationError as exc:
        raise ManifestError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])) from None
    except ValueError as exc:
        raise ManifestError(f"{path} is not valid JSON: {exc}") from None
    root = os.path.dirname(os.path.abspath(path))
    ids = [t.id.lower() for t in manifest.tasks]   # ids become directory names, also on case-insensitive disks
    if len(set(ids)) != len(ids):
        raise ManifestError("task ids must be unique")
    for t in manifest.tasks:   # cycles are fine: the checks start after all gate runs and do not depend on each other
        unknown = sorted(set(t.uses) - {other.id for other in manifest.tasks})
        if unknown:
            raise ManifestError(f"{t.id}: uses names no task in this manifest: {', '.join(unknown)}")
        if t.id in t.uses:
            raise ManifestError(f"{t.id}: a task cannot use itself")
        t.repo = os.path.normpath(os.path.join(root, t.repo))
        t.reproduction_test = os.path.normpath(os.path.join(root, t.reproduction_test))
        if not os.path.exists(os.path.join(t.repo, ".git")):
            raise ManifestError(f"{t.id}: {t.repo} is not a Git repository")
        if not os.path.isfile(t.reproduction_test):
            raise ManifestError(f"{t.id}: no reproduction test at {t.reproduction_test}")
        if t.patch is not None:
            t.patch = os.path.normpath(os.path.join(root, t.patch))
            if not os.path.isfile(t.patch):
                raise ManifestError(f"{t.id}: no patch at {t.patch}")
    return manifest


def _read(path: str) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _verify(t: MultiTask, config: RepairConfig, run_id: str, out: str) -> Dict[str, Any]:
    gate = CerberusGate(repo_dir=t.repo, issue_number=1, issue_title=t.title, issue_body=t.body or t.title,
                        reproduction_test=_read(t.reproduction_test), base_ref=t.base,
                        artifacts_dir=os.path.join(out, run_id, "gate"), isolation=config.isolation,
                        reproduction_name=os.path.basename(t.reproduction_test))
    diff = _read(t.patch or "")
    fb = gate.verify(diff, 1, run_id=run_id)
    return {"mode": "verify", "status": fb.status.value, "admitted": fb.status == GateStatus.ADMITTED,
            "failure_code": fb.failure_code, "message": fb.message, "changed_files": fb.changed_files, "cost_usd": 0.0,
            "gate_run_json": fb.run_json_path, "_diff": diff}


def _repair(t: MultiTask, config: RepairConfig, run_id: str, out: str, model: Optional[ChatModel],
            printer: Callable[[str], None]) -> Dict[str, Any]:
    task = RepairTask(repo_dir=t.repo, issue_id=t.id, title=t.title, body=t.body or t.title,
                      reproduction_test=_read(t.reproduction_test), base_ref=t.base,
                      reproduction_name=os.path.basename(t.reproduction_test))
    st = run_repair(task, config, model=model, run_id=run_id, out_root=out, printer=printer)
    status = st.final_status.value if st.final_status else "ERROR"
    fb = st.verification_result
    return {"mode": "repair", "status": status, "admitted": status == "ADMITTED", "failure_code": st.failure_code,
            "message": st.final_message, "changed_files": st.changed_files, "cost_usd": st.estimated_cost,
            "attempts": st.current_iteration, "gate_run_json": fb.run_json_path if fb else None, "_diff": st.generated_patch}


def _all_used(manifest: Manifest, t: MultiTask) -> List[str]:
    """Direct and indirect: a patched provider may itself need the patched code of the repositories it uses."""
    by_id, found = {other.id: other for other in manifest.tasks}, list(dict.fromkeys(t.uses))
    for name in found:   # grows while it is walked
        found += [n for n in dict.fromkeys(by_id[name].uses) if n not in found and n != t.id]
    return found


def _note(rows: List[Dict[str, Any]]) -> str:
    checks = [(r["id"], r["together"]) for r in rows if "together" in r]
    if not checks:
        return NOTE
    if all(c["status"] == NOT_RUN for _, c in checks):
        return f"{NOTE} The joint checks did not run, because not every repository was admitted."
    words = {COULD_NOT_RUN: "could not run, so not tested"}
    listed = "; ".join(f"{name} with the patched {', '.join(c['with'])}: {words.get(c['status'], c['status'].lower())}"
                       for name, c in checks)
    return f"Each repository was verified on its own. Joint checks: {listed}. No other combination was tested together."


def run_multi(manifest: Manifest, config: RepairConfig, out_root: str, run_id: Optional[str] = None,
              model_factory: Optional[Callable[[], ChatModel]] = None,
              printer: Callable[[str], None] = print) -> Dict[str, Any]:
    """One repository after another: a laptop has the memory for one sandbox, and free tiers limit request rates."""
    run_id = run_id or f"multi_{uuid.uuid4().hex[:10]}"
    out = os.path.join(out_root, run_id)
    os.makedirs(out)   # an earlier run is never overwritten
    rows: List[Dict[str, Any]] = []
    diffs: Dict[str, str] = {}
    spent, stop = 0.0, ""
    joint = sum(1 for t in manifest.tasks if t.uses)

    def save() -> Dict[str, Any]:
        checks = [r["together"]["status"] for r in rows if "together" in r]
        finished = len(rows) == len(manifest.tasks) and len(checks) == joint
        summary = {"run_id": run_id, "name": manifest.name, "out_dir": out, "tasks": rows,
                   "finished": finished,
                   "admitted": sum(1 for r in rows if r["admitted"]), "total": len(manifest.tasks),
                   "set_admitted": finished and all(r["admitted"] for r in rows) and all(c == PASSED for c in checks),
                   "known_cost_usd": round(spent, 4),
                   "cost_complete": all(r.get("cost_usd") is not None for r in rows if r["status"] != "SKIPPED"),
                   "note": _note(rows)}
        with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        return summary

    for t in manifest.tasks:
        if not t.patch and not stop and spent >= config.max_evaluation_cost:
            stop = f"the cost budget of ${config.max_evaluation_cost} is used up"
        if stop and not t.patch:   # a verification needs no model, so it still runs
            row: Dict[str, Any] = {"mode": "repair", "status": "SKIPPED", "admitted": False, "message": stop}
        else:
            printer(f"\n=== {t.id}: {t.title} ===")
            try:
                row = (_verify(t, config, f"{run_id}-{t.id}", out) if t.patch else
                       _repair(t, config, f"{run_id}-{t.id}", out, model_factory() if model_factory else None, printer))
            except LLMError as exc:
                row = {"mode": "repair", "status": "LLM_FAILURE", "admitted": False, "message": str(exc)[:500]}
            except Exception as exc:   # one broken repository must not hide the results of the others
                row = {"mode": "verify" if t.patch else "repair", "status": "ERROR", "admitted": False,
                       "message": f"{type(exc).__name__}: {str(exc)[:300]}"}
            spent += row.get("cost_usd") or 0.0
            if row["status"] == "LLM_FAILURE":
                stop = f"the model stopped answering at {t.id}: {row['message'][:200]}"
        diff = row.pop("_diff", "")
        if row["admitted"]:
            with open(os.path.join(out, f"{t.id}.patch"), "w", encoding="utf-8", newline="") as f:
                f.write(diff)
        rows.append({"id": t.id, "repo": t.repo, **row})
        diffs[t.id] = diff
        printer(f"{t.id}: {row['status']}")
        summary = save()   # after each task: a crash keeps the rest

    admitted = all(r["admitted"] for r in rows)
    done = {t.id: Admitted(t.repo, diffs[t.id], r.get("gate_run_json") or "") for t, r in zip(manifest.tasks, rows)}
    for t, r in zip(manifest.tasks, rows):
        if t.uses:
            names = _all_used(manifest, t)
            if admitted:
                printer(f"\n=== {t.id} with the patched {', '.join(names)} ===")
                r["together"] = check_together(done[t.id], {n: done[n] for n in names}, t.uses, config.isolation)
            else:
                r["together"] = {"with": names, "status": NOT_RUN, "message": "not every repository was admitted"}
            printer(f"{t.id} together: {r['together']['status']}")
            summary = save()
    return summary
