"""
Real bugs from open-source libraries, each fixed upstream after the evaluated model was released.

    python -m evaluation.real_bugs --validate candidates.json --out cases.json   # build the case list (no model)
    python -m evaluation.real_bugs --only ID [ID ...] --experiment-id NAME       # let the agent repair them

A case is one upstream fix commit. The agent gets the code before the fix, the commit's subject line as the issue, and
the upstream tests that fail before the fix and pass after it as the reproduction test. It never sees the fix.
Validation keeps a candidate only if those tests exist and the gate admits the upstream fix itself.
Each project gets a generated .cerberus.yml, as a user would write one: how to install its test dependencies and that any
source file may change. The case records whether Cerberus would have managed without it: `default_setup` (the upstream
test file runs after the automatic setup) and `default_scope` (the fixed files are the one file the gate localizes).
Hidden check: every test of the upstream test file that passes with the upstream fix passes with the agent's patch.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence

from evaluation.external_repos import _git, _write
from evaluation.swebench_tasks import ExtractionError, build_reproduction_test
from repair.evaluation import EvalTask
from repair.metrics.repair_metrics import NOT_MEASURED, Measured
from repair.runner import RepairTask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES = os.path.join(ROOT, "evaluation", "real_bugs_data", "cases.json")
DATASET = "real-bugs-v1"
GATE_TIMEOUT_SECONDS = 1500


def fetch(case: Dict[str, Any], dest: str) -> str:
    """Only the two pinned commits, with the one before the fix checked out. Runs no repository code."""
    if not os.path.isdir(os.path.join(dest, ".git")):
        os.makedirs(dest)
        _git(dest, "init", "--quiet")
        _git(dest, "config", "core.autocrlf", "false")
    _git(dest, "fetch", "--quiet", "--depth", "1", case["url"], case["base_commit"], case["fix_commit"])
    _git(dest, "checkout", "--quiet", "--detach", "--force", case["base_commit"])
    return dest


def _setup_commands(repo: str) -> List[str]:
    """Install the project with its test extras, test dependency groups (PEP 735) and test requirement files."""
    import shlex
    import tomllib

    try:
        with open(os.path.join(repo, "pyproject.toml"), "rb") as f:
            data = tomllib.load(f)
    except OSError:
        data = {}
    groups = {re.sub(r"[-_.]+", "-", k).lower(): v for k, v in (data.get("dependency-groups") or {}).items()}

    def expand(name: str) -> List[str]:
        items = groups.get(re.sub(r"[-_.]+", "-", name).lower(), [])
        return [r for i in items for r in ([i] if isinstance(i, str) else expand(i.get("include-group", "")))]

    def pick(names: Any) -> List[str]:
        return [n for n in ("test", "tests", "testing") if n in names] or [n for n in ("dev",) if n in names]

    extras = pick((data.get("project") or {}).get("optional-dependencies") or {})
    commands = [f'python -m pip install -e ".[{",".join(extras)}]"' if extras else "python -m pip install -e ."]
    needs = list(dict.fromkeys(r for g in pick(groups) for r in expand(g)))
    if needs:
        commands.append("python -m pip install " + " ".join(shlex.quote(r) for r in needs))
    return commands + [f"python -m pip install -r {f}" for f in
                       ("requirements-dev.txt", "requirements-test.txt", "dev-requirements.txt", "test-requirements.txt")
                       if os.path.isfile(os.path.join(repo, f))]


def configure(repo: str, case: Dict[str, Any]) -> str:
    """Commit a .cerberus.yml on top of the base commit; returns the new base."""
    tops = sorted({f.split("/")[0] + "/**" if "/" in f else f for f in case["source_files"]})
    lines = ["version: 1", "setup:", *(f"  - {json.dumps(c)}" for c in _setup_commands(repo)),
             "scope:", "  allowed_paths:", *(f"    - {json.dumps(t)}" for t in tops), ""]
    _write(os.path.join(repo, ".cerberus.yml"), "\n".join(lines))
    _git(repo, "add", "-f", ".cerberus.yml")
    _git(repo, "-c", "user.name=Cerberus", "-c", "user.email=cerberus@localhost", "commit", "--quiet", "--no-verify", "-m", "Configure Cerberus")
    return _git(repo, "rev-parse", "HEAD").strip()


def fix_diff(repo: str, case: Dict[str, Any]) -> str:
    return _git(repo, "diff", "--no-color", "--no-ext-diff", case["base_commit"], case["fix_commit"], "--", *case["source_files"])


def reproduction(repo: str, case: Dict[str, Any], base: str) -> str:
    """The failing upstream tests as one standalone module; the checkout is left as it was."""
    path = case["test_path"]
    try:
        _git(repo, "checkout", "--quiet", case["fix_commit"], "--", path)
        return build_reproduction_test(repo, {"instance_id": case["id"], "FAIL_TO_PASS": case["fail_to_pass"]}).replace(
            "SWE-bench FAIL_TO_PASS tests of", "the upstream tests of")
    finally:
        _git(repo, "reset", "--quiet", "--hard", base)


def load_cases(only: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    with open(CASES, encoding="utf-8") as f:
        cases = json.load(f)["cases"]
    unknown = set(only or ()) - {c["id"] for c in cases}
    if unknown:
        raise SystemExit(f"unknown case(s): {', '.join(sorted(unknown))}")
    return [c for c in cases if not only or c["id"] in only]


def _outcomes(sandbox: Any, path: str) -> Dict[str, str]:
    from harness.docker_sandbox import HARNESS_DIR
    from harness.junit import JUnitReportError, read_workspace_junit_report

    sandbox.ensure_harness_dir()
    report = f"{HARNESS_DIR}/tests.xml"
    sandbox.exec(f"rm -f {report}; {sandbox.python_cmd} -m pytest {path} -p no:cacheprovider -q --junitxml={report}", timeout=600)
    module = path[:-3].replace("/", ".")
    try:
        cases = read_workspace_junit_report(sandbox, report).cases
    except JUnitReportError:
        return {}
    out = {}
    for c in cases:
        where, _, name = c.test_id.partition("::")
        if where == module or where.startswith(module + "."):
            out["::".join([path, *filter(None, where[len(module) + 1:].split(".")), name])] = c.outcome
    return out


def _run_test_file(repo: str, base: str, diffs: Sequence[str], test_path: str, content: str, isolation: Optional[str],
                   setup: Optional[Sequence[str]] = None) -> List[Dict[str, str]]:
    """Test outcomes with nothing applied and then after each diff on its own is applied on top; {} where nothing ran."""
    from harness.diff_utils import DiffUtils
    from harness.docker_sandbox import Sandbox

    with Sandbox(base_dir=repo, isolation=isolation, base_ref=base, timeout_sec=600) as sb:
        if any(r.exit_code != 0 for r in sb.run_setup(_setup_commands(repo) if setup is None else setup, timeout=600)):
            return [{} for _ in range(len(diffs) + 1)]
        sb.write_file(test_path, content)
        out = [_outcomes(sb, test_path)]
        for diff in diffs:
            out.append(_outcomes(sb, test_path) if DiffUtils.apply_diff_to_sandbox(sb, diff).success else {})
        return out


def hidden_passing(repo: str, base: str, diff: str, test_path: str, content: str, isolation: Optional[str]) -> Optional[set]:
    before, after = _run_test_file(repo, base, [diff], test_path, content, isolation)
    return {t for t, o in after.items() if o == "passed"} if before or after else None


def build_tasks(cases: Sequence[Dict[str, Any]], work: str, isolation: Optional[str]) -> List[EvalTask]:
    tasks: List[EvalTask] = []
    for case in cases:
        repo = fetch(case, os.path.join(work, case["id"]))
        base = configure(repo, case)
        test_at_fix = _git(repo, "show", f"{case['fix_commit']}:{case['test_path']}")

        def check(diff: str, repo=repo, base=base, case=case, test_at_fix=test_at_fix, upstream=fix_diff(repo, case)) -> Measured:
            args = (case["test_path"], test_at_fix, isolation)
            reference = hidden_passing(repo, base, upstream, *args)
            got = hidden_passing(repo, base, diff, *args)
            return reference <= got if reference and got is not None else NOT_MEASURED

        tasks.append(EvalTask(
            task_id=case["id"], source=f"{case['url']} @ {case['base_commit'][:12]} (upstream fix {case['fix_commit'][:12]}, {case['date']})",
            task=RepairTask(repo_dir=repo, issue_id=case["id"], title=case["title"], body=case["title"],
                            reproduction_test=reproduction(repo, case, base), base_ref=base, issue_number=1,
                            reproduction_name="test_reproduce.py"),
            ground_truth_files=case["source_files"], hidden_check=check))
    return tasks


# ----------------------------------------------------------------- validation

def _default_setup_works(repo: str, case: Dict[str, Any], content: str) -> bool:
    from agents.repo_setup_agent import RepoSetupAgent
    from harness.docker_sandbox import Sandbox

    with Sandbox(base_dir=repo, isolation="docker", base_ref=case["base_commit"], timeout_sec=600) as sb:
        plan = RepoSetupAgent(sb).detect().install_commands
    before, = _run_test_file(repo, case["base_commit"], [], case["test_path"], content, "docker", plan)
    return "passed" in before.values()


def validate(case: Dict[str, Any], work: str) -> Dict[str, Any]:
    """The case with its failing tests, or with `rejected` saying why it cannot be used."""
    try:
        repo = fetch(case, os.path.join(work, case["id"]))
        content = _git(repo, "show", f"{case['fix_commit']}:{case['test_path']}")
        case = {**case, "default_setup": _default_setup_works(repo, case, content)}
        base, fix = configure(repo, case), fix_diff(repo, case)
        before, after = _run_test_file(repo, base, [fix], case["test_path"], content, "docker")
        if not after:
            raise ExtractionError("the upstream test file does not run")
        failing = sorted(t for t, o in after.items() if o == "passed" and before.get(t) in ("failed", "error"))
        if not failing:
            raise ExtractionError("no upstream test fails before the fix and passes after it")
        case["fail_to_pass"] = failing
        inputs = os.path.join(work, "inputs", case["id"])
        subprocess.run(
            [sys.executable, "main.py", "--repo", repo, "--run-id", case["id"], "--title", case["title"], "--body", case["title"],
             "--repro-test", _write(os.path.join(inputs, "test_reproduce.py"), reproduction(repo, case, base)),
             "--patch", _write(os.path.join(inputs, "fix.diff"), fix)],
            cwd=ROOT, env=dict(os.environ, CERBERUS_SANDBOX="docker", RUN_ARTIFACTS_DIR=os.path.join(work, "gate")),
            capture_output=True, text=True, errors="replace", timeout=GATE_TIMEOUT_SECONDS)
        with open(os.path.join(work, "gate", case["id"], "run.json"), encoding="utf-8") as f:
            record = json.load(f)
        if record.get("final_state") != "ADMITTED":
            refusal = record.get("refusal") or {}
            raise ExtractionError(f"the gate does not admit the upstream fix: {refusal.get('code')} {refusal.get('message', '')}")
        case["default_scope"] = set(case["source_files"]) <= set((record.get("blast_radius") or {}).get("allowed_files") or [])
    except (ExtractionError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        return {**case, "rejected": " ".join(str(exc).split())[:300]}
    return case


def issue_title(message: str) -> str:
    """The subject line of the fix; for a merged pull request, the pull request's title."""
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    first = lines[1] if lines[0].startswith("Merge pull request") and len(lines) > 1 else lines[0]
    return re.sub(r"\s*\(#\d+\)\s*$", "", first)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", metavar="ID")
    parser.add_argument("--experiment-id")
    parser.add_argument("--validate", metavar="CANDIDATES", help="JSON list of candidate cases to check in Docker")
    parser.add_argument("--out", metavar="PATH", help="where --validate writes its result")
    parser.add_argument("--work", default=os.path.join(ROOT, "artifacts", "real-bugs"))
    args = parser.parse_args(argv)
    if args.validate:
        with open(args.validate, encoding="utf-8") as f:
            checked = [validate(c, args.work) for c in json.load(f)]
        _write(args.out or "cases.json", json.dumps(checked, indent=1) + "\n")
        return 0

    from repair.config import RepairConfig
    from repair.evaluation import evaluate

    config = RepairConfig.from_env()
    tasks = build_tasks(load_cases(args.only), os.path.join(args.work, "agent"), config.isolation)
    evaluate(config, tasks=tasks, experiment_id=args.experiment_id, dataset=DATASET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
