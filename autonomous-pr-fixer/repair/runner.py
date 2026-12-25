"""One repair run end to end: workspace, gate adapter, agent, artifacts."""
from __future__ import annotations

import logging
import os
import subprocess
import uuid
from dataclasses import dataclass
from typing import Callable, Optional

from harness.docker_sandbox import SandboxError
from repair.agent import Printer, RepairAgent
from repair.config import RepairConfig
from repair.llm.provider import ChatModel, create_model, require_free_model
from repair.observability.langfuse import Tracer, create_tracer
from repair.state import FinalStatus, RepairState
from repair.verification.adapter import CerberusGate
from repair.workspace import WorkspaceError, open_workspace

DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "artifacts", "repair")


@dataclass
class RepairTask:
    repo_dir: str
    issue_id: str
    title: str
    body: str
    reproduction_test: str
    base_ref: Optional[str] = None
    issue_number: int = 1
    reproduction_name: str = ""  # file name or repository path the test came with; its extension says the language


def _head(repo_dir: str, ref: Optional[str]) -> str:
    try:
        res = subprocess.run(["git", "rev-parse", ref or "HEAD"], cwd=repo_dir, capture_output=True, text=True)
    except OSError:  # missing or unusable checkout; the workspace step reports it as SETUP_FAILURE
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def task_dict(task: RepairTask) -> dict:
    return {"repo_dir": task.repo_dir, "issue_id": task.issue_id, "title": task.title, "body": task.body,
            "reproduction_test": task.reproduction_test, "base_ref": task.base_ref, "issue_number": task.issue_number,
            "reproduction_name": task.reproduction_name}


def checkpoint_path(config: RepairConfig, out_root: str = DEFAULT_OUT) -> str:
    return config.checkpoint_db or os.path.join(out_root, "langgraph-checkpoints.sqlite")


def run_repair(task: RepairTask, config: RepairConfig, model: Optional[ChatModel] = None,
               tracer: Optional[Tracer] = None, run_id: Optional[str] = None, out_root: str = DEFAULT_OUT,
               printer: Optional[Printer] = None, resume: bool = False, review_decision: Optional[dict] = None,
               reviewer: Optional[Callable[[dict], Optional[dict]]] = None) -> RepairState:
    """config.orchestrator selects the Phase 1 loop (default) or the LangGraph graph. `resume`,
    `review_decision` and `reviewer` apply to langgraph only (resume by run id from its checkpoint)."""
    run_id = run_id or f"repair_{uuid.uuid4().hex[:10]}"
    out_dir = os.path.join(out_root, run_id)
    state = RepairState(run_id=run_id, repository=os.path.abspath(task.repo_dir), commit_sha=_head(task.repo_dir, task.base_ref),
                        issue_id=task.issue_id, issue_title=task.title, issue_description=task.body,
                        max_iterations=config.max_attempts, model=config.model)
    if model is None:
        require_free_model(config.provider, config.model)
        model = create_model(config.provider, config.model, config.effort, config.server_fallbacks, config.min_seconds_between_calls,
                             temperature=config.temperature, seed=config.seed)  # raises LLMError without a key
    try:
        sandbox = open_workspace(task.repo_dir, task.reproduction_test, base_ref=task.base_ref,
                                 isolation=config.isolation, timeout_sec=config.tool_timeout_seconds,
                                 test_name=task.reproduction_name)
    except Exception as exc:  # workspace errors, sandbox errors, git timeouts: this task fails, the caller continues
        exc = exc if isinstance(exc, (WorkspaceError, SandboxError)) else RuntimeError(f"{type(exc).__name__}: {exc}")
        state.final_status = FinalStatus.SETUP_FAILURE
        state.final_message = str(exc)[:500]
        os.makedirs(out_dir, exist_ok=True)
        if not (resume and os.path.exists(os.path.join(out_dir, "agent_run.json"))):
            with open(os.path.join(out_dir, "agent_run.json"), "w", encoding="utf-8") as f:
                f.write(state.model_dump_json(indent=2))
        return state
    gate = CerberusGate(repo_dir=task.repo_dir, issue_number=task.issue_number, issue_title=task.title,
                        issue_body=task.body, reproduction_test=task.reproduction_test, base_ref=task.base_ref,
                        artifacts_dir=os.path.join(out_dir, "gate"), isolation=config.isolation,
                        reproduction_name=task.reproduction_name)
    # Structured JSON log lines for this run go to <out_dir>/agent.log only.
    repair_logger = logging.getLogger("cerberus.repair")
    repair_logger.setLevel(logging.INFO)
    repair_logger.propagate = False
    os.makedirs(out_dir, exist_ok=True)
    handler = logging.FileHandler(os.path.join(out_dir, "agent.log"), encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    repair_logger.addHandler(handler)
    try:
        agent = RepairAgent(model, gate, sandbox, config, tracer=tracer or create_tracer(),
                            printer=printer, out_dir=out_dir)
        agent.ctx.repository, agent.ctx.run_id = state.repository, run_id
        agent.ctx.history_dir = out_root if config.repair_history else None
        if config.orchestrator == "langgraph":
            from repair.orchestration.graph import run_graph
            return run_graph(agent, state, task_dict(task), checkpoint_path(config, out_root), resume=resume,
                             decision=review_decision, reviewer=reviewer)
        return agent.run(state, task.reproduction_test)
    finally:
        repair_logger.removeHandler(handler)
        handler.close()
        sandbox.destroy()
