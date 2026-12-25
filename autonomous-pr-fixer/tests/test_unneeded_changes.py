"""Files a fix does not need: refused by the gate, and scratch files dropped by the agent before it submits."""
import json
import os
import subprocess

import pytest

import main
from agents.patch_sources import DiffPatchSource
from harness.diff_utils import WorkspaceChanges
from harness.scope_gate import default_scope_patterns
from repair.workspace import unused_new_files
from tests import repair_fixtures as fx
from tests.test_repair_gate_integration import _edit, _run, call, respond

VERSION_TEST = "import calc\n\n\ndef test_version():\n    assert calc.VERSION == '1.0.0'\n"


def _repo(tmp_path, extra):
    repo = fx.make_repo(str(tmp_path))
    _write(repo, extra)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "more"], cwd=repo, check=True)
    return repo


def _write(repo, files):
    for rel, text in files.items():
        path = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def _gate(tmp_path, monkeypatch, repo, changed, **kwargs):
    _write(repo, changed)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    diff = subprocess.run(["git", "diff", "--cached", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout
    subprocess.run(["git", "reset", "-q", "--hard"], cwd=repo, check=True)
    monkeypatch.setenv("RUN_ARTIFACTS_DIR", str(tmp_path / "out"))
    admitted = main.run_pipeline(repo_dir=repo, issue_number=1, issue_title=fx.TITLE, issue_body=fx.BODY, repro_test_code=fx.REPRO,
                                 patch_source=DiffPatchSource([diff], name="test"), run_id="r", **kwargs)
    run = json.loads((tmp_path / "out" / "r" / "run.json").read_text(encoding="utf-8"))
    return admitted, run, diff


FIXED = fx.FILES["calc/rates.py"].replace(fx.OLD, fx.GOOD)


def test_a_change_that_only_makes_an_unrelated_failing_test_pass_is_refused(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"calc/__init__.py": "VERSION = '0.0.1'\n", "tests/test_version.py": VERSION_TEST})
    admitted, run, _ = _gate(tmp_path, monkeypatch, repo, {"calc/rates.py": FIXED, "calc/__init__.py": "VERSION = '1.0.0'\n"})
    assert run["baseline"]["failing"] == ["tests.test_version::test_version"]
    assert not admitted and run["refusal"]["code"] == "SCOPE_VIOLATION"
    assert run["blast_radius"]["unneeded_files"] == ["calc/__init__.py"] and run["blast_radius"]["unauthorized_files"] == []


@pytest.mark.parametrize("setting, change", [("allow_unneeded_changes: true", False), ("allow_unneeded_changes: false", True)])
def test_the_owner_or_a_persons_change_may_hold_more_than_the_fix(tmp_path, monkeypatch, setting, change):
    repo = _repo(tmp_path, {".cerberus.yml": f"scope:\n  allowed_paths: ['calc/*']\n  {setting}\n"})
    admitted, run, _ = _gate(tmp_path, monkeypatch, repo, {"calc/rates.py": FIXED, "calc/__init__.py": "X = 1\n"}, verify_change=change)
    assert admitted and run["blast_radius"]["unneeded_files"] == ["calc/__init__.py"]


def test_a_fix_in_two_files_of_the_package_is_admitted_by_default(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"calc/__init__.py": ""} | {"calc/keep.py": ""})
    admitted, run, diff = _gate(tmp_path, monkeypatch, repo, {
        "calc/rates.py": "from calc.zero import guard\n\n\ndef percent(part, whole):\n    return guard(part, whole)\n",
        "calc/zero.py": "def guard(part, whole):\n    return part / whole * 100 if whole else 0.0\n"})
    assert admitted and run["blast_radius"]["unneeded_files"] == []
    assert run["diff_files"] == ["calc/rates.py", "calc/zero.py"] and run["evidence"]["diff"].strip() == diff.strip()


def test_a_file_only_the_existing_tests_need_is_part_of_the_fix(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"calc/label.py": "from calc.rates import SCALE\n",
                            "calc/rates.py": "SCALE = 100\n\n\n" + fx.FILES["calc/rates.py"],
                            "tests/test_label.py": "import calc.label\n\n\ndef test_label():\n    assert calc.label\n"})
    admitted, run, _ = _gate(tmp_path, monkeypatch, repo, {"calc/rates.py": FIXED, "calc/label.py": "SCALE = 100\n"})
    assert admitted and run["blast_radius"]["unneeded_files"] == []


@pytest.mark.parametrize("fails_on_base_too", [True, False])
def test_a_new_failure_is_rechecked_without_the_patch(tmp_path, monkeypatch, fails_on_base_too):
    # The test passes in the first suite run (the baseline) and fails later: always, or only with the patch.
    guard = "" if fails_on_base_too else " and 'whole == 0' in open('calc/rates.py').read()"
    repo = _repo(tmp_path, {"tests/test_flaky.py": (
        "import os\n\n\ndef test_flaky():\n    seen = os.path.exists('.cerberus/seen')\n    open('.cerberus/seen', 'w').close()\n"
        f"    assert not (seen{guard})\n")})
    admitted, run, _ = _gate(tmp_path, monkeypatch, repo, {"calc/rates.py": FIXED})
    assert admitted is fails_on_base_too
    assert run["regression_results"]["flaky_tests"] == (["tests.test_flaky::test_flaky"] if fails_on_base_too else [])


def test_the_default_scope_does_not_cover_tests(tmp_path, monkeypatch):
    repo = _repo(tmp_path, {"calc/tests/__init__.py": ""})
    admitted, run, _ = _gate(tmp_path, monkeypatch, repo, {"calc/rates.py": FIXED, "calc/tests/conftest.py": "X = 1\n"})
    assert not admitted and run["blast_radius"]["unauthorized_files"] == ["calc/tests/conftest.py"]


def test_default_scope_is_the_package_of_the_localized_file():
    assert default_scope_patterns("src/pkg/a/b.py") == ["src/pkg/*"]
    assert default_scope_patterns("pkg/a/b.py") == ["pkg/*"]
    assert default_scope_patterns("single.py") == []


def test_new_files_that_the_patch_uses_are_kept():
    def section(path, text):
        return f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+{text}\n"
    diff = ("diff --git a/pkg/a.py b/pkg/a.py\n--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1 +1,2 @@\n x\n+from pkg.used import f\n"
            + section("pkg/used.py", "from pkg.deep import f") + section("pkg/deep.py", "f = 1")
            + section("tmp_debug.py", "import tmp_other") + section("tmp_other.py", "print(1)") + section("pkg/data.json", "{}"))
    new = ["pkg/used.py", "pkg/deep.py", "tmp_debug.py", "tmp_other.py", "pkg/data.json"]
    assert unused_new_files(WorkspaceChanges(diff, files=["pkg/a.py", *new], new_files=new)) == ["tmp_debug.py", "tmp_other.py"]


def test_the_agents_debug_script_is_not_submitted(tmp_path):
    state, _ = _run(tmp_path, [
        respond(_edit(fx.GOOD), call("edit_file", path="tmp_debug.py", old_text="", new_text="import calc.rates\n")),
        respond(call("submit_patch", root_cause="guard")),
    ])
    assert state.attempts[0].left_out_files == ["tmp_debug.py"] and "tmp_debug.py" in state.attempts[0].feedback.message
    assert state.final_status.value == "ADMITTED" and state.changed_files == ["calc/rates.py"]
