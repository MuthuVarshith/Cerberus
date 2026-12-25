"""Language packs, and the choice of one for a workspace."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Type

from harness.languages.base import LanguagePack, RepoSetupPlan, code_identifiers  # noqa: F401
from harness.languages.csharp import CSharpPack
from harness.languages.java import JavaPack
from harness.languages.javascript import JavaScriptPack
from harness.languages.python import PythonPack
from harness.languages.source import walk_files
from harness.languages.source_pack import SourcePack

PYTHON = PythonPack()

#: Every language but Python, which came first and has its own rules. A pack is made per workspace.
PACKS: Dict[str, Type[SourcePack]] = {pack.name: pack for pack in (JavaScriptPack, JavaPack, CSharpPack)}
LANGUAGES = ("python", *PACKS)
#: Environment variables that replace a language's sandbox image.
IMAGE_VARIABLES = tuple(f"CERBERUS_SANDBOX_IMAGE_{name.upper()}" for name in PACKS)

_PYTHON_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "tox.ini")


def detect_language(workspace_dir: str, test_name: str = "") -> str:
    """The language of the bug. The reproduction test's file name says it; otherwise the project's manifests do.

    A project with several kinds of manifest (a Python package whose documentation needs npm, or a Django site
    with a React front end) counts as what most of its source files are.
    """
    if test_name.endswith(".py"):
        return "python"
    for name, pack in PACKS.items():
        if test_name.endswith(pack.extensions):
            return name
    found = [name for name, pack in PACKS.items() if pack.is_project(workspace_dir)]
    if any(os.path.isfile(os.path.join(workspace_dir, m)) for m in _PYTHON_MANIFESTS):
        found.insert(0, "python")
    if len(found) < 2:
        return found[0] if found else "python"
    files = {name: sum(1 for path in (PACKS[name].source_files(workspace_dir) if name in PACKS else walk_files(workspace_dir, (".py",)))
                       if name not in PACKS or not path.endswith(PACKS[name].markup)) for name in found}
    return max(found, key=lambda name: files[name])  # the first of equals


def packs_for(path: str) -> List[Type[SourcePack]]:
    """The languages a file can belong to, by its ending."""
    return [pack for pack in PACKS.values() if path.endswith(pack.extensions)]


def fence_for(path: str) -> str:
    """The language of a Markdown code block that shows this file."""
    return next((pack.fence for pack in packs_for(path)), PYTHON.fence)


def is_test_path(path: str) -> bool:
    """Whether one of these languages counts a file as part of its tests."""
    return any(pack.is_test_path(path) for pack in PACKS.values())


def is_test_setup(path: str) -> bool:
    """Whether a file changes how other tests of one of these languages run."""
    return any(pack.is_test_setup(path) for pack in PACKS.values())


def is_build_file(path: str) -> bool:
    return any(pack.is_build_file(path) for pack in PACKS.values())


def select_language(sandbox: Any, configured: Optional[str] = None, test_name: str = "", test_command: Optional[str] = None) -> LanguagePack:
    """Prepare a fresh sandbox for the workspace's language. Call it before anything runs there."""
    name = configured or detect_language(sandbox.workspace_dir, test_name)
    if name == "python":
        return PYTHON
    pack = PACKS[name](sandbox.workspace_dir, test_command)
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
