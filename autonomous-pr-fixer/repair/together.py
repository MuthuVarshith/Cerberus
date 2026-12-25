"""One consumer repository tested against the patched, unreleased copies of the repositories it uses.

The gate has already admitted every patch on its own. This check can only take that away: anything but a run that
passes and proves which copy was imported is FAILED or COULD_NOT_RUN.

The patched sources are copied into the consumer's sandbox and put first on PYTHONPATH, after the networked setup, so
unreleased code never runs with network access. A small pytest plugin records where every module came from, because
the consumer's own tree or its test command can still put another copy first.
"""
from __future__ import annotations

import json
import os
import shlex
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from agents.regression_agent import JUNIT_PLACEHOLDER, RegressionAgent
from agents.repo_setup_agent import RepoSetupAgent
from harness.diff_utils import DiffUtils
from harness.docker_sandbox import CONTAINER_WORKDIR, HARNESS_DIR, Sandbox
from harness.junit import PASSED as TEST_PASSED, SKIPPED as TEST_SKIPPED, TestReport
from harness.repo_config import load_repo_config
from repair.tools.base import REPRO_TEST_PATH
from repair.workspace import open_workspace

PASSED, FAILED, COULD_NOT_RUN, NOT_RUN = "PASSED", "FAILED", "COULD_NOT_RUN", "NOT_RUN"

_DIR = f"{HARNESS_DIR}/uses"
_LOG = f"{HARNESS_DIR}/uses-imports.jsonl"
_MAX_LOG_BYTES = 20 * 1024 * 1024
# Top-level names that are not part of what a repository installs.
_NOT_SHIPPED = {"tests", "test", "docs", "doc", "examples", "example", "benchmarks"}
_COMPILED = (".pyx", ".pxd", ".c", ".cc", ".cpp", ".cxx", ".rs", ".f", ".f90", ".so", ".pyd")

# Runs in every pytest process of the test command. Paths inside the copies are written relative to their directory.
_PROBE = '''\
import json, os, sys

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__))) + os.sep
TOPS = %r


def pytest_sessionfinish():
    found = {}
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] in TOPS:
            file = getattr(module, "__file__", None)
            paths = [os.path.realpath(str(p)) for p in ([file] if file else getattr(module, "__path__", None) or [])]
            found[name] = [p[len(HERE):].replace(os.sep, "/") if p.startswith(HERE) else p for p in paths]
    with open(os.path.join(os.path.dirname(HERE[:-1]), "uses-imports.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(found) + "\\n")
'''


class CouldNotRun(RuntimeError):
    pass


class Admitted(NamedTuple):
    repo: str
    diff: str
    gate_run_json: str


def _gate_run(task: Admitted) -> Tuple[str, str, List[str]]:
    """What the gate used: the base commit, the reproduction test, and the test files it ran in their base form."""
    with open(task.gate_run_json, encoding="utf-8") as f:
        run = json.load(f)
    return (run["reproducibility"]["base_commit_sha"], run["evidence"]["reproduction_test_code"],
            run["regression_results"]["test_files_run_at_base"])


def _apply(sb: Sandbox, name: str, diff: str) -> List[str]:
    applied = DiffUtils.apply_diff_to_sandbox(sb, diff)
    if not applied.success:
        raise CouldNotRun(f"the admitted patch of {name} did not apply: {applied.error}")
    return applied.modified_files


