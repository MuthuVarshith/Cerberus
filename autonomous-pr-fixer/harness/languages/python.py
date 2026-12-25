"""Python: pip, pytest and the `ast` module.

Installation commands use pip only, because the sandbox image provides pip and
pytest and nothing else. Poetry and uv projects are installed through their
PEP 517 build backend with `pip install -e .`. The test command is always
pytest-based, because the gates require JUnit XML results.
"""
from __future__ import annotations

import ast
import json
import os
import re
import tomllib
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from harness.docker_sandbox import DEFAULT_IMAGE, HARNESS_DIR, Sandbox
from harness.junit import TestReport, parse_junit_xml
from harness.languages.base import LanguagePack, RepoSetupPlan, code_identifiers

REPRO_TEST_PATH = f"{HARNESS_DIR}/test_reproduce.py"

#: Failures of these types mean the test itself is broken, never the bug.
FORBIDDEN_FAILURE_TYPES = frozenset({"ImportError", "ModuleNotFoundError", "SyntaxError", "IndentationError", "TabError"})
#: Failures a test author raises deliberately to express an expectation.
ASSERTION_FAILURE_TYPES = frozenset({"AssertionError", "Failed"})

_SKIP_DIRS = {".git", ".cerberus", "__pycache__", "node_modules", "venv", ".venv", "env", "build", "dist", ".tox"}
MAX_SYMBOL_SCAN_FILES = 5000

_TEST_EXTRAS = ("test", "tests", "testing", "dev")
_EXTRA_REQUIREMENTS = ("requirements-dev.txt", "requirements-test.txt", "requirements_test.txt", "dev-requirements.txt", "test-requirements.txt")

_SYMBOL_SCRIPT = r'''
import ast, json, subprocess, sys

def spans(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    out = []
    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}.{child.name}" if prefix else child.name
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                out.append((start, getattr(child, "end_lineno", child.lineno), name))
                visit(child, name)
            else:
                visit(child, prefix)
    visit(tree, "")
    return out

def enclosing(symbol_spans, first, last):
    names = set()
    for line in range(first, last + 1):
        best = None
        for start, end, name in symbol_spans:
            if start <= line <= end and (best is None or (end - start) < (best[1] - best[0])):
                best = (start, end, name)
        names.add(best[2] if best else "<module>")
    return names

req = json.load(open(sys.argv[1], encoding="utf-8"))
result = {}
for path, sides in req["files"].items():
    symbols = set()
    parsed = True
    if sides["old"]:
        blob = subprocess.run(["git", "cat-file", "blob", req["base"] + ":" + path], capture_output=True)
        if blob.returncode == 0:
            sp = spans(blob.stdout.decode("utf-8", "replace"))
            if sp is None:
                parsed = False
            else:
                for first, last in sides["old"]:
                    symbols |= enclosing(sp, first, last)
    if sides["new"]:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                sp = spans(f.read())
        except OSError:
            sp = None
        if sp is None:
            parsed = False
        else:
            for first, last in sides["new"]:
                symbols |= enclosing(sp, first, last)
    result[path] = {"symbols": sorted(symbols), "parsed": parsed}
print(json.dumps(result))
'''


def _module_candidates(workspace_dir: str, dotted: str) -> List[str]:
    rel = dotted.replace(".", os.sep)
    out = []
    for base in ("", "src"):
        root = os.path.join(workspace_dir, base) if base else workspace_dir
        out.append(os.path.join(root, rel + ".py"))
        out.append(os.path.join(root, rel, "__init__.py"))
    return out


def _local_module_file(workspace_dir: str, dotted: str) -> Optional[str]:
    """Path of a repository module, or None when the module is not part of the repo."""
    for candidate in _module_candidates(workspace_dir, dotted):
        if os.path.isfile(candidate):
            return candidate
    first = dotted.split(".")[0]
    for base in ("", "src"):
        root = os.path.join(workspace_dir, base) if base else workspace_dir
        if os.path.isdir(os.path.join(root, first)) and not first.startswith("."):
            return os.path.join(root, first)
    return None


