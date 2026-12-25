"""Does the gate admit real fixes of projects in one language? Its false refusals, measured on their history.

    python evaluation/language_history.py --language javascript --clones DIR --output results/javascript/history [--per-project 4]

For each clone in DIR, the newest commits are taken whose title starts with "fix" and which change one or two source
files and exactly one test file. The gate gets the commit before the fix, the project's own test file as it is after
the fix, and the source part of the fix. No model takes part, so this says nothing about how well one writes fixes,
and nothing about wrong patches.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any, Dict, Iterator, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from harness.languages import PACKS

MAX_COMMITS, MAX_FILES = 400, 6


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def cases(clones: str, per_project: int, language: str) -> Iterator[Dict[str, Any]]:
    pack = PACKS[language]
    for name in sorted(os.listdir(clones)):
        repo, taken = os.path.join(clones, name), 0
        for line in git(repo, "log", "--no-merges", "--format=%H %s", f"-{MAX_COMMITS}").splitlines():
            commit, _, title = line.partition(" ")
            if taken == per_project:
                break
            if not title.lower().startswith("fix"):
                continue
            files = [row.split("\t", 1) for row in git(repo, "diff-tree", "-r", "--no-renames", "--no-commit-id", "--name-status", commit).splitlines()]
            source = [f for _, f in files if f.endswith(pack.extensions) and not pack.is_test_path(f) and not pack.is_generated(f)]
            tests = [(status, f) for status, f in files if f.endswith(pack.extensions) and pack.is_test_path(f) and not pack.is_test_setup(f)]
            if 1 <= len(source) <= 2 and len(tests) == 1 and tests[0][0] != "D" and len(files) <= MAX_FILES:
                taken += 1
                yield {"project": name, "commit": commit, "title": title, "source": source, "test": tests[0][1]}


def run(job: Tuple[str, str, Dict[str, Any]]) -> Dict[str, Any]:
    clones, out, case = job
    import main
    from agents.patch_sources import DiffPatchSource

    repo, commit, started = os.path.join(clones, case["project"]), case["commit"], time.monotonic()
    run_id = f"{case['project'].replace('.', '-')}-{commit[:8]}"
    os.environ["RUN_ARTIFACTS_DIR"] = os.path.join(out, "runs")
    os.makedirs(os.environ["RUN_ARTIFACTS_DIR"], exist_ok=True)
    with open(os.path.join(out, "runs", f"{run_id}.log"), "w", encoding="utf-8") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            main.run_pipeline(
                repo_dir=repo, issue_number=1, issue_title=case["title"], issue_body=case["title"] + "\n" + " ".join(case["source"]),
                repro_test_code=git(repo, "show", f"{commit}:{case['test']}"), repro_test_name=case["test"],
                patch_source=DiffPatchSource([git(repo, "diff", "--no-color", "--no-renames", f"{commit}^", commit, "--", *case["source"])], name="real fix"),
                run_id=run_id, base_ref=git(repo, "rev-parse", f"{commit}^").strip())
        except Exception as exc:  # recorded in run.json as ERROR
            print(repr(exc))
    try:
        with open(os.path.join(out, "runs", run_id, "run.json"), encoding="utf-8") as f:
            result = json.load(f)
    except (OSError, ValueError):
        result = {"final_state": "NO_RESULT"}
    refusal = result.get("refusal") or {}
    return {**case, "decision": result["final_state"], "refusal_code": refusal.get("code"),
            "message": (refusal.get("message") or result.get("error_message") or "")[:600], "seconds": round(time.monotonic() - started)}


def main_cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--language", required=True, choices=sorted(PACKS))
    parser.add_argument("--clones", required=True, help="Directory of Git clones with enough history")
    parser.add_argument("--output", required=True)
    parser.add_argument("--per-project", type=int, default=4)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    clones, out = os.path.abspath(args.clones), os.path.abspath(args.output)
    os.makedirs(out, exist_ok=True)
    jobs = [(clones, out, case) for case in cases(clones, args.per_project, args.language)]
    code = git(os.path.dirname(os.path.abspath(__file__)), "describe", "--always", "--dirty", "--abbrev=12").strip()
    rows = []
    with ProcessPoolExecutor(args.workers) as pool:
        for future in as_completed([pool.submit(run, job) for job in jobs]):
            rows.append(future.result())
            print(len(rows), "of", len(jobs), rows[-1]["project"], rows[-1]["commit"][:8], rows[-1]["decision"], rows[-1]["refusal_code"], rows[-1]["message"][:160], flush=True)
            with open(os.path.join(out, "results.json"), "w", encoding="utf-8") as f:
                json.dump({"language": args.language, "code": code, "admitted": sum(r["decision"] == "ADMITTED" for r in rows), "total": len(rows),
                           "cases": sorted(rows, key=lambda r: (r["project"], r["commit"]))}, f, indent=2)
                f.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_cli())
