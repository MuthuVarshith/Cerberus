"""evaluation/real_bugs_languages.py: how a Java or C# case is chosen and set up. No Docker, no network, no model."""
import os

import pytest

from evaluation import real_bugs_languages as rb
from evaluation.real_bugs import _git
from repair import prompts
from repair.orchestration import prompts as graph_prompts

SOURCE, TEST = "src/main/java/p/A.java", "src/test/java/p/ATest.java"


def _commit(repo, title, files):
    for path, text in files.items():
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "--quiet", "-m", title)


def test_only_small_fixes_with_one_test_file_are_candidates(tmp_path):
    repo = str(tmp_path)
    _git(repo, "init", "--quiet")
    _git(repo, "remote", "add", "origin", "https://example.org/x/My.Lib.git")
    _commit(repo, "Start", {SOURCE: "class A {}\n", TEST: "class ATest {}\n", "pom.xml": "<project/>\n"})
    _commit(repo, "Fix the crash (#3)", {SOURCE: "class A { int a; }\n", TEST: "class ATest { int a; }\n", "src/changes/changes.xml": "<a/>\n"})
    _commit(repo, "Fix without a test", {SOURCE: "class A { int b; }\n"})
    _commit(repo, "Fix with a build change", {SOURCE: "class A { int c; }\n", TEST: "class ATest { int c; }\n", "pom.xml": "<project></project>\n"})
    _commit(repo, "Fix a lot", {SOURCE: "class A {\n" + "int d;\n" * 80 + "}\n", TEST: "class ATest { int d; }\n"})
    _commit(repo, "Prefix names", {SOURCE: "class A { int e; }\n", TEST: "class ATest { int e; }\n"})
    _commit(repo, "Fix with a huge test", {SOURCE: "class A { int f; }\n", TEST: "//" + "x" * rb.MAX_TEST_BYTES})
    case, = rb.candidates(repo, "java")
    assert case["title"] == "Fix the crash" and case["id"].startswith("my-lib-")
    assert (case["source_files"], case["test_path"], case["changed_lines"]) == ([SOURCE], TEST, 2)


def test_configure_allows_the_top_folder_and_leaves_the_setup_to_cerberus(tmp_path):
    from harness.repo_config import load_repo_config

    _git(str(tmp_path), "init", "--quiet")
    base = rb.configure(str(tmp_path), {"source_files": [SOURCE, "Lib/B.java"]})
    config = load_repo_config(str(tmp_path))
    assert config.scope.allowed_paths == ["Lib/**", "src/**"] and config.setup is None
    assert _git(str(tmp_path), "rev-parse", "HEAD").strip() == base


@pytest.mark.parametrize("path,fence", [("test_a.py", "python"), ("a.test.ts", "typescript"), (TEST, "java"), ("t/ATests.cs", "csharp")])
def test_the_prompt_names_the_language_of_the_test(path, fence):
    assert f"\n```{fence}\nTEST\n```" in prompts.task_prompt("1", "t", "b", "TEST", path, 3, 50)
    assert f"\n```{fence}\nTEST\n```" in graph_prompts._issue({"issue_id": "1", "title": "t", "body": "b", "reproduction_test": "TEST"}, path)
