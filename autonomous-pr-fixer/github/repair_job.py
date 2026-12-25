"""
Subprocess entry point for one issue-triggered repair: a single call to the frozen
`repair.interface.run_repair`, with the RepairResult written as JSON.

    python -m github.repair_job --spec SPEC.json --result RESULT.json

The spec file carries the issue text, so issue content never reaches argv. No GitHub
credential is given to this process; it needs only the model settings (server env/.env).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from typing import Any, Dict, List, Optional

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _load_dotenv() -> None:
    path = os.path.join(ROOT, ".env")
    if os.path.isfile(path):
        try:
            from dotenv import load_dotenv
        except ImportError:
            return
        load_dotenv(path, override=False)


def _write(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="github.repair_job")
    parser.add_argument("--spec", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    with open(args.spec, encoding="utf-8") as f:
        spec = json.load(f)
    _load_dotenv()
    if spec.get("tmp_dir"):
        os.makedirs(spec["tmp_dir"], exist_ok=True)
        tempfile.tempdir = spec["tmp_dir"]

    from github.pr_publisher import redact_secrets
    from repair.interface import RepairConfig, RepairTask, run_repair

    failure = {"run_id": spec["run_id"], "admitted": False, "repository": spec["repo_dir"],
               "issue_id": f"#{spec['issue_number']}"}
    try:
        if spec.get("suggest"):
            from repair.incident.describe import suggest
            draft = suggest(spec["repo_dir"], spec["incident_log_path"], RepairConfig.from_env(), base_ref=spec["base_sha"])
            _write(args.result, {"run_id": spec["run_id"], "final_status": draft.status, "sentence": redact_secrets(draft.sentence),
                                 "why": redact_secrets(draft.why), "files": draft.files})
            return 0
        with open(spec["repro_test_path"], encoding="utf-8") as f:
            repro = f.read()
        written = not repro.strip()
        config = RepairConfig.from_env()
        retrieval = (spec.get("retrieval") or "none").lower()
        config = config.model_copy(update={"retrieval": None if retrieval == "none" else retrieval})
        if not repro.strip() and spec.get("video_path"):
            from repair.video.pipeline import reproduce_from_video
            vr = reproduce_from_video(spec["repo_dir"], spec["video_path"], config, note=spec["issue_body"][:2000],
                                      base_ref=spec["base_sha"], run_id=f"{spec['run_id']}-video",
                                      out_root=spec["out_root"])
            if not vr.repro.reproduced:
                _write(args.result, {**failure, "final_status": "NOT_REPRODUCED", "failure_code": vr.repro.refusal_code,
                                     "message": "Cerberus could not write a reproduction test from the bug video "
                                                f"that the RED gate accepts: {vr.repro.message}"[:1000]})
                return 1
            repro = vr.repro.test_code
            spec["issue_body"] = vr.report.as_issue_body(spec["issue_body"][:2000])
        if not repro.strip() and spec.get("incident_log_path"):
            from repair.incident.pipeline import NAME_THE_CODE, bug_report, described_report, reproduce, triage
            said = str(spec.get("expected") or "")
            group = triage(spec["repo_dir"], spec["incident_log_path"], spec["base_sha"])["_chosen"]
            outcome = None
            if group is not None:
                report = bug_report(group)
                outcome = reproduce(spec["repo_dir"], spec["base_sha"], report, config, note=said)
            else:
                described = described_report(spec["repo_dir"], spec["base_sha"], spec["incident_log_path"], said) if said else None
                if described is not None:
                    report = described
                    outcome = reproduce(spec["repo_dir"], spec["base_sha"], report, config)
            if outcome is None or not outcome.reproduced:
                why = (outcome.message if outcome else f"the comment names no code on the default branch. {NAME_THE_CODE}" if said
                       else "the crashing code is not on the default branch")
                failed = outcome is not None and outcome.refusal_code == "LLM_FAILURE"
                _write(args.result, {**failure, "final_status": "LLM_FAILURE" if failed else "NOT_REPRODUCED",
                                     "failure_code": outcome.refusal_code if outcome else None,
                                     "message": redact_secrets("Cerberus could not write a reproduction test from the alert "
                                                               f"that the RED gate accepts: {why}")[:1000]})
                return 1
            repro = outcome.test_code
            spec["issue_title"], spec["issue_body"] = report.title, report.as_issue_body()
        task = RepairTask(repo_dir=spec["repo_dir"], issue_id=f"#{spec['issue_number']}", title=spec["issue_title"],
                          body=spec["issue_body"] or spec["issue_title"], reproduction_test=repro,
                          base_ref=spec["base_sha"], issue_number=int(spec["issue_number"]),
                          reproduction_name=os.path.basename(spec["repro_test_path"]))
        result = run_repair(task, config, run_id=spec["run_id"], out_root=spec["out_root"])
    except Exception as exc:
        status = "LLM_FAILURE" if type(exc).__name__ == "LLMError" else "ERROR"
        _write(args.result, {**failure, "final_status": status,
                             "message": redact_secrets(f"{type(exc).__name__}: {exc}")[:1000]})
        return 1
    # A person who approves the patch has to see what it was held to, when a model wrote that.
    _write(args.result, {**result.model_dump(), **({"written_test": repro} if written else {})})
    return 0 if result.admitted else 1


if __name__ == "__main__":
    sys.exit(main())
