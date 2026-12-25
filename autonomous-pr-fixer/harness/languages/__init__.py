"""Language packs, and the choice of one for a workspace."""
from __future__ import annotations

import os
from typing import Any, Optional

from harness.languages import js_source
from harness.languages.base import LanguagePack, RepoSetupPlan, code_identifiers  # noqa: F401
from harness.languages.javascript import JavaScriptPack
from harness.languages.python import PythonPack

PYTHON = PythonPack()

_PYTHON_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "tox.ini")


def detect_language(workspace_dir: str, test_name: str = "") -> str:
    """The language of the bug. The reproduction test's file name says it; otherwise the project's manifests do.

    A project with both kinds of manifest (a Python package whose documentation needs npm, or a Django site
    with a React front end) counts as what most of its source files are.
    """
    if test_name.endswith(js_source.SCRIPT_EXTENSIONS):
        return "javascript"
    if test_name.endswith(".py") or not os.path.isfile(os.path.join(workspace_dir, "package.json")):
        return "python"
    if not any(os.path.isfile(os.path.join(workspace_dir, m)) for m in _PYTHON_MANIFESTS):
        return "javascript"
    python = sum(name.endswith(".py") for root, dirs, files in os.walk(workspace_dir) if ".git" not in root.split(os.sep) for name in files)
    return "javascript" if sum(1 for _ in js_source.source_files(workspace_dir)) > python else "python"


def select_language(sandbox: Any, configured: Optional[str] = None, test_name: str = "", test_command: Optional[str] = None) -> LanguagePack:
    """Prepare a fresh sandbox for the workspace's language. Call it before anything runs there."""
    if (configured or detect_language(sandbox.workspace_dir, test_name)) == "python":
        return PYTHON
    pack = JavaScriptPack(sandbox.workspace_dir, test_command)
    sandbox.use_language(pack)
    return pack


def language_of(sandbox: Any) -> LanguagePack:
    return getattr(sandbox, "language", None) or PYTHON


def reproduction_test_path(sandbox: Any) -> str:
    """Where this workspace's reproduction test is, or will be."""
    from harness.languages.python import REPRO_TEST_PATH
    return getattr(sandbox, "reproduction_test_path", None) or REPRO_TEST_PATH


def place_reproduction_test(sandbox: Any, test_code: str, test_name: str = "") -> str:
    """Decide where the test goes, before it is written."""
    sandbox.reproduction_test_path = language_of(sandbox).reproduction_path(sandbox.workspace_dir, test_code, test_name)
    return sandbox.reproduction_test_path
