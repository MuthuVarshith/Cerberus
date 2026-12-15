"""
Phase 0 audit probes (CERBERUS X). Not part of the product test suite: they live under
docs/cerberus-x/ and are run explicitly, from autonomous-pr-fixer/:

    python -m pytest -q -p no:cacheprovider ../docs/cerberus-x/probes/test_phase0_probes.py

Each test ASSERTS THE CURRENT (insecure or surprising) BEHAVIOUR found by reading the code on
upgrade/final @ 053e381, so a passing test means "finding reproduced". They drive the real
CerberusApp / IssueRepairService code with the repository's own FakeGitHub from
tests/test_github_app.py; only network, git hosting and the CLI subprocess are stubbed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, "..", "..", "..", "autonomous-pr-fixer"))
sys.path.insert(0, PROJECT)

from tests.test_github_app import FakeGitHub, _app  # noqa: E402


class AuditGitHub(FakeGitHub):
    """FakeGitHub that records permission lookups and accepts the issue-flow calls."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.permission_calls = []

    def collaborator_permission(self, owner, repo, user):
        self.permission_calls.append(user)
        return super().collaborator_permission(owner, repo, user)

    def update_issue_comment(self, *a, **kw):
        return None

    def create_issue_comment(self, owner, repo, number, body):
        super().create_issue_comment(owner, repo, number, body)
        return len(self.comments)


def _sync_payload(sender: str, head_sha: str = "a" * 40):
    return {
        "action": "synchronize",
        "sender": {"login": sender, "type": "User"},
        "installation": {"id": 5},
        "repository": {"full_name": "acme/widgets"},
        "pull_request": {"number": 3, "labels": [{"name": "cerberus"}],
                         "head": {"sha": head_sha, "repo": {"full_name": "acme/widgets"}}},
    }


# --------------------------------------------------------------------------- F-GH-1
def test_probe_synchronize_on_labeled_pr_skips_permission_check(tmp_path):
    """Known gap: a push to a same-repo PR that carries the label is queued for a user
    the App would otherwise refuse (permission 'none'), and no permission lookup happens."""
    gh = AuditGitHub(permissions={"mallory": "none"})
    app = _app(tmp_path, gh)
    response, job = app.route("pull_request", "d-sync-1", _sync_payload("mallory"))
    assert response["status"] == "queued" and job is not None and job.requested_by == "mallory"
    assert gh.permission_calls == []          # no fresh write-permission check


# --------------------------------------------------------------------------- F-GH-2
def test_probe_synchronize_bypasses_rate_limits(tmp_path):
    """app_service.py:268 applies _rate_limit only when needs_permission is True."""
    gh = AuditGitHub(permissions={"alice": "write"})
    app = _app(tmp_path, gh, max_runs_per_hour=1, user_cooldown_seconds=10_000)
    queued = 0
    for i in range(5):
        response, job = app.route("pull_request", f"d-sync-{i}", _sync_payload("alice", head_sha=f"{i}" * 40))
        queued += response["status"] == "queued"
    assert queued == 5                         # cap of 1/hour and 10 000 s cooldown not applied


# --------------------------------------------------------------------------- F-GH-3
def test_probe_verify_runs_head_at_execution_time_not_at_approval(tmp_path):
    """A maintainer labels the PR at head A; the job executes whatever head the PR has when the
    worker picks it up (app_service.py:348-349), here B, and reports the Check Run on B."""
    approved, pushed_later = "a" * 40, "b" * 40
    gh = AuditGitHub(permissions={"alice": "maintain"},
                     pull={"head": {"sha": pushed_later}, "base": {"sha": "c" * 40}, "title": "t", "body": ""})
    seen = {}

    def runner(argv, env, timeout, log_path):
        seen["argv"] = argv
        return 0, False

    app = _app(tmp_path, gh, runner=runner)
    payload = _sync_payload("alice", head_sha=approved)
    payload["action"] = "labeled"
    payload["label"] = {"name": "cerberus"}
    response, job = app.route("pull_request", "d-label", payload)
    assert job.head_sha == approved

    class Repos:
        def prepare(self, owner, repo, token, refs):
            return str(tmp_path)

    app.repos = Repos()
    app._pr_reproduction_test = lambda *a: (str(tmp_path / "t.py"), "")
    app.execute(job)
    assert gh.check_runs[99]["head_sha"] == pushed_later
    assert seen["argv"][seen["argv"].index("--head") + 1] == pushed_later


# --------------------------------------------------------------------------- F-GH-4
def test_probe_issue_fix_uses_issue_body_at_execution_time(tmp_path):
    """`/cerberus fix` is authorised against the issue body in the webhook payload
    (app_service.py:301), but run_fix re-reads the issue (issue_service.py:142-146). Whoever can
    edit the issue body (its author, who needs no write access) chooses the test and the text
    that actually run, after the maintainer's command."""
    reviewed = "```python\ndef test_reviewed():\n    assert 1 == 1\n```\n"
    swapped = "```python\nimport os\n\ndef test_swapped():\n    assert os.system('echo swapped') == 0\n```\n"
    gh = AuditGitHub(permissions={"alice": "write"}, issue={"title": "bug", "body": swapped})

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (["init", "-q"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/cerberus/default", "HEAD"], cwd=repo, check=True)
    captured = {}

    def runner(argv, env, timeout, log_path):
        spec = json.load(open(argv[argv.index("--spec") + 1], encoding="utf-8"))
        captured["repro"] = open(spec["repro_test_path"], encoding="utf-8").read()
        captured["body"] = spec["issue_body"]
        return 0, False

    app = _app(tmp_path, gh, runner=runner)

    class Repos:
        def prepare(self, owner, repo_name, token, refs):
            return str(repo)

    app.repos = Repos()
    payload = {
        "action": "created", "sender": {"login": "alice", "type": "User"}, "installation": {"id": 5},
        "repository": {"full_name": "acme/widgets", "default_branch": "main"},
        "issue": {"number": 7, "body": reviewed},
        "comment": {"body": "/cerberus fix", "user": {"login": "alice"}, "author_association": "MEMBER"},
    }
    response, job = app.route("issue_comment", "d-fix", payload)
    assert response["status"] == "queued"
    app.execute(job)
    assert "test_swapped" in captured["repro"] and "test_reviewed" not in captured["repro"]
    assert "swapped" in captured["body"]
