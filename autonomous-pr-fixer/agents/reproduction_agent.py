"""
Reproduction agent: the RED gate and the GREEN check.

RED contract — a reproduction test is accepted only when all of these hold:
  1. It is valid source code of its language.
  2. It imports code from the repository and references a symbol that the issue
     names and the repository defines (or, when the issue names no repository
     symbol, it calls something imported from the repository).
  3. Run under the project's test runner with a report, it has at least one test, no setup,
     teardown or collection errors, and at least one test *fails*.
  4. Every failure is for an accepted reason: an assertion (including
     pytest.fail / DID NOT RAISE), an exception type named in the issue, or an
     exception raised from inside repository code. Import and syntax errors are
     never accepted.
  5. Repeated runs (default 3) produce the same failing tests with the same
     exception types.
Anything that cannot be validated is refused, with a RefusalCode.

GREEN contract — the unmodified reproduction test runs with a JUnit report, has
no failures, errors or skips, and every test that failed at RED now passes.

Harness files live under `.cerberus/`, which is excluded from git in the
workspace, so the reproduction test never appears in a diff or a commit. What
depends on the language (where the test goes, how it runs, which failures mean a
broken test) comes from the workspace's language pack; in other languages the test goes
beside the project's own tests and is excluded from git there.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from harness.docker_sandbox import HARNESS_DIR, Sandbox
from harness.junit import ERROR, FAILED, PASSED, JUnitReportError, TestReport, read_workspace_report
from harness.languages import language_of, place_reproduction_test, reproduction_test_path
from harness.languages.python import REPRO_TEST_PATH, check_test_relevance, repository_symbols  # noqa: F401 - used by callers
from harness.pipeline_state import RefusalCode

_ERROR_NAME_RE = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception)\b")

@dataclass
class ReproductionResult:
    reproduced: bool
    test_code: str
    error_message: str
    returncode: int
    raw_output: str
    refusal_code: Optional[str] = None
    failing_test_ids: List[str] = field(default_factory=list)
    failure_types: Dict[str, str] = field(default_factory=dict)
    runs: int = 0
    test_sha256: str = ""


@dataclass
class GreenResult:
    passed: bool
    message: str
    raw_output: str
    refusal_code: Optional[str] = None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def issue_error_names(issue_text: str, extra: Optional[Iterable[str]] = None) -> Set[str]:
    names = set(_ERROR_NAME_RE.findall(issue_text))
    names.update(extra or [])
    return names


class ReproductionAgent:
    """Writes and validates the reproduction test (RED) and re-checks it after a patch (GREEN)."""

    def __init__(
        self,
        sandbox: Sandbox,
        error_signatures: Optional[Iterable[str]] = None,
        runs: int = 3,
        timeout: int = 120,
        test_name: str = "",
    ):
        """`test_name`: file name or repository path the test came with, for languages where its place matters."""
        self.sandbox = sandbox
        self.language = language_of(sandbox)
        self.test_name = test_name
        self.error_signatures = list(error_signatures or [])
        self.runs = max(1, runs)
        self.timeout = timeout
        self._repo_symbols: Optional[Set[str]] = None

    @property
    def test_path(self) -> str:
        return reproduction_test_path(self.sandbox)

    def _run_once(self, report_name: str) -> Tuple[Optional[TestReport], str, int, Optional[str]]:
        report_rel = f"{HARNESS_DIR}/{report_name}{self.language.report_suffix}"
        self.sandbox.remove_file(report_rel)
        try:
            command = self.language.reproduction_command(self.sandbox, self.test_path, report_rel)
        except ValueError as exc:  # the project has no test runner the language pack knows
            return None, "", -1, str(exc)
        res = self.sandbox.exec(command, timeout=self.timeout)
        if res.timed_out:
            return None, res.output, res.exit_code, f"reproduction test timed out after {self.timeout}s"
        try:
            report = self.language.parse_report(self.sandbox, read_workspace_report(self.sandbox, report_rel), res.exit_code)
            # A runner's own configuration can add other test files to the run (Mocha's `spec`).
            return TestReport([c for c in report.cases if c.file in (None, self.test_path)]), res.output, res.exit_code, None
        except JUnitReportError as exc:
            return None, res.output, res.exit_code, str(exc)

    def _refuse(self, code: RefusalCode, message: str, test_code: str, output: str = "", returncode: int = -1, runs: int = 0) -> ReproductionResult:
        return ReproductionResult(
            reproduced=False,
            test_code=test_code,
            error_message=message,
            returncode=returncode,
            raw_output=output,
            refusal_code=code.value,
            runs=runs,
        )

    def _classify(self, report: TestReport, issue_text: str) -> Tuple[Optional[RefusalCode], str]:
        if report.total == 0:
            return RefusalCode.RED_INVALID_TEST, "no tests were collected from the reproduction test"
        errors = [c for c in report.cases if c.outcome == ERROR]
        if errors:
            first = errors[0]
            detail = first.exception_type or first.message[:200]
            return RefusalCode.RED_INVALID_TEST, (
                f"the reproduction test errored outside its test body ({first.test_id}: {detail}); "
                "setup, fixture and collection errors are not reproductions"
            )
        failures = [c for c in report.cases if c.outcome == FAILED]
        if not failures:
            return RefusalCode.RED_NOT_FAILING, "the reproduction test passed on the unpatched code, so it does not reproduce the bug"
        named = issue_error_names(issue_text, self.error_signatures)
        for case in failures:
            exc = case.exception_type
            if exc in self.language.forbidden_failures:
                return RefusalCode.RED_INVALID_TEST, f"{case.test_id} failed with {exc}, which means the test is broken, not that the bug reproduced"
            if exc in self.language.assertion_failures or (exc and exc in named):
                continue
            if exc and self.language.location_kind(case.failure_location, self.sandbox.workspace_dir, self.test_path) == "repo":
                continue
            return RefusalCode.RED_WRONG_REASON, (
                f"{case.test_id} failed with {exc or 'an unidentified exception'} raised outside repository code, "
                "which is neither an assertion nor an exception named in the issue"
            )
        return None, ""

    def run_reproduction_gate(
        self,
        issue_title: str,
        issue_body: str,
        generated_test_code: Optional[str] = None,
    ) -> ReproductionResult:
        test_code = generated_test_code or ""
        issue_text = f"{issue_title}\n{issue_body}"
        if not test_code.strip():
            return self._refuse(RefusalCode.NO_REPRODUCTION_TEST, "No test code provided or generated.", test_code)

        test_path = place_reproduction_test(self.sandbox, test_code, self.test_name)
        problem = self.language.syntax_error(test_code, test_path)
        if problem:
            return self._refuse(RefusalCode.RED_INVALID_TEST, f"SyntaxError in reproduction test: {problem}", test_code)

        if self._repo_symbols is None:
            self._repo_symbols = self.language.repository_symbols(self.sandbox.workspace_dir)
        reason = self.language.check_test_relevance(test_code, self.sandbox.workspace_dir, issue_text, self._repo_symbols, test_path)
        if reason:
            return self._refuse(RefusalCode.RED_UNRELATED_TEST, f"Reproduction test rejected: {reason}.", test_code)

        self.sandbox.ensure_harness_dir()
        self.sandbox.write_file(test_path, test_code)

        signatures = []
        outputs = []
        last_code = -1
        failing: List[str] = []
        failure_types: Dict[str, str] = {}
        for run in range(1, self.runs + 1):
            report, output, returncode, problem = self._run_once(f"red-{run}")
            outputs.append(output)
            last_code = returncode
            if report is None:
                return self._refuse(RefusalCode.RED_UNVERIFIABLE, f"RED gate could not be verified: {problem}", test_code, output, returncode, run)
            if run == 1:
                code, message = self._classify(report, issue_text)
                if code is not None:
                    return self._refuse(code, f"RED gate not satisfied: {message}.", test_code, output, returncode, run)
                failing = report.ids_with(FAILED)
                failure_types = {c.test_id: c.exception_type or "" for c in report.cases if c.outcome == FAILED}
            signatures.append(sorted((c.test_id, c.outcome, c.exception_type or "") for c in report.cases))
            if signatures[-1] != signatures[0]:
                return self._refuse(
                    RefusalCode.RED_NONDETERMINISTIC,
                    f"RED gate not satisfied: run {run} of the reproduction test disagreed with run 1, so the failure is not deterministic.",
                    test_code, output, returncode, run,
                )

        return ReproductionResult(
            reproduced=True,
            test_code=test_code,
            error_message="",
            returncode=last_code,
            raw_output=outputs[0],
            failing_test_ids=failing,
            failure_types=failure_types,
            runs=self.runs,
            test_sha256=_sha256(test_code),
        )

    def check_green(self, red: ReproductionResult, report_name: str = "green") -> GreenResult:
        """One GREEN check of the unmodified reproduction test."""
        try:
            current = self.sandbox.read_file(self.test_path)
        except FileNotFoundError:
            current = ""
        if _sha256(current) != red.test_sha256:
            return GreenResult(False, "The reproduction test was modified or removed after RED.", "", RefusalCode.REPRODUCTION_TEST_TAMPERED.value)

        report, output, _, problem = self._run_once(report_name)
        if report is None:
            return GreenResult(False, f"GREEN could not be verified: {problem}", output, RefusalCode.GREEN_NOT_REACHED.value)
        by_id = report.by_id
        not_passing = [c.test_id for c in report.cases if c.outcome != PASSED]
        if report.total == 0 or not_passing:
            return GreenResult(False, f"Reproduction test is not passing: {', '.join(not_passing) or 'no tests collected'}", output, RefusalCode.GREEN_NOT_REACHED.value)
        missing = [tid for tid in red.failing_test_ids if tid not in by_id]
        if missing:
            return GreenResult(False, f"Tests that failed at RED did not run: {', '.join(missing)}", output, RefusalCode.GREEN_NOT_REACHED.value)
        return GreenResult(True, "", output)

    def verify_green(self, red: ReproductionResult, runs: Optional[int] = None) -> GreenResult:
        """Repeat the GREEN check; every run must pass."""
        total = runs or self.runs
        last = GreenResult(False, "GREEN not checked.", "")
        for run in range(1, total + 1):
            last = self.check_green(red, report_name=f"green-verify-{run}")
            if not last.passed:
                if run > 1 and last.refusal_code == RefusalCode.GREEN_NOT_REACHED.value:
                    last.refusal_code = RefusalCode.GREEN_NONDETERMINISTIC.value
                    last.message = f"GREEN run {run} of {total} failed after earlier runs passed: {last.message}"
                return last
        return last

    def green_verifier(self, red: ReproductionResult) -> Callable[[], Tuple[bool, str]]:
        """Adapter for PatchAgent: returns (passed, output-for-feedback)."""
        def _verify() -> Tuple[bool, str]:
            res = self.check_green(red)
            return res.passed, (res.message + "\n" + res.raw_output).strip()
        return _verify

    def synthesize_and_verify(
        self,
        issue_title: str,
        issue_body: str,
        synthesizer_fn: Callable[[int, str], str],
        max_attempts: int = 3,
    ) -> ReproductionResult:
        """Runs an iterative test synthesis loop until RED gate passes or max_attempts is reached."""
        feedback = "Initial attempt: please provide a minimal test_reproduce.py reproducing the bug."
        last_res: Optional[ReproductionResult] = None
        for attempt in range(1, max_attempts + 1):
            candidate_code = synthesizer_fn(attempt, feedback)
            if not candidate_code.strip():
                feedback = f"Attempt #{attempt} provided empty test code."
                continue
            res = self.run_reproduction_gate(issue_title, issue_body, candidate_code)
            if res.reproduced:
                return res
            last_res = res
            feedback = f"Attempt #{attempt} failed RED gate: {res.error_message}\nOutput:\n{res.raw_output}"

        return last_res or self._refuse(
            RefusalCode.NO_REPRODUCTION_TEST,
            f"Reproduction synthesis exhausted {max_attempts} attempts without passing RED gate.",
            "",
        )
