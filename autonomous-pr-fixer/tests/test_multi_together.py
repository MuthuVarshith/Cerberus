"""Admitted patches tested together. The gate and the joint check are real; `site/` plays the installed release."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from harness.docker_sandbox import ISOLATION_HOST_UNSAFE
from repair.multi import ManifestError, _all_used, load_manifest, run_multi
from repair.together import Admitted, check_together
from tests import repair_fixtures as fx

# api: parse("") returns None and should raise. worker: price("x") crashes and should return 0.
API = "def parse(text):\n    return int(text) if text else None\n"
API_RAISES = 'def parse(text):\n    if not text:\n        raise ValueError("empty")\n    return int(text)\n'
API_REPRO = ("import pytest\n\nfrom api.core import parse\n\n\ndef test_empty_raises():\n"
             "    with pytest.raises(ValueError):\n        parse(\"\")\n")
API_TEST = "from api.core import parse\n\n\ndef test_number():\n    assert parse(\"4\") == 4\n"
WORKER = "from api.core import parse\n\n\ndef price(text):\n    return parse(text) or 0\n"
# Correct with either api, and correct only while parse("") returns None.
WORKER_GOOD = ("from api.core import parse\n\n\ndef price(text):\n    try:\n        return parse(text) or 0\n"
               "    except ValueError:\n        return 0\n")
WORKER_FRAGILE = ("from api.core import parse\n\n\ndef price(text):\n    if text and not text.isdigit():\n        return 0\n"
                  "    return parse(text) or 0\n")
WORKER_REPRO = "from worker.jobs import price\n\n\ndef test_text_is_free():\n    assert price(\"x\") == 0\n"
WORKER_TEST = ("from worker.jobs import price\n\n\ndef test_number():\n    assert price(\"4\") == 4\n\n\n"
               "def test_empty_is_free():\n    assert price(\"\") == 0\n")
BROKEN_TEST = "\n\ndef test_already_broken():\n    assert price(\"4\") == 5\n"


def _write(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _repo(root, files, patched):
    """A repository at its base, and beside it `<name>.diff` turning `files` into `patched` (None deletes)."""
    _write(root, files)
    git = lambda *a: subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, check=True).stdout  # noqa: E731
    git("init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@localhost"), ("core.autocrlf", "false")):
        git("config", key, value)
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    _write(root, {k: v for k, v in patched.items() if v is not None})
    for rel in (k for k, v in patched.items() if v is None):
        os.remove(root / rel)
    git("add", "-A")
    (root.parent / f"{root.name}.diff").write_text(git("diff", "--cached"), encoding="utf-8", newline="\n")
    git("reset", "-q", "--hard")


def _pair(tmp_path, worker=WORKER_GOOD, layout="", api_extra=None, api_patch=None, installed="sys.path.append({!r})",
          worker_extra=None, worker_patch=None):
    _write(tmp_path / "site", {"api/__init__.py": "", "api/core.py": API})
    _repo(tmp_path / "api", {f"{layout}api/__init__.py": "", f"{layout}api/core.py": API, "tests/test_core.py": API_TEST,
                             "conftest.py": f"import os, sys\nsys.path.insert(0, os.path.abspath('{layout or '.'}'))\n",
                             **(api_extra or {})}, {f"{layout}api/core.py": API_RAISES, **(api_patch or {})})
    _repo(tmp_path / "worker", {"worker/__init__.py": "", "worker/jobs.py": WORKER, "tests/test_jobs.py": WORKER_TEST,
                                "conftest.py": f"import sys\n{installed.format(str(tmp_path / 'site'))}\n",
                                **(worker_extra or {})}, {"worker/jobs.py": worker, **(worker_patch or {})})
    _write(tmp_path, {"api_repro.py": API_REPRO, "worker_repro.py": WORKER_REPRO})


API_TASK = {"id": "api", "repo": "api", "title": "parse accepts empty text", "body": "`parse` should raise ValueError in api/core.py",
            "reproduction_test": "api_repro.py", "patch": "api.diff"}
WORKER_TASK = {"id": "worker", "repo": "worker", "title": "price crashes on text", "body": "`price` raises ValueError in worker/jobs.py",
               "reproduction_test": "worker_repro.py", "patch": "worker.diff", "uses": ["api"]}


def _load(tmp_path, *tasks):
    (tmp_path / "manifest.json").write_text(json.dumps({"name": "set", "tasks": list(tasks)}), encoding="utf-8")
    return load_manifest(str(tmp_path / "manifest.json"))


def _run(tmp_path, *tasks):
    s = run_multi(_load(tmp_path, *(tasks or (WORKER_TASK, API_TASK))), fx.config(), str(tmp_path / "o"), printer=lambda _l: None)
    with open(os.path.join(s["out_dir"], "summary.json"), encoding="utf-8") as f:
        assert json.load(f) == s
    return s, {t["id"]: t.get("together") for t in s["tasks"]}


def _check(tmp_path, *names, uses=None):
    """The joint check without the gate runs before it, from the parts of run.json it reads."""
    def admitted(name):
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path / name, capture_output=True, text=True, check=True).stdout.strip()
        run = {"reproducibility": {"base_commit_sha": base}, "regression_results": {"test_files_run_at_base": []},
               "evidence": {"reproduction_test_code": (tmp_path / f"{name}_repro.py").read_text(encoding="utf-8")}}
        (tmp_path / f"{name}.json").write_text(json.dumps(run), encoding="utf-8")
        return Admitted(str(tmp_path / name), (tmp_path / f"{name}.diff").read_text(encoding="utf-8"), str(tmp_path / f"{name}.json"))
    return check_together(admitted("worker"), {n: admitted(n) for n in names}, list(uses or names), ISOLATION_HOST_UNSAFE)


@pytest.mark.parametrize("uses,problem", [(["nope"], "no task in this manifest: nope"), (["worker"], "cannot use itself")])
def test_uses_is_checked_before_anything_runs(tmp_path, uses, problem):
    _pair(tmp_path)
    with pytest.raises(ManifestError, match=problem):
        _load(tmp_path, API_TASK, {**WORKER_TASK, "uses": uses})


def test_a_pair_that_works_is_admitted_on_the_patched_copy(tmp_path):
    _pair(tmp_path)
    s, joint = _run(tmp_path)
    assert (s["admitted"], s["set_admitted"], s["finished"]) == (2, True, True), s
    assert joint["api"] is None and joint["worker"]["status"] == "PASSED"
    assert joint["worker"]["imported"] == {"api": ["api", "api.core"]} and joint["worker"]["suite_tests"] == 2
    assert "worker with the patched api: passed" in s["note"] and "No other combination" in s["note"]


def test_a_src_layout_is_imported_from_below_src(tmp_path):
    _pair(tmp_path, layout="src/", worker=WORKER_FRAGILE, api_patch={"test_more.py": "", "README.md": "Parses.\n"})
    row = _check(tmp_path, "api")
    assert row["status"] == "FAILED" and row["imported"] == {"api": ["api", "api.core"]}


def test_patches_admitted_alone_that_break_together_are_not_a_set(tmp_path):
    _pair(tmp_path, worker=WORKER_FRAGILE)
    s, joint = _run(tmp_path)
    assert [t["status"] for t in s["tasks"]] == ["ADMITTED", "ADMITTED"] and s["set_admitted"] is False
    assert joint["worker"]["status"] == "FAILED"
    assert joint["worker"]["failed_tests"] == ["tests.test_jobs::test_empty_is_free"]
    assert "worker with the patched api: failed" in s["note"]


def test_without_uses_the_same_pair_behaves_as_before(tmp_path):
    _pair(tmp_path, worker=WORKER_FRAGILE)
    s, joint = _run(tmp_path, API_TASK, {k: v for k, v in WORKER_TASK.items() if k != "uses"})
    assert s["set_admitted"] is True and joint == {"api": None, "worker": None}
    assert s["note"] == "Each repository was verified on its own. The patches were not tested together."


def test_a_failure_that_was_there_before_is_reported_not_blamed(tmp_path):
    _pair(tmp_path, worker_extra={"tests/test_jobs.py": WORKER_TEST + BROKEN_TEST})
    row = _check(tmp_path, "api")
    assert row["status"] == "PASSED" and row["already_failing"] == ["tests.test_jobs::test_already_broken"]


def test_a_test_that_is_now_skipped_is_a_failure(tmp_path):
    skips = ("import pytest\n\nfrom api import core\n\n\ndef test_empty():\n    try:\n        assert core.parse(\"\") is None\n"
             "    except ValueError:\n        pytest.skip(\"new api\")\n")
    _pair(tmp_path, worker_extra={"tests/test_skip.py": skips})
    row = _check(tmp_path, "api")
    assert row["status"] == "FAILED" and row["failed_tests"] == ["tests.test_skip::test_empty (now skipped)"]


def test_lines_the_patch_added_to_old_tests_cannot_silence_them(tmp_path):
    silenced = WORKER_TEST.replace("def test_empty", "import pytest\n\n\n@pytest.mark.skip\ndef test_empty")
    _pair(tmp_path, worker=WORKER_FRAGILE, worker_extra={".cerberus.yml": "scope:\n  allowed_paths: ['**']\n"},
          worker_patch={"tests/test_jobs.py": silenced})
    s, joint = _run(tmp_path)
    assert s["admitted"] == 2 and joint["worker"]["status"] == "FAILED"


def test_an_installed_copy_that_wins_is_not_admitted(tmp_path):
    _pair(tmp_path, installed="sys.path.insert(0, {!r})")
    s, joint = _run(tmp_path)
    assert s["admitted"] == 2 and s["set_admitted"] is False
    assert joint["worker"]["status"] == "COULD_NOT_RUN" and "not imported from the patched api but from" in joint["worker"]["message"]
    assert "could not run, so not tested" in s["note"]


@pytest.mark.parametrize("kw,problem", [
    ({"worker_extra": {"api/__init__.py": "", "api/core.py": API}}, "not imported from the patched api"),
    ({"worker_extra": {".cerberus.yml": f"test:\n  command: env -u PYTHONPATH -u PYTEST_ADDOPTS {sys.executable} -m pytest -q\n"}},
     "did not pass PYTHONPATH"),
    ({"api_extra": {"api/fast.pyx": ""}}, "compiled code"),
    ({"api_extra": {"pyproject.toml": "[project]\nname = 'api'\n"}, "api_patch": {"pyproject.toml": "[project]\nname = 'api2'\n"}},
     "only take effect when it is installed: pyproject.toml"),
    ({"api_extra": {"old.py": "X = 1\n"}, "api_patch": {"old.py": None}}, "only take effect when it is installed: old.py"),
    ({"api_patch": {"api/core.py": None, "api/other.py": "X = 1\n"}, "worker_extra": {"tests/test_jobs.py": "import json\n\n\ndef test_ok():\n    assert json\n"},
      "worker": "def price(text):\n    return 0\n"}, "never imported the patched api"),
])
def test_what_cannot_be_shown_could_not_run(tmp_path, kw, problem):
    _pair(tmp_path, **kw)
    row = _check(tmp_path, "api")
    assert row["status"] == "COULD_NOT_RUN" and problem in row["message"], row


def test_a_namespace_shared_with_an_installed_copy_could_not_run(tmp_path):
    _pair(tmp_path, api_patch={"api/__init__.py": None})   # the last sys.path entry now has the only regular package
    row = _check(tmp_path, "api")
    assert row["status"] == "COULD_NOT_RUN" and "not imported from the patched api" in row["message"]
    os.remove(tmp_path / "site" / "api" / "__init__.py")   # and now both are portions of one namespace
    row = _check(tmp_path, "api")
    assert row["status"] == "COULD_NOT_RUN" and "not imported from the patched api" in row["message"]


def test_repositories_may_use_each_other(tmp_path):
    _pair(tmp_path)
    m = _load(tmp_path, WORKER_TASK, {**API_TASK, "uses": ["worker"]})
    assert [_all_used(m, t) for t in m.tasks] == [["api"], ["worker"]]


def test_an_indirect_provider_is_patched_too(tmp_path):
    core = {"core/__init__.py": "", "core/text.py": "def clean(text):\n    return text\n"}
    api = "from core.text import clean\n\n\n" + API_RAISES.replace("int(text)", "int(clean(text))")
    _pair(tmp_path, api_patch={"api/core.py": api})
    _write(tmp_path / "site", core)
    _repo(tmp_path / "core", core, {"core/text.py": "def clean(text):\n    return text.strip()\n"})
    _write(tmp_path, {"core_repro.py": ""})
    m = _load(tmp_path, WORKER_TASK, {**API_TASK, "uses": ["core"]}, {**API_TASK, "id": "core", "repo": "core"})
    assert _all_used(m, m.tasks[0]) == ["api", "core"]
    row = _check(tmp_path, "api", "core", uses=["api"])
    assert row["status"] == "PASSED" and row["imported"] == {"api": ["api", "api.core"], "core": ["core", "core.text"]}


def test_joint_checks_wait_for_every_admission(tmp_path):
    _pair(tmp_path, worker=WORKER.replace("or 0", "or 0  # no fix"))
    s, joint = _run(tmp_path)
    assert joint["worker"]["status"] == "NOT_RUN" and (s["finished"], s["set_admitted"]) == (True, False)
    assert "did not run" in s["note"]
