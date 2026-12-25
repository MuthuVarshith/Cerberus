"""
`python main.py agent ...` — the repair agent's command line.

  agent run       --repo PATH --issue "title" [--body TEXT] --repro-test PATH [--model M]
  agent evaluate  [--limit N] [--only ID ...] [--experiment-id ID]
  agent video     --repo PATH --video FILE [--note TEXT]   bug video -> report -> RED-gated test -> repair
  agent demo      scripted negative-path demo: bad patch -> REGRESSION -> feedback -> fix -> ADMITTED

Existing `python main.py` flags are unaffected.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from typing import List, Optional

from harness.docker_sandbox import ISOLATION_HOST_UNSAFE
from repair.config import RepairConfig
from repair.llm.provider import LLMError


def _config(args: argparse.Namespace) -> RepairConfig:
    if getattr(args, "provider", None):
        os.environ["LLM_PROVIDER"] = args.provider  # before from_env, so provider defaults follow it
    return RepairConfig.from_env(
        model=getattr(args, "model", None),
        max_attempts=getattr(args, "max_attempts", None),
        retrieval=None if getattr(args, "retrieval", None) in (None, "none") else args.retrieval,
        isolation=ISOLATION_HOST_UNSAFE if getattr(args, "unsafe_local_sandbox", False) else None,
        orchestrator=getattr(args, "orchestrator", None),
        # Answering a pending review needs review on, or the graph would skip the question being answered.
        review=True if (getattr(args, "review", False) or getattr(args, "review_risky", False)
                        or getattr(args, "decision", None)) else None,
        review_policy=("risky" if getattr(args, "review_risky", False)
                       else "all" if getattr(args, "review", False) or getattr(args, "decision", None) else None),
    )


def _interactive_reviewer(payload: dict):
    """approve / request changes / reject an admitted patch at the terminal; None leaves it pending."""
    if not sys.stdin.isatty():
        return None
    print("\n=== Human review: Cerberus ADMITTED this patch ===")
    print(payload.get("patch", ""))
    for reason in (payload.get("risk") or {}).get("reasons", []):
        print(f"Risk: {reason}")
    choice = input("[a]pprove / [r]equest changes / re[j]ect / [l]ater: ").strip().lower()[:1]
    if choice == "a":
        return {"decision": "approve"}
    if choice == "r":
        return {"decision": "request_changes", "comment": input("Requested changes: ")}
    if choice == "j":
        return {"decision": "reject"}
    return None


def _cmd_run(args: argparse.Namespace) -> int:
    from repair.runner import RepairTask, run_repair

    jira, issue_id, title, body, number, repro = None, f"#{args.issue_number}", args.issue, args.body, args.issue_number, ""
    if args.jira:
        from integrations.jira import JiraClient, JiraError, result_text
        try:
            jira = JiraClient()
            found = jira.issue(args.jira)
        except JiraError as exc:
            print(f"JIRA_ERROR: {exc}", file=sys.stderr)
            return 2
        issue_id, title, body, number, repro = (found.key, title or found.title, body or found.body, found.number,
                                                found.reproduction_test)
    if args.repro_test:
        with open(args.repro_test, encoding="utf-8") as f:
            repro = f.read()
    if not title or not repro.strip():
        print("Give --issue and --repro-test, or --jira KEY for an issue whose description has a Python code block "
              "with a test.", file=sys.stderr)
        return 2
    task = RepairTask(repo_dir=os.path.abspath(args.repo), issue_id=issue_id, title=title, body=body or title,
                      reproduction_test=repro, base_ref=args.base, issue_number=number,
                      reproduction_name=args.repro_path or os.path.basename(args.repro_test or ""))
    try:
        state = run_repair(task, _config(args), run_id=args.run_id, printer=print, reviewer=_interactive_reviewer)
    except LLMError as exc:
        print(f"LLM_FAILURE: {exc}", file=sys.stderr)
        return 2
    if state.final_status and state.final_status.value == "SETUP_FAILURE":
        print(f"SETUP_FAILURE: {state.final_message}", file=sys.stderr)
    if jira and args.jira_comment:
        try:
            jira.comment(args.jira, result_text(state))
        except JiraError as exc:   # the repair result stands either way
            print(f"JIRA_ERROR: the result was not posted: {exc}", file=sys.stderr)
    return 0 if state.final_status and state.final_status.value == "ADMITTED" else 1


def _cmd_video(args: argparse.Namespace) -> int:
    from repair.video.frames import VideoError
    from repair.video.pipeline import repair_from_video, reproduce_from_video

    config = _config(args)
    try:
        if args.reproduce_only:
            vr = reproduce_from_video(os.path.abspath(args.repo), args.video, config, note=args.note or "",
                                      base_ref=args.base, run_id=args.run_id, printer=print)
            print(json.dumps({"run_id": vr.run_id, "out_dir": vr.out_dir, "title": vr.report.title,
                              "reproduced": vr.repro.reproduced}, indent=2))
            return 0 if vr.repro.reproduced else 1
        summary = repair_from_video(os.path.abspath(args.repo), args.video, config, note=args.note or "",
                                    base_ref=args.base, run_id=args.run_id, printer=print,
                                    reviewer=_interactive_reviewer)
    except VideoError as exc:
        print(f"VIDEO_ERROR: {exc}", file=sys.stderr)
        return 2
    except LLMError as exc:
        print(f"LLM_FAILURE: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({k: summary[k] for k in ("run_id", "out_dir", "reproduced", "final_status", "admitted")}, indent=2))
    return 0 if summary["admitted"] else 1


def _cmd_resume(args: argparse.Namespace) -> int:
    from repair.orchestration.graph import checkpointed_task
    from repair.runner import RepairTask, checkpoint_path, run_repair

    args.orchestrator = "langgraph"
    config = _config(args)
    saved = checkpointed_task(args.run_id, checkpoint_path(config))
    if not saved:
        print(f"No checkpoint for run {args.run_id} in {checkpoint_path(config)}", file=sys.stderr)
        return 2
    task = RepairTask(**saved)
    decision = {"decision": args.decision, "comment": args.comment or ""} if args.decision else None
    try:
        state = run_repair(task, config, run_id=args.run_id, printer=print, resume=True,
                           review_decision=decision, reviewer=_interactive_reviewer)
    except LLMError as exc:
        print(f"LLM_FAILURE: {exc}", file=sys.stderr)
        return 2
    return 0 if state.final_status and state.final_status.value == "ADMITTED" else 1


def _cmd_evaluate(args: argparse.Namespace) -> int:
    from repair.evaluation import evaluate

    summary = evaluate(_config(args), limit=args.limit, only=args.only, experiment_id=args.experiment_id)
    m = summary["metrics"]
    print(json.dumps({k: m[k] for k in ("total_tasks", "successful_repairs", "fix_rate", "false_admission_rate",
                                        "total_cost", "median_repair_time")}, indent=2))
    return 0


def _cmd_incident(args: argparse.Namespace) -> int:
    from repair.incident.pipeline import IncidentError, handle_incident
    from repair.workspace import WorkspaceError

    try:
        if args.suggest:
            from repair.incident.describe import suggest
            draft = suggest(args.repo, args.log, _config(args), base_ref=args.base)
            if draft.sentence:
                print(f"Draft, not checked: {draft.sentence}\nWhy: {draft.why}\n\nIf that is right, run again with it as --note; correct it first if not.")
            else:
                print(f"{draft.status}: {draft.why}")
            return 0 if draft.sentence else 1
        s = handle_incident(args.repo, args.log, _config(args), note=args.note, base_ref=args.base, run_id=args.run_id,
                            triage_only=args.triage_only, printer=print)
    except (IncidentError, WorkspaceError) as exc:
        print(f"INCIDENT_ERROR: {exc}", file=sys.stderr)
        return 2
    except LLMError as exc:
        print(f"LLM_FAILURE: {exc}", file=sys.stderr)
        return 2
    print(f"\n{s['status']}. Report: {os.path.join(s['out_dir'], 'incident.md')}")
    return 0 if s["admitted"] or (args.triage_only and s["status"] == "TRIAGED") else 1


def _cmd_incidents(args: argparse.Namespace) -> int:
    from github.app_service import ROOT
    from github.incident_service import render_incident
    from github.run_store import RunStore

    path = os.path.join(os.environ.get("CERBERUS_DATA_DIR", os.path.join(ROOT, ".cerberus-app")), "runs.sqlite3")
    if not os.path.isfile(path):
        print(f"No incidents: {path} does not exist.", file=sys.stderr)
        return 2
    store = RunStore(path)
    if args.incident_id:
        try:
            print(render_incident(store, args.incident_id))
        except KeyError:
            print(f"No incident {args.incident_id}.", file=sys.stderr)
            return 2
        return 0
    for r in store.recent_incidents():
        issue = f"{r['repo']}#{r['issue_number']}" if r["issue_number"] else "no issue"
        print(f"{r['incident_id']}  {r['status']:<13} {r['severity']:<9} {r['occurrences']:>4}x  {issue}  {r['service']}: {r['title']}")
    return 0


def _cmd_multi(args: argparse.Namespace) -> int:
    from repair.multi import ManifestError, load_manifest, run_multi

    try:
        manifest = load_manifest(args.manifest)
    except ManifestError as exc:
        print(f"MANIFEST_ERROR: {exc}", file=sys.stderr)
        return 2
    s = run_multi(manifest, _config(args), os.path.join("artifacts", "multi"), run_id=args.run_id)
    print(f"\n{s['admitted']} of {s['total']} admitted. {s['note']}")
    print(f"Summary: {os.path.join(s['out_dir'], 'summary.json')}")
    return 0 if s["set_admitted"] else 1


def _cmd_stats(args: argparse.Namespace) -> int:
    from repair.metrics.run_stats import run_stats
    from repair.runner import DEFAULT_OUT

    print(json.dumps(run_stats(args.runs or DEFAULT_OUT), indent=2))
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    from integrations.mcp_server import CerberusMCP, serve
    from repair.runner import DEFAULT_OUT

    serve(CerberusMCP(root=args.root, runs_dir=args.runs or DEFAULT_OUT))
    return 0


def demo_scenario(work_dir: str):
    """iv-04's regressing candidate, then iv-01's correct candidate, for the same benchmark bug."""
    from evaluation.benchmark import build_repo, load_instances, ops_diff
    from repair.runner import RepairTask

    insts = {i.id: i for i in load_instances()}
    good, bad = insts["iv-01"], insts["iv-04"]
    repo = build_repo(good, os.path.join(work_dir, "intervals"))
    bad_diff = ops_diff(repo, bad.candidate, "iv-04 candidate")
    good_diff = ops_diff(repo, good.candidate, "iv-01 candidate")
    task = RepairTask(repo_dir=repo, issue_id=f"#{good.issue['number']}", title=good.issue["title"],
                      body=good.issue["body"], reproduction_test=good.reproduction_test, issue_number=good.issue["number"])
    return task, bad_diff, good_diff


def scripted_demo_model(bad_diff: str, good_diff: str):
    from repair.llm.fake import FakeChatModel, call, respond
    from repair.tools.base import REPRO_TEST_PATH

    return FakeChatModel([
        respond(call("read_test", path=REPRO_TEST_PATH), call("search_code", query="def merge")),
        respond(call("apply_patch", diff=bad_diff), call("run_test", target=REPRO_TEST_PATH)),
        respond(call("submit_patch", root_cause="Scripted bad patch: fixes the containment case but changes merging of touching intervals.")),
        respond(call("reset_workspace"), call("apply_patch", diff=good_diff), call("run_test", target=REPRO_TEST_PATH)),
        respond(call("submit_patch", root_cause="Scripted correct patch: keep the larger end when an interval contains a later one.")),
    ], model="scripted-demo")


def _cmd_demo(args: argparse.Namespace) -> int:
    from repair.runner import run_repair

    print("SCRIPTED DEMO: the model is a fixed script (no LLM). The Cerberus gate runs for real.\n")
    with tempfile.TemporaryDirectory(prefix="cerberus_agent_demo_") as tmp:
        task, bad, good = demo_scenario(tmp)
        state = run_repair(task, _config(args), model=scripted_demo_model(bad, good), run_id=args.run_id, printer=print)
    return 0 if state.final_status and state.final_status.value == "ADMITTED" else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py agent", description="Cerberus repair agent")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--provider", choices=["anthropic", "gemini", "openrouter", "local", "openai-compatible"], help="Default: LLM_PROVIDER or gemini")
        sp.add_argument("--model", help="Model id (default: LLM_MODEL, else gemini-3.8-flash / claude-sonnet-5-5)")
        sp.add_argument("--max-attempts", type=int, help="Gate submissions (default: MAX_ATTEMPTS or 3)")
        sp.add_argument("--retrieval", choices=["none", "bm25", "hybrid-bge-small", "hybrid-jina-code"],
                        help="Offer the retrieve_code tool with this retriever (default: RETRIEVAL or none)")
        sp.add_argument("--unsafe-local-sandbox", action="store_true",
                        help="Run repository code on the host (trusted fixtures only)")
        sp.add_argument("--orchestrator", choices=["loop", "langgraph"],
                        help="loop (Phase 1, default) or langgraph (Phase 3 graph); default: ORCHESTRATOR or loop")

    r = sub.add_parser("run", help="Repair one issue")
    r.add_argument("--repo", required=True)
    r.add_argument("--issue", help="Issue title / one-line description (required without --jira)")
    r.add_argument("--jira", metavar="KEY", help="Read the issue from Jira, e.g. SHOP-123 (needs JIRA_* variables)")
    r.add_argument("--jira-comment", action="store_true", help="With --jira: post the result as a comment on the issue")
    r.add_argument("--body", default="", help="Issue body")
    r.add_argument("--issue-number", type=int, default=1)
    r.add_argument("--repro-path", default="", help="Where that test belongs in the repository (not for Python; default: beside the existing tests)")
    r.add_argument("--repro-test", help="Reproduction test file Cerberus holds the patch to (required unless the "
                                          "Jira issue contains one)")
    r.add_argument("--base", help="Base commit (default: HEAD)")
    r.add_argument("--run-id")
    r.add_argument("--review", action="store_true", help="langgraph: pause admitted patches for human approval")
    r.add_argument("--review-risky", action="store_true",
                   help="langgraph: pause only when the risk rules flag the admitted patch (repair/risk.py)")
    common(r)
    r.set_defaults(func=_cmd_run)

    e = sub.add_parser("evaluate", help="Run the Phase 1 agent evaluation")
    e.add_argument("--dataset", default="phase1-v1", choices=["phase1-v1"])
    e.add_argument("--limit", type=int)
    e.add_argument("--only", nargs="*")
    e.add_argument("--experiment-id")
    common(e)
    e.set_defaults(func=_cmd_evaluate)

    v = sub.add_parser("video", help="Repair a bug shown in a screen recording (free models only)")
    v.add_argument("--repo", required=True)
    v.add_argument("--video", required=True, help="Screen recording of the bug (.mp4, .mov, .webm, ...)")
    v.add_argument("--note", default="", help="Optional one-line note from the reporter")
    v.add_argument("--base", help="Base commit (default: HEAD)")
    v.add_argument("--run-id")
    v.add_argument("--reproduce-only", action="store_true",
                   help="Stop after the RED-gated reproduction test (no repair)")
    common(v)
    v.set_defaults(func=_cmd_video)

    i = sub.add_parser("incident", help="Reproduce and repair the most frequent crash in a production log")
    i.add_argument("--repo", required=True)
    i.add_argument("--log", required=True, help="Log file (plain text or JSON lines)")
    i.add_argument("--base", help="The deployed commit (default: HEAD)")
    i.add_argument("--note", default="", help="Context for the model. When the log has no crash: what the code should "
                   "do, naming the function or file")
    i.add_argument("--suggest", action="store_true", help="When the log has no crash: have the model draft a --note from the "
                   "log and the code, print it and stop")
    i.add_argument("--triage-only", action="store_true", help="Group the crashes and stop: no model call, no sandbox")
    i.add_argument("--run-id")
    common(i)
    i.set_defaults(func=_cmd_incident)

    il = sub.add_parser("incidents", help="List incidents opened from alerts, or print one incident's report")
    il.add_argument("incident_id", nargs="?")
    il.set_defaults(func=_cmd_incidents)

    mu = sub.add_parser("multi", help="Repair or verify several repositories listed in a JSON manifest")
    mu.add_argument("manifest")
    mu.add_argument("--run-id")
    common(mu)
    mu.set_defaults(func=_cmd_multi)

    rs = sub.add_parser("resume", help="Resume a langgraph run (failed, interrupted or awaiting review) by run id")
    rs.add_argument("run_id")
    rs.add_argument("--decision", choices=["approve", "request_changes", "reject"], help="Answer a pending human review")
    rs.add_argument("--comment", help="Reviewer comment (request_changes)")
    rs.add_argument("--review", action="store_true", help="Keep human review on for later admissions")
    rs.add_argument("--review-risky", action="store_true", help="Keep review on for later risky admissions only")
    common(rs)
    rs.set_defaults(func=_cmd_resume)

    st = sub.add_parser("stats", help="Success rate, cost per fix and attempts over the saved repair runs")
    st.add_argument("--runs", help="Directory to read (default: artifacts/repair)")
    st.set_defaults(func=_cmd_stats)

    m = sub.add_parser("mcp", help="Serve the gate and run records to an MCP client over stdio")
    m.add_argument("--root", required=True, help="Only repositories inside this directory can be verified")
    m.add_argument("--runs", help="Directory with run records (default: artifacts/repair)")
    m.set_defaults(func=_cmd_mcp)

    d = sub.add_parser("demo", help="Scripted negative-path demo against the real gate")
    d.add_argument("--run-id")
    common(d)
    d.set_defaults(func=_cmd_demo)
    return p


def _load_dotenv() -> None:
    """Read autonomous-pr-fixer/.env (git-ignored) without overriding variables already set."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if not os.path.isfile(path):
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - python-dotenv is in requirements.txt
        return
    load_dotenv(path, override=False)


def _use_project_tempdir() -> Optional[str]:
    """Keep sandbox workspaces out of %TEMP%; return the previous `tempfile.tempdir`.

    On Windows a temp cleaner deleted a live agent workspace mid-run (files the agent had just
    read came back NOT_FOUND). Every Sandbox and gate run in this process creates its temporary
    directories through `tempfile`, so pointing `tempfile.tempdir` at artifacts/tmp moves them
    without changing harness/. CERBERUS_TMPDIR overrides the location.
    """
    previous = tempfile.tempdir
    root = os.environ.get("CERBERUS_TMPDIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "artifacts", "tmp")
    os.makedirs(root, exist_ok=True)
    tempfile.tempdir = root
    return previous


def main(argv: Optional[List[str]] = None) -> int:
    _load_dotenv()
    previous_tempdir = _use_project_tempdir()
    try:
        args = build_parser().parse_args(argv)
        return args.func(args)
    finally:
        # tempfile.tempdir is process-global. Restore it so an in-process caller (main.py, the
        # test suite) does not keep creating later temporary directories under artifacts/tmp.
        tempfile.tempdir = previous_tempdir
