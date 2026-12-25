"""evaluation/real_bugs.py: how a case is set up. No Docker, no network, no model."""
import os
import re

import pytest

from evaluation import real_bugs


def test_issue_title_is_the_subject_or_the_pull_request_title():
    assert real_bugs.issue_title("Fix a crash (#12)\n\nLong text") == "Fix a crash"
    assert real_bugs.issue_title("Merge pull request #7 from a/b\n\nFix the other crash\n") == "Fix the other crash"


def test_setup_installs_test_extras_and_nested_dependency_groups(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "p"\n[project.optional-dependencies]\ntest = ["pytest"]\ndocs = ["sphinx"]\n'
        '[dependency-groups]\ntests = ["pytest>=8", {include-group = "Extra_Tools"}]\nextra-tools = ["hypothesis"]\ndev = ["tox"]\n')
    assert real_bugs._setup_commands(str(tmp_path)) == [
        'python -m pip install -e ".[test]"', "python -m pip install 'pytest>=8' hypothesis"]


def test_configure_commits_a_config_the_gate_accepts(tmp_path):
    from harness.repo_config import load_repo_config

    repo = str(tmp_path)
    real_bugs._git(repo, "init", "--quiet")
    base = real_bugs.configure(repo, {"source_files": ["src/p/a.py", "single.py"]})
    config = load_repo_config(repo)
    assert config.scope.allowed_paths == ["single.py", "src/**"] and config.setup == ["python -m pip install -e ."]
    assert real_bugs._git(repo, "rev-parse", "HEAD").strip() == base


def test_every_case_is_pinned_and_after_the_model():
    cases = real_bugs.load_cases()
    assert len({c["id"] for c in cases}) == len(cases) >= 10
    for c in cases:
        assert re.fullmatch(r"[0-9a-f]{40}", c["base_commit"]) and re.fullmatch(r"[0-9a-f]{40}", c["fix_commit"])
        assert c["date"] >= "2026" and c["fail_to_pass"] and "rejected" not in c
        assert all(t.startswith(c["test_path"] + "::") for t in c["fail_to_pass"])
        assert not os.path.isabs(c["source_files"][0])


def test_an_unknown_case_is_refused():
    with pytest.raises(SystemExit):
        real_bugs.load_cases(["nope"])