def _defined_symbols(path: str) -> Set[str]:
    """Top-level functions/classes and class methods defined in a Python file."""
    if not path.endswith(".py") or os.path.islink(path) or not os.path.isfile(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            tree = ast.parse(f.read())
    except (SyntaxError, ValueError):
        return set()
    names: Set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        names.add(item.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def repository_symbols(workspace_dir: str) -> Set[str]:
    """Module names and top-level/method names defined anywhere in the repository's Python files."""
    names: Set[str] = set()
    scanned = 0
    for root, dirs, files in os.walk(workspace_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in files:
            if not fn.endswith(".py"):
                continue
            scanned += 1
            if scanned > MAX_SYMBOL_SCAN_FILES:
                return names
            names.add(fn[:-3])
            names.update(_defined_symbols(os.path.join(root, fn)))
    return names


def check_test_relevance(
    test_code: str,
    workspace_dir: str,
    issue_text: str,
    repo_symbols: Optional[Set[str]] = None,
) -> Optional[str]:
    """Return None when the test exercises repository code the issue is about, else a reason."""
    tree = ast.parse(test_code)
    local_modules: Set[str] = set()
    bound_from_local: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _local_module_file(workspace_dir, alias.name):
                    local_modules.add(alias.name)
                    bound_from_local.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if _local_module_file(workspace_dir, node.module):
                local_modules.add(node.module)
                for alias in node.names:
                    bound_from_local.add(alias.asname or alias.name)

    if not local_modules:
        return "the test does not import any module from the repository"

    referenced: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            referenced.add(node.id)
        elif isinstance(node, ast.Attribute):
            referenced.add(node.attr)
        elif isinstance(node, ast.alias):
            referenced.update(node.name.split("."))
            if node.asname:
                referenced.add(node.asname)
    for module in local_modules:
        referenced.update(module.split("."))

    symbols = repo_symbols if repo_symbols is not None else repository_symbols(workspace_dir)
    issue_repo_symbols = code_identifiers(issue_text) & symbols
    if issue_repo_symbols:
        if referenced & issue_repo_symbols:
            return None
        return (
            "the test does not reference any repository symbol named in the issue "
            f"({', '.join(sorted(issue_repo_symbols))})"
        )

    calls_local = any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id in bound_from_local)
            or (
                isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in bound_from_local
            )
        )
        for node in ast.walk(tree)
    )
    if calls_local:
        return None
    return "the test imports repository code but never calls it"


def _location_kind(location: Optional[str], workspace_dir: str) -> str:
    """Classify an innermost traceback frame path as 'test', 'repo', 'external' or 'unknown'."""
    if not location:
        return "unknown"
    norm = location.replace("\\", "/")
    if f"{HARNESS_DIR}/" in norm:
        return "test"
    if "site-packages/" in norm or "dist-packages/" in norm:
        return "external"
    if norm.startswith("/workspace/"):
        rel = norm[len("/workspace/"):]
    elif os.path.isabs(location):
        rel = os.path.relpath(location, workspace_dir)
        if rel.startswith(".."):
            return "external"
    else:
        rel = norm
    return "repo" if os.path.isfile(os.path.join(workspace_dir, rel)) else "external"


def _pyproject_extras(sandbox: Sandbox) -> List[str]:
    try:
        data = tomllib.loads(sandbox.read_bytes("pyproject.toml", 1024 * 1024).decode("utf-8"))
    except (OSError, ValueError, RuntimeError):
        return []
    extras = (data.get("project") or {}).get("optional-dependencies") or {}
    return [name for name in _TEST_EXTRAS if name in extras]


def _detect(sandbox: Sandbox) -> RepoSetupPlan:
    ws = sandbox.workspace_dir
    files = set(os.listdir(ws))
    py = sandbox.python_cmd
    install: List[str] = []
    reasons: List[str] = []
    manager = "none"

    if "pyproject.toml" in files or "setup.py" in files:
        extras = _pyproject_extras(sandbox) if "pyproject.toml" in files else []
        target = f".[{','.join(extras)}]" if extras else "."
        install.append(f"{py} -m pip install -e \"{target}\"")
        manager = "pip"
        reasons.append("pyproject.toml/setup.py" + (f" with extras {extras}" if extras else ""))
    if "requirements.txt" in files:
        install.append(f"{py} -m pip install -r requirements.txt")
        manager = "pip"
        reasons.append("requirements.txt")
    for extra in _EXTRA_REQUIREMENTS:
        if extra in files:
            install.append(f"{py} -m pip install -r {extra}")
            manager = "pip"
            reasons.append(extra)

    has_tests = (
        os.path.isdir(os.path.join(ws, "tests"))
        or os.path.isdir(os.path.join(ws, "test"))
        or any(name.startswith("test_") and name.endswith(".py") for name in files)
        or bool({"pytest.ini", "tox.ini", "setup.cfg", "conftest.py"} & files)
        or "pyproject.toml" in files
    )
    if not has_tests:
        return RepoSetupPlan(
            install_commands=install,
            package_manager=manager,
            reason="No Python test configuration detected.",
        )
    return RepoSetupPlan(
        install_commands=install,
        test_command=f"{py} -m pytest -q",
        package_manager=manager,
        test_framework="pytest",
        reason="Detected " + (", ".join(reasons) if reasons else "tests without dependency manifests") + ".",
    )


