"""
Scope gate: what did the candidate patch actually change?

Measured against the base commit:
  - changed files, including newly created (untracked) and deleted files
  - lines added and deleted
  - for files in the workspace's language, the innermost enclosing function/class
    of every changed line on both sides of the diff; other file types report no
    symbol information rather than a guess

Policy enforced: existing test files may not be modified or deleted (unless the
repository allows it), every changed file must be inside the allowed scope, and
the number of files and changed lines must be within limits. A patch may add
lines to an existing test file (a new test next to the old ones, as most real
fixes do); the regression gate then runs that file in its base form, so the
added lines cannot change how the existing tests judge the patch. Symbols are
recorded as evidence; they are not part of the policy.

`find_unneeded_files` then asks whether each changed file is part of the fix: a
file is unneeded when the reproduction test still passes and no test regresses
without its change. It sees whole files, so an unrelated edit inside a file the
fix needs is not found.
"""
from __future__ import annotations

import fnmatch
import glob
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from harness.diff_utils import DiffUtils, WorkspaceChanges
from harness.docker_sandbox import HARNESS_DIR, Sandbox
from harness.languages import js_source, language_of

@dataclass
class ScopeReport:
    allowed_files: List[str]
    changed_files: List[str]
    new_files: List[str] = field(default_factory=list)
    deleted_files: List[str] = field(default_factory=list)
    unauthorized_files: List[str] = field(default_factory=list)
    modified_test_files: List[str] = field(default_factory=list)
    extended_test_files: List[str] = field(default_factory=list)
    unneeded_files: Optional[List[str]] = None  # None: not checked
    lines_added: int = 0
    lines_deleted: int = 0
    changed_symbols: List[str] = field(default_factory=list)
    symbols_unavailable: List[str] = field(default_factory=list)
    is_acceptable: bool = True
    violation_reason: Optional[str] = None
    diff_text: str = ""

    @property
    def total_lines(self) -> int:
        return self.lines_added + self.lines_deleted

    def to_dict(self) -> Dict[str, object]:
        return {
            "allowed_files": self.allowed_files,
            "changed_files": self.changed_files,
            "new_files": self.new_files,
            "deleted_files": self.deleted_files,
            "unauthorized_files": self.unauthorized_files,
            "modified_test_files": self.modified_test_files,
            "extended_test_files": self.extended_test_files,
            "unneeded_files": self.unneeded_files,
            "lines_added": self.lines_added,
            "lines_deleted": self.lines_deleted,
            "changed_symbols": self.changed_symbols,
            "symbols_unavailable": self.symbols_unavailable,
            "is_acceptable": self.is_acceptable,
            "violation_reason": self.violation_reason,
        }


def changed_symbols(sandbox: Sandbox, changes: WorkspaceChanges) -> Dict[str, Dict[str, object]]:
    """Map changed line ranges of files in the workspace's language to enclosing symbols."""
    ranges = DiffUtils.changed_line_ranges(
        _zero_context_diff(sandbox) if changes.files else ""
    )
    language = language_of(sandbox)
    mine = {path: sides for path, sides in ranges.items() if path.endswith(language.extensions)}
    return language.changed_symbols(sandbox, mine) if mine else {}


def _zero_context_diff(sandbox: Sandbox) -> str:
    """A -U0 diff against the base, new files included, for exact line ranges."""
    base = getattr(sandbox, "base_commit", None) or "HEAD"
    untracked = [p for p in sandbox.exec(f"git ls-files --others --exclude-standard -x /{HARNESS_DIR}/ -z").stdout.split("\0") if p]
    pathspec = f"{HARNESS_DIR}/untracked-u0.pathspec"
    if untracked:
        sandbox.write_file(pathspec, "\0".join(untracked) + "\0")
        sandbox.exec(f"git add --intent-to-add --pathspec-from-file={pathspec} --pathspec-file-nul")
    try:
        res = sandbox.exec(f"git diff --no-color --no-ext-diff --no-renames --no-textconv -U0 {base}")
    finally:
        if untracked:
            sandbox.exec(f"git reset -q --pathspec-from-file={pathspec} --pathspec-file-nul")
    return res.stdout if res.exit_code == 0 else ""