def _patched_source(name: str, task: Admitted, isolation: Optional[str]) -> Dict[str, bytes]:
    """The patched files an import can reach, by path below the import root. No repository code runs here."""
    with Sandbox(base_dir=task.repo, base_ref=_gate_run(task)[0], isolation=isolation) as sb:
        changed = set(_apply(sb, name, task.diff)) | set(DiffUtils.workspace_changes(sb).files)
        paths = []
        for folder, dirs, files in os.walk(sb.workspace_dir):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            links = [d for d in dirs if os.path.islink(os.path.join(folder, d))]   # read_bytes refuses them below
            paths += [os.path.relpath(os.path.join(folder, f), sb.workspace_dir).replace(os.sep, "/") for f in files + links]

        src = any(p.startswith("src/") and p.endswith(".py") for p in paths) and "src/__init__.py" not in paths
        root = "src/" if src else ""

        def top(path: str) -> str:
            return path[len(root):].split("/")[0] if path.startswith(root) else ""

        def is_test(name: str) -> bool:
            return name == "conftest.py" or (name.startswith("test_") and name.endswith(".py") and "/" not in name)

        tops = {top(p) for p in paths if p.endswith(".py")} - _NOT_SHIPPED - {"setup.py", "noxfile.py", ""}
        tops = {t for t in tops if not is_test(t)}

        compiled = [p for p in paths if p.endswith(_COMPILED) and p.split("/")[0] not in _NOT_SHIPPED]
        if compiled:
            raise CouldNotRun(f"{name} has compiled code, which a copy of its source does not build: {compiled[0]}")
        # Packaging metadata and code in an unknown layout would silently stay at the installed version.
        lost = sorted(p for p in changed if top(p) not in tops and p.split("/")[0] not in _NOT_SHIPPED
                      and not p.startswith(".") and not is_test(p) and not ("/" not in p and p.endswith((".md", ".rst"))))
        if lost:
            raise CouldNotRun(f"the patch of {name} changes files that only take effect when it is installed: "
                              f"{', '.join(lost[:5])}")
        if not tops:
            raise CouldNotRun(f"no importable Python code found in {name}")
        return {p[len(root):]: sb.read_bytes(p) for p in paths if top(p) in tops}


def _loaded(sb: Sandbox) -> Dict[str, Set[str]]:
    """Module name -> where it was loaded from, over all pytest processes of the last command."""
    try:
        lines = sb.read_bytes(_LOG, _MAX_LOG_BYTES).decode("utf-8").splitlines()
    except FileNotFoundError:
        raise CouldNotRun("the test command did not pass PYTHONPATH and PYTEST_ADDOPTS on to pytest, "
                          "so it is unknown which copy was imported") from None
    seen: Dict[str, Set[str]] = {}
    for line in lines:
        for module, where in json.loads(line).items():
            seen.setdefault(module, set()).update(where)
    return seen


def _require_patched_copies(loaded: Dict[str, Set[str]], tops: Dict[str, Set[str]], uses: List[str],
                            failures: List[str]) -> None:
    also = f" (tests that did not pass: {', '.join(failures[:5])})" if failures else ""
    for name, names in tops.items():
        for module, where in sorted(loaded.items()):
            if module.split(".")[0] not in names:
                continue
            other = sorted(p for p in where if not p.startswith(f"{name}/"))
            if other or (not where and module in names):   # a submodule without a file was made by the package itself
                raise CouldNotRun(f"{module} was not imported from the patched {name} but from "
                                  f"{other[0] if other else 'no file'}{also}")
    for name in uses:
        if not any(p.startswith(f"{name}/") for where in loaded.values() for p in where):
            raise CouldNotRun(f"the tests never imported the patched {name}{also}")


def _not_passing(before: TestReport, after: TestReport) -> List[str]:
    """Not the gate's re-check on the base code: the patched providers would break that run too, and hide the failure."""
    failing, missing, _ = RegressionAgent.compare(before, after)
    now = after.by_id
    skipped = [i for i in before.ids_with(TEST_PASSED) if i in now and now[i].outcome == TEST_SKIPPED]
    return failing + [f"{i} (no longer runs)" for i in missing] + [f"{i} (now skipped)" for i in skipped]


