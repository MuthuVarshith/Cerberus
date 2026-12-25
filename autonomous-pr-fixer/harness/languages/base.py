"""What the gates and the repair agent need to know about a programming language.

The pipeline, the sandbox, the comparison of test results and the admission decision are the same for
every language. A pack answers the rest: how the project is installed and tested, where the reproduction
test goes and how it is run, which failures mean a broken test, and what the source files define.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from harness.junit import TestReport

_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")


@dataclass
class RepoSetupPlan:
    install_commands: List[str] = field(default_factory=list)
    test_command: str = ""
    package_manager: str = "unknown"
    test_framework: str = "unknown"
    reason: str = ""


def code_identifiers(issue_text: str) -> Set[str]:
    """Identifiers the issue writes as code, not prose.

    Backticked spans, names followed by '(', snake_case, camelCase and dotted
    names. Plain English words are ignored so that "value" in prose does not
    collide with a function called `value`.
    """
    found: Set[str] = set()
    for span in re.findall(r"`([^`]+)`", issue_text):
        found.update(_IDENTIFIER_RE.findall(span))
    found.update(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", issue_text))
    for token in _IDENTIFIER_RE.findall(issue_text):
        if "_" in token.strip("_") or re.search(r"[a-z][A-Z]", token):
            found.add(token)
    for dotted in re.findall(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b", issue_text):
        found.update(part for part in dotted.split(".") if part not in ("py",))
    return {f for f in found if len(f) >= 3}


class LanguagePack:
    name: str = ""
    label: str = ""
    #: Source files of this language, as `str.endswith` takes them.
    extensions: Tuple[str, ...] = ()
    #: Sandbox image, and the Dockerfile in sandbox/ that builds it.
    image: str = ""
    dockerfile: str = "Dockerfile"
    #: Language of a Markdown code block that shows the reproduction test.
    fence: str = ""
    report_suffix: str = ".xml"
    #: Failures of these types mean the test itself is broken, never the bug.
    forbidden_failures: frozenset = frozenset()
    #: Failures a test author raises deliberately to express an expectation.
    assertion_failures: frozenset = frozenset()

    # Setup and test commands

    def setup_plan(self, sandbox: Any) -> RepoSetupPlan:
        raise NotImplementedError

    def excluded_paths(self) -> List[str]:
        """gitignore patterns for what installing the project writes into the workspace."""
        return []

    def suite_command(self, sandbox: Any, test_command: str, report_path: str) -> Optional[Tuple[str, str]]:
        """(command, report path) that runs the suite and writes a report, or None if it cannot."""
        raise NotImplementedError

    def parse_report(self, sandbox: Any, data: bytes, exit_code: int) -> TestReport:
        raise NotImplementedError

    # The reproduction test

    def reproduction_path(self, workspace_dir: str, test_code: str, hint: str = "") -> str:
        """Where the reproduction test goes. `hint` is the file name or path it came with."""
        raise NotImplementedError

    def reproduction_command(self, sandbox: Any, test_path: str, report_path: str) -> str:
        raise NotImplementedError

    def syntax_error(self, test_code: str, test_path: str) -> Optional[str]:
        raise NotImplementedError

    def repository_symbols(self, workspace_dir: str) -> Set[str]:
        raise NotImplementedError

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        """None when the test exercises repository code the issue is about, else a reason."""
        raise NotImplementedError

    def location_kind(self, location: Optional[str], workspace_dir: str, test_path: str) -> str:
        """Classify the innermost frame of a failure as 'test', 'repo', 'external' or 'unknown'."""
        raise NotImplementedError

    # Source code

    def looks_like_test(self, path: str) -> bool:
        """Whether localization leaves a file out because a fix does not belong there."""
        return "test" in path.lower()

    def test_names(self, path: str, source: str) -> List[str]:
        raise NotImplementedError

    def definition_pattern(self, name: str) -> str:
        """Regular expression for a line that defines `name`."""
        raise NotImplementedError

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        """The files among `paths` that a module name can mean."""
        raise NotImplementedError

    def is_tooling(self, path: str) -> bool:
        """Whether a source file only configures the build, so localization ranks it after the project's code."""
        return False

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        """Source files an issue names, by path or by module name."""
        raise NotImplementedError

    def stack_traces(self, text: str) -> List[str]:
        raise NotImplementedError

    def package_manager(self, workspace_dir: str) -> str:
        raise NotImplementedError

    def changed_symbols(self, sandbox: Any, ranges: Dict[str, Dict[str, List[Tuple[int, int]]]]) -> Dict[str, Dict[str, object]]:
        """Per changed file of this language, the functions and classes around the changed lines."""
        raise NotImplementedError