_MANIFESTS = frozenset({"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"})


def is_test_path(path: str) -> bool:
    """Whether a repository path is part of the test suite, by the conventions of its language."""
    norm = path.replace("\\", "/")
    if js_source.is_test_path(norm):
        return True
    parts = norm.split("/")
    name = parts[-1]
    return (
        any(p in ("tests", "test", "testing") for p in parts[:-1])
        or name == "conftest.py"
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
    )


def is_test_setup(path: str) -> bool:
    """Files that alter how other tests run: conftest.py, or a JavaScript runner's configuration and setup files."""
    return path.rsplit("/", 1)[-1] == "conftest.py" or js_source.is_test_setup(path)


def split_test_changes(changes: WorkspaceChanges) -> Tuple[List[str], List[str]]:
    """Existing test files the change touched, as (modified, extended).

    Extended: lines were only added. Modified: anything else, which includes a
    deleted file, any deleted line, a binary or mode-only change, and any change to
    a conftest.py or a test runner's configuration (it alters how other tests run).
    """
    modified: List[str] = []
    extended: List[str] = []
    for path in changes.files:
        if path in changes.new_files or not is_test_path(path):
            continue
        added, deleted = changes.per_file_numstat.get(path, (0, 0))
        if path in changes.deleted_files or is_test_setup(path) or deleted or not added:
            modified.append(path)
        else:
            extended.append(path)
    return modified, extended


def default_scope_patterns(localized_file: str) -> List[str]:
    """The package around the localized file: the scope of a repository that configures none.

    One localized file is often the wrong one, so its package is allowed too. That is only safe
    together with `find_unneeded_files`. A file at the repository root has no package.
    """
    parts = localized_file.replace("\\", "/").split("/")
    depth = 2 if parts[0] == "src" and len(parts) > 2 else 1
    return [glob.escape("/".join(parts[:depth])) + "/*"] if len(parts) > 1 else []


def necessity_candidates(changes: WorkspaceChanges, localized_file: Optional[str] = None) -> List[str]:
    """Changed files that must be part of the fix, in the order to try leaving them out.

    Tests and prose are not expected to be: they cannot fix a bug, and a good patch adds them.
    A conftest.py or runner configuration changes how tests run, so it is not exempt. The localized file comes last,
    so that of two changes that each fix the bug alone the other one is reported.
    """
    files = [f for f in changes.files
             if (not is_test_path(f) or is_test_setup(f)) and not f.lower().endswith((".md", ".rst"))]
    return sorted(files, key=lambda f: (f == localized_file, f not in changes.new_files, f))


def find_unneeded_files(
    sandbox: Sandbox,
    changes: WorkspaceChanges,
    candidates: Sequence[str],
    reproduction_passes: Callable[[], bool],
    suite_is_clean: Callable[[], bool],
) -> List[str]:
    """Candidates whose change can be left out: still fixed, and still no regression.

    Files found unneeded stay out while the next one is tried, so the rest is a patch that works
    without all of them. The suite runs only when the reproduction test passes without the file.
    The workspace is put back at the end and compared with what the gates verified.
    """
    if len(candidates) < 2:
        return []  # RED without the patch and GREEN with it already show that a single file is needed
    unneeded: List[str] = []
    try:
        for path in candidates:
            if not DiffUtils.set_aside(sandbox, path):
                raise RuntimeError(f"Could not leave {path} out of the patch.")
            unneeded.append(path)
            if not (reproduction_passes() and suite_is_clean()):
                unneeded.pop()
                DiffUtils.put_back(sandbox)
    finally:
        for _ in unneeded:
            DiffUtils.put_back(sandbox)
    if DiffUtils.workspace_changes(sandbox).diff_text != changes.diff_text:
        raise RuntimeError("The workspace differs from the verified patch after the check for unneeded files.")
    return unneeded


