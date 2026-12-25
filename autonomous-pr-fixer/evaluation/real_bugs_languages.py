"""
Real bugs from open-source Java and C# libraries, each fixed upstream after the evaluated model was released.

    python -m evaluation.real_bugs_languages --select DIR --out candidates.json          # DIR/<language>/<library>: bare clones
    python -m evaluation.real_bugs_languages --validate candidates.json --out cases.json # the gate judges the upstream fix (no model)
    python -m evaluation.real_bugs_languages --only ID [ID ...] --experiment-id NAME     # let the agent repair them

As in real_bugs.py, a case is one upstream fix commit, the issue is its subject line, the agent never sees the fix, and
the repository gets a .cerberus.yml that allows changes in the top folder of the fixed files. Two things differ. The
reproduction test is the project's whole test file as it is after the fix, because that is the form Cerberus takes for
these languages. The gate therefore already runs every upstream test, and there is no independent hidden check: it is
recorded as not measured, and an admitted patch has to be read by a person.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence

from evaluation.external_repos import _git, _write
from evaluation.real_bugs import ROOT, fetch, fix_diff, issue_title
from harness.languages import PACKS
from repair.evaluation import EvalTask
from repair.metrics.repair_metrics import NOT_MEASURED
from repair.runner import RepairTask

CASES = os.path.join(ROOT, "evaluation", "real_bugs_data", "cases-java-csharp.json")
DATASET = "real-bugs-java-csharp-v1"
SINCE = "2026-01-01"
PER_LIBRARY, MAX_SOURCES, MAX_LINES, MAX_TEST_BYTES = 3, 3, 60, 40_000
_FIX = re.compile(r"\bfix(e[sd])?\b", re.I)
_DOCS = re.compile(r"\.(md|txt|rst|adoc)$|(^|/)(changes\.xml|CHANGE[^/]*|RELEASE[^/]*)$", re.I)


def candidates(repo: str, language: str) -> List[Dict[str, Any]]:
    """The newest fixes of one library that are small enough, newest first. Runs no repository code."""
    pack, found = PACKS[language], []  # type: ignore[var-annotated]
    url = _git(repo, "remote", "get-url", "origin").strip().removesuffix(".git")
    for line in _git(repo, "log", "--no-merges", f"--since={SINCE}", "--format=%H %P %cs").splitlines():
        parts = line.split(" ")
        if len(found) == PER_LIBRARY or len(parts) != 3:
            continue
        commit, parent, date = parts
        title = issue_title(_git(repo, "log", "-1", "--format=%B", commit))
        if not _FIX.search(title):
            continue
        rows = [r.split("\t", 1) for r in _git(repo, "diff-tree", "-r", "--no-renames", "--no-commit-id", "--name-status", commit).splitlines()]
        code = [(s, f) for s, f in rows if not _DOCS.search(f)]
        tests = [(s, f) for s, f in code if f.endswith(pack.extensions) and pack.is_test_path(f) and not pack.is_test_setup(f)]
        sources = [f for s, f in code if f.endswith(pack.extensions) and not pack.is_test_path(f) and not pack.is_generated(f)]
        if len(tests) != 1 or tests[0][0] == "D" or not 1 <= len(sources) <= MAX_SOURCES or len(code) != len(sources) + 1:
            continue
        counts = [r.split("\t")[:2] for r in _git(repo, "diff", "--numstat", "--no-renames", parent, commit, "--", *sources).splitlines()]
        lines = sum(int(n) for row in counts for n in row if n != "-")
        if lines > MAX_LINES or int(_git(repo, "cat-file", "-s", f"{commit}:{tests[0][1]}")) > MAX_TEST_BYTES:
            continue
        name = re.sub(r"[^a-z0-9]+", "-", url.rsplit("/", 1)[1].lower())
        found.append({"id": f"{name}-{commit[:7]}", "language": language, "url": url, "date": date, "title": title, "base_commit": parent,
                      "fix_commit": commit, "source_files": sources, "test_path": tests[0][1], "changed_lines": lines})
    return found


def configure(repo: str, case: Dict[str, Any]) -> str:
    """Commit a .cerberus.yml on top of the base commit; returns the new base."""
    tops = sorted({f.split("/")[0] + "/**" if "/" in f else f for f in case["source_files"]})
    _write(os.path.join(repo, ".cerberus.yml"), "\n".join(["version: 1", "scope:", "  allowed_paths:", *(f"    - {json.dumps(t)}" for t in tops), ""]))
    _git(repo, "add", "-f", ".cerberus.yml")
    _git(repo, "-c", "user.name=Cerberus", "-c", "user.email=cerberus@localhost", "commit", "--quiet", "--no-verify", "-m", "Configure Cerberus")
    return _git(repo, "rev-parse", "HEAD").strip()


def load_cases(only: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    with open(CASES, encoding="utf-8") as f:
        cases = json.load(f)["cases"]
    unknown = set(only or ()) - {c["id"] for c in cases}
    if unknown:
        raise SystemExit(f"unknown case(s): {', '.join(sorted(unknown))}")
    return [c for c in cases if not only or c["id"] in only]


def build_tasks(cases: Sequence[Dict[str, Any]], work: str) -> List[EvalTask]:
    tasks = []
    for case in cases:
        repo = fetch(case, os.path.join(work, case["id"]))
        base = configure(repo, case)
        tasks.append(EvalTask(
            task_id=case["id"], source=f"{case['url']} @ {case['base_commit'][:12]} (upstream fix {case['fix_commit'][:12]}, {case['date']})",
            task=RepairTask(repo_dir=repo, issue_id=case["id"], title=case["title"], body=case["title"],
                            reproduction_test=_git(repo, "show", f"{case['fix_commit']}:{case['test_path']}"), base_ref=base,
                            reproduction_name=case["test_path"]),
            ground_truth_files=case["source_files"], hidden_check=lambda diff: NOT_MEASURED))
    return tasks


def validate(case: Dict[str, Any], work: str) -> Dict[str, Any]:
    """The case, or the case with `rejected` saying why the gate does not admit the upstream fix."""
    import main
    from agents.patch_sources import DiffPatchSource
    from harness.scope_gate import default_scope_patterns

    os.environ["RUN_ARTIFACTS_DIR"] = os.path.join(work, "gate")
    os.makedirs(os.environ["RUN_ARTIFACTS_DIR"], exist_ok=True)
    try:
        repo = fetch(case, os.path.join(work, case["id"]))
        test, base = _git(repo, "show", f"{case['fix_commit']}:{case['test_path']}"), configure(repo, case)
        with open(os.path.join(work, "gate", case["id"] + ".log"), "w", encoding="utf-8") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            main.run_pipeline(repo_dir=repo, issue_number=1, issue_title=case["title"], issue_body=case["title"], repro_test_code=test,
                              repro_test_name=case["test_path"], patch_source=DiffPatchSource([fix_diff(repo, case)], name="upstream fix"),
                              run_id=case["id"], base_ref=base)
        with open(os.path.join(work, "gate", case["id"], "run.json"), encoding="utf-8") as f:
            record = json.load(f)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return {**case, "rejected": " ".join(f"{type(exc).__name__}: {exc}".split())[:300]}
    if record.get("final_state") != "ADMITTED":
        refusal = record.get("refusal") or {}
        return {**case, "rejected": " ".join(f"{record.get('final_state')} {refusal.get('code') or ''}: {refusal.get('message') or record.get('error_message') or ''}".split())[:300]}
    localized = [f for f in (record.get("blast_radius") or {}).get("allowed_files") or [] if not f.startswith("pattern:")]
    folders = [p.rstrip("*") for f in localized for p in default_scope_patterns(f)]
    return {**case, "default_scope": all(f in localized or f.startswith(tuple(folders)) for f in case["source_files"])}


def _validate_library(job: Any) -> List[Dict[str, Any]]:
    checked: List[Dict[str, Any]] = []
    for case in job[0]:
        checked.append(validate(case, job[1]))
        print(checked[-1]["id"], checked[-1].get("rejected", "USABLE"), flush=True)
        if "rejected" not in checked[-1]:
            break
    return checked


def main_cli(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--select", metavar="DIR")
    parser.add_argument("--validate", metavar="CANDIDATES")
    parser.add_argument("--out", default="cases.json")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--only", nargs="+", metavar="ID")
    parser.add_argument("--experiment-id")
    parser.add_argument("--work", default=os.path.join(ROOT, "artifacts", "real-bugs-languages"))
    args = parser.parse_args(argv)
    if args.select:
        clones = [(os.path.join(args.select, language, name), language)
                  for language in sorted(os.listdir(args.select)) if language in PACKS for name in sorted(os.listdir(os.path.join(args.select, language)))]
        with ThreadPoolExecutor(16) as threads:  # each clone downloads the few files it needs
            found = list(threads.map(lambda clone: candidates(*clone), clones))
        # A fixed order that nobody chose, in case only the first ones can be run.
        found = sorted(filter(None, found), key=lambda cases: (cases[0]["language"], hashlib.sha256(cases[0]["url"].encode()).hexdigest()))
        _write(args.out, json.dumps(found, indent=1) + "\n")
        return 0
    if args.validate:
        with open(args.validate, encoding="utf-8") as f:
            jobs = [(cases, args.work) for cases in json.load(f)]
        with ProcessPoolExecutor(args.workers) as pool:
            checked = [c for cases in pool.map(_validate_library, jobs) for c in cases]
        _write(args.out, json.dumps({"cases": [c for c in checked if "rejected" not in c], "rejected_candidates": [c for c in checked if "rejected" in c]}, indent=1) + "\n")
        return 0

    from repair.config import RepairConfig
    from repair.evaluation import evaluate

    evaluate(RepairConfig.from_env(), tasks=build_tasks(load_cases(args.only), os.path.join(args.work, "agent")), experiment_id=args.experiment_id, dataset=DATASET)
    return 0


if __name__ == "__main__":
    sys.exit(main_cli())