class PythonPack(LanguagePack):
    name = "python"
    label = "Python"
    extensions = (".py",)
    image = DEFAULT_IMAGE
    fence = "python"
    forbidden_failures = FORBIDDEN_FAILURE_TYPES
    assertion_failures = ASSERTION_FAILURE_TYPES

    def setup_plan(self, sandbox: Any) -> RepoSetupPlan:
        return _detect(sandbox)

    def suite_command(self, sandbox: Any, test_command: str, report_path: str) -> Optional[Tuple[str, str]]:
        if "pytest" in test_command:
            return f"{test_command} -p no:cacheprovider --junitxml={report_path}", report_path
        return None

    def parse_report(self, sandbox: Any, data: bytes, exit_code: int) -> TestReport:
        return parse_junit_xml(data)

    def reproduction_path(self, workspace_dir: str, test_code: str, hint: str = "") -> str:
        return REPRO_TEST_PATH

    def reproduction_command(self, sandbox: Any, test_path: str, report_path: str) -> str:
        return f"{sandbox.python_cmd} -m pytest {test_path} -p no:cacheprovider -q --junitxml={report_path}"

    def syntax_error(self, test_code: str, test_path: str) -> Optional[str]:
        try:
            ast.parse(test_code)
        except SyntaxError as exc:
            return str(exc)
        return None

    def repository_symbols(self, workspace_dir: str) -> Set[str]:
        return repository_symbols(workspace_dir)

    def check_test_relevance(self, test_code: str, workspace_dir: str, issue_text: str,
                             repo_symbols: Optional[Set[str]], test_path: str) -> Optional[str]:
        return check_test_relevance(test_code, workspace_dir, issue_text, repo_symbols)

    def location_kind(self, location: Optional[str], workspace_dir: str, test_path: str) -> str:
        return _location_kind(location, workspace_dir)

    def test_names(self, path: str, source: str) -> List[str]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        names: List[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                names.append(node.name)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                names += [f"{node.name}::{n.name}" for n in node.body
                          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]
        return names

    def definition_pattern(self, name: str) -> str:
        return rf"^\s*(async\s+def|def|class)\s+{re.escape(name)}\b"

    def module_files(self, name: str, paths: Iterable[str]) -> List[str]:
        want = name.replace(".", "/")
        return [p for p in paths if ("/" + p).endswith((f"/{want}.py", f"/{want}/__init__.py"))]

    def referenced_files(self, text: str, workspace_dir: str) -> List[str]:
        found = re.findall(r"[\w\./\-]+\.py\b", text)
        for token in re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b", text):
            candidate = f"{token}.py"
            if os.path.exists(os.path.join(workspace_dir, candidate)) and candidate not in found:
                found.append(candidate)
        return list(dict.fromkeys(found))

    def stack_traces(self, text: str) -> List[str]:
        return re.findall(r"Traceback \(most recent call last\):.*?(?:\w+Error|\w+Exception):.*", text, re.DOTALL)

    def package_manager(self, workspace_dir: str) -> str:
        try:
            files = os.listdir(workspace_dir)
        except Exception:
            return "pip"
        if "poetry.lock" in files or "pyproject.toml" in files:
            return "poetry"
        return "pipenv" if "Pipfile" in files else "pip"

    def changed_symbols(self, sandbox: Any, ranges: Dict[str, Dict[str, List[Tuple[int, int]]]]) -> Dict[str, Dict[str, object]]:
        """Runs in the sandbox, because Python's own parser reads the files there."""
        request = {
            "base": getattr(sandbox, "base_commit", None) or "HEAD",
            "files": {path: {"old": sides.get("old", []), "new": sides.get("new", [])} for path, sides in ranges.items()},
        }
        sandbox.ensure_harness_dir()
        sandbox.write_file(f"{HARNESS_DIR}/scope_symbols.py", _SYMBOL_SCRIPT)
        sandbox.write_file(f"{HARNESS_DIR}/scope_request.json", json.dumps(request))
        res = sandbox.exec(f"{sandbox.python_cmd} {HARNESS_DIR}/scope_symbols.py {HARNESS_DIR}/scope_request.json")
        unknown: Dict[str, Dict[str, object]] = {path: {"symbols": [], "parsed": False} for path in ranges}
        if res.exit_code != 0:
            return unknown
        try:
            return json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return unknown