def refuse_unneeded(report: ScopeReport) -> None:
    """Turn unneeded files into a scope violation."""
    if report.is_acceptable and report.unneeded_files:
        report.is_acceptable = False
        report.violation_reason = (
            f"The bug is fixed without the changes in: {', '.join(report.unneeded_files)}. Leave them out "
            "(set scope.allow_unneeded_changes in .cerberus.yml to permit this)"
        )


def _is_allowed(path: str, allowed_files: Sequence[str], allowed_patterns: Sequence[str]) -> bool:
    return path in allowed_files or any(fnmatch.fnmatchcase(path, pattern) for pattern in allowed_patterns)


def analyze_scope(
    sandbox: Sandbox,
    allowed_files: Sequence[str],
    max_files: int = 3,
    max_lines: int = 200,
    changes: Optional[WorkspaceChanges] = None,
    allowed_patterns: Sequence[str] = (),
    allow_test_modifications: bool = False,
    default_patterns: Sequence[str] = (),
) -> ScopeReport:
    """Measure the change and apply the scope policy.

    A file is in scope when it is one of `allowed_files` or matches a glob in
    `allowed_patterns` (fnmatch semantics: `*` also matches `/`). `default_patterns`
    work the same but do not cover test files or package.json, which can hold the test
    runner's settings. Independently of scope, modifying or deleting lines of an *existing* test file is refused unless
    `allow_test_modifications` is set: a patch that edits the tests it is judged
    by can make the regression gate pass without fixing anything. New test files
    and lines added to existing ones are not affected by that rule (see
    `split_test_changes`).
    """
    changes = changes or DiffUtils.workspace_changes(sandbox)
    allowed = sorted({f.replace("\\", "/") for f in allowed_files})
    patterns = [p.replace("\\", "/") for p in allowed_patterns]

    def in_scope(path: str) -> bool:
        return _is_allowed(path, allowed, patterns) or (
            not is_test_path(path) and path.rsplit("/", 1)[-1] not in _MANIFESTS and _is_allowed(path, (), default_patterns))

    modified_tests, extended_tests = split_test_changes(changes)
    report = ScopeReport(
        allowed_files=allowed + [f"pattern:{p}" for p in [*patterns, *default_patterns]],
        changed_files=list(changes.files),
        new_files=list(changes.new_files),
        deleted_files=list(changes.deleted_files),
        unauthorized_files=[f for f in changes.files if not in_scope(f)],
        modified_test_files=modified_tests,
        extended_test_files=extended_tests,
        lines_added=changes.lines_added,
        lines_deleted=changes.lines_deleted,
        diff_text=changes.diff_text,
    )

    for path, info in changed_symbols(sandbox, changes).items():
        if info.get("parsed"):
            report.changed_symbols.extend(f"{path}::{name}" for name in info.get("symbols", []))
        else:
            report.symbols_unavailable.append(path)
    report.symbols_unavailable.extend(
        f for f in changes.files if not f.endswith(language_of(sandbox).extensions) and f not in report.symbols_unavailable
    )

    if report.modified_test_files and not allow_test_modifications:
        report.is_acceptable = False
        report.violation_reason = (
            f"Existing test files were modified or deleted: {', '.join(report.modified_test_files)} "
            "(set scope.allow_test_modifications in .cerberus.yml to permit this)"
        )
    elif report.unauthorized_files:
        report.is_acceptable = False
        report.violation_reason = f"Files changed outside the allowed scope: {', '.join(report.unauthorized_files)}"
    elif len(changes.files) > max_files:
        report.is_acceptable = False
        report.violation_reason = f"Changed {len(changes.files)} files (limit {max_files})"
    elif changes.total_lines > max_lines:
        report.is_acceptable = False
        report.violation_reason = f"Changed {changes.total_lines} lines (limit {max_lines})"
    return report