def _check(consumer: Admitted, sources: Dict[str, Dict[str, bytes]], uses: List[str], isolation: Optional[str]) -> Dict[str, Any]:
    base, reproduction_test, base_tests = _gate_run(consumer)
    with open_workspace(consumer.repo, reproduction_test, base, isolation, test_name="test_reproduce.py") as sb:
        if not sb.is_docker and os.name == "nt":
            raise CouldNotRun("the unsafe local sandbox has no POSIX shell on Windows")
        cfg = load_repo_config(sb.workspace_dir)
        test_command = cfg.test_command or RepoSetupAgent(sb).detect().test_command
        _apply(sb, "this repository", consumer.diff)
        if base_tests:   # as in the gate: lines the patch added to old tests cannot silence them
            checkout = sb.exec(f"git --literal-pathspecs checkout -q {base} -- {shlex.join(base_tests)}")
            if checkout.exit_code != 0:
                raise CouldNotRun(f"could not restore the base test files: {checkout.output[-300:]}")
        timeout = cfg.budgets.command_timeout_seconds
        suite = RegressionAgent(sb, timeout, cfg.test_exclude, cfg.test_report)
        before = suite.run_suite(test_command, "uses-before.xml")
        if before.report is None:
            raise CouldNotRun(f"the test suite gave no results with the installed versions: {before.error}")

        tops = {name: {rel.split("/")[0].removesuffix(".py") for rel in files} for name, files in sources.items()}
        for name, files in sources.items():
            for rel, data in files.items():
                sb.write_bytes(f"{_DIR}/{name}/{rel}", data)
        sb.write_file(f"{_DIR}/_probe/cerberus_import_probe.py", _PROBE % sorted(set().union(*tops.values())))
        workdir = CONTAINER_WORKDIR if sb.is_docker else sb.workspace_dir
        search = ":".join(f"{workdir}/{_DIR}/{name}" for name in [*sources, "_probe"])
        env = f"export PYTHONPATH={shlex.quote(search)} PYTEST_ADDOPTS='-p cerberus_import_probe'; "

        reports, loaded = [], {}
        repro = f"{sb.python_cmd} -m pytest {REPRO_TEST_PATH} -p no:cacheprovider -q --junitxml={JUNIT_PLACEHOLDER}"
        for agent, command, what in ((RegressionAgent(sb, timeout), repro, "reproduction test"),
                                     (suite, test_command, "test suite")):
            sb.remove_file(_LOG)
            run = agent.run_suite(env + command, "uses-after.xml")
            if run.report is None:
                raise CouldNotRun(f"the {what} gave no results with the patched copies: {run.error}: "
                                  f"{run.exec_result.output[-500:]}")
            for module, where in _loaded(sb).items():
                loaded.setdefault(module, set()).update(where)
            reports.append(run.report)

    failures = [c.test_id for c in reports[0].cases if c.outcome != TEST_PASSED] + _not_passing(before.report, reports[1])
    _require_patched_copies(loaded, tops, uses, failures)
    return {"status": FAILED if failures else PASSED,
            "message": f"{len(failures)} test(s) no longer pass with the patched copies" if failures else "",
            "failed_tests": failures[:20], "suite_tests": reports[1].total,
            "already_failing": RegressionAgent.compare(before.report, reports[1])[2],
            "imported": {n: sorted(m for m, where in loaded.items() if any(p.startswith(f"{n}/") for p in where))[:20]
                         for n in sources}}


def check_together(consumer: Admitted, providers: Dict[str, Admitted], uses: List[str],
                   isolation: Optional[str]) -> Dict[str, Any]:
    """`providers` are all patched repositories to put in place; the tests must import each of `uses`, the direct ones."""
    try:
        sources = {name: _patched_source(name, task, isolation) for name, task in providers.items()}
        row = _check(consumer, sources, uses, isolation)
    except Exception as exc:   # whatever went wrong, nothing was shown
        row = {"status": COULD_NOT_RUN, "message": (str(exc) or type(exc).__name__)[:1000]}
    return {"with": list(providers), **row}
