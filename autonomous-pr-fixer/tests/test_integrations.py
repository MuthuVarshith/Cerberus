"""Monitoring endpoints, Slack, Jira and the MCP server. No network and no real accounts."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

import github.webhook_handler as wh
from github.run_store import RunStore
from harness.docker_sandbox import ISOLATION_HOST_UNSAFE
from integrations import jira, slack
from integrations.mcp_server import CerberusMCP, serve
from repair.cli import main as agent_main
from tests import repair_fixtures as fx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# -------------------------------------------------------------- monitoring

class _App:
    def __init__(self, store):
        self.store = store


@pytest.fixture
def store(monkeypatch):
    s = RunStore(":memory:")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "x")
    wh.set_cerberus_app(_App(s))
    yield s
    wh.set_cerberus_app(None)


def test_metrics_are_hidden_without_a_token_and_need_it_otherwise(store, monkeypatch):
    client = TestClient(wh.app)
    monkeypatch.delenv("CERBERUS_METRICS_TOKEN", raising=False)
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("CERBERUS_METRICS_TOKEN", "t0ken")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"authorization": "Bearer wrong"}).status_code == 401
    empty = client.get("/metrics", headers={"authorization": "Bearer t0ken"})
    assert empty.status_code == 200 and "cerberus_repairs_finished 0" in empty.text


def test_metrics_report_repairs_without_naming_the_repository(store, monkeypatch):
    monkeypatch.setenv("CERBERUS_METRICS_TOKEN", "t0ken")
    for i, (status, cost) in enumerate([("admitted", 0.5), ("refused", 0.25), ("rejected", None), ("queued", None)]):
        store.create_run(f"r{i}", f"d{i}", "secret-org/repo", "issue_fix", i, None, "someone")
        store.create_issue_run(f"r{i}", "secret-org/repo", i)
        store.update_issue_run(f"r{i}", status=status, attempts=2, cost_usd=cost)
    text = TestClient(wh.app).get("/metrics", headers={"authorization": "Bearer t0ken"}).text
    for line in ("cerberus_repairs_finished 3", "cerberus_repairs_admitted 2", "cerberus_repair_attempts 6",
                 "cerberus_repair_cost_usd 0.75", "cerberus_repairs_cost_unknown 1",
                 'cerberus_issue_runs{status="queued"} 1'):
        assert line in text.splitlines()
    assert "secret-org" not in text and "someone" not in text


def test_ready_needs_configuration(store, monkeypatch):
    client = TestClient(wh.app)
    assert client.get("/ready").status_code == 200
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET")
    assert client.get("/ready").status_code == 503


# ------------------------------------------------------------------- slack

def test_slack_is_off_by_default_and_only_posts_to_slack(monkeypatch):
    sent = []

    def post(url, body):
        sent.append((url, body))
        return 200

    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    assert slack.notify("x", post) is False
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com.evil.example/services/a")
    assert slack.notify("x", post) is False and sent == []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/a")
    assert slack.notify("hello", post) is True and sent[0][1] == {"text": "hello"}


def test_slack_failure_never_raises_or_logs_the_url(monkeypatch, caplog):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/SECRETPART")

    def post(url, body):
        raise RuntimeError(f"cannot reach {url}")

    assert slack.notify("x", post) is False
    assert "SECRETPART" not in caplog.text and "RuntimeError" in caplog.text


def test_slack_message_escapes_control_characters():
    row = {"repo": "o/r", "issue_number": 3, "run_id": "<!channel>", "status": "admitted"}
    text = slack.repair_message(row, {"attempts": 1, "estimated_cost": None})
    assert "<!channel>" not in text and "/cerberus approve" in text and "cost not known" in text


# -------------------------------------------------------------------- jira

@pytest.fixture
def jira_env(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://site.atlassian.net/")
    monkeypatch.setenv("JIRA_EMAIL", "bot@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")


def test_jira_issue_is_read_with_its_test_block(jira_env):
    calls = []

    def transport(method, url, auth, body):
        calls.append((method, url, body))
        return 200, {"fields": {"summary": "Broken", "description":
                                "Steps\n{code:python|title=x}\ndef test_a():\n    assert f() == 1\n{code}\nend"}}

    client = jira.JiraClient(transport)
    issue = client.issue("SHOP-12")
    assert (issue.number, issue.title, issue.reproduction_test) == (12, "Broken", "def test_a():\n    assert f() == 1\n")
    client.comment("SHOP-12", "done {noformat} x")
    assert calls[1][0] == "POST" and calls[1][2]["body"].count("{noformat}") == 2


def test_jira_refuses_bad_keys_plain_http_and_hides_details(jira_env, monkeypatch):
    client = jira.JiraClient(lambda *a: (403, {"errorMessages": ["tok"]}))
    with pytest.raises(jira.JiraError, match="not a Jira issue key"):
        client.issue("../../admin")
    with pytest.raises(jira.JiraError) as err:
        client.issue("SHOP-1")
    assert "403" in str(err.value) and "tok" not in str(err.value)
    monkeypatch.setenv("JIRA_BASE_URL", "http://site")
    with pytest.raises(jira.JiraError, match="https"):
        jira.JiraClient()


def test_jira_without_a_test_block():
    assert jira.extract_test("{code}\nprint(1)\n{code}") == ""


def test_run_needs_an_issue_and_a_test(tmp_path, capsys):
    assert agent_main(["run", "--repo", str(tmp_path), "--issue", "x"]) == 2
    assert "--jira KEY" in capsys.readouterr().err


# --------------------------------------------------------------------- mcp

def _call(server, name, **arguments):
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
    return reply["result"]["isError"], reply["result"]["content"][0]["text"]


def test_mcp_protocol_basics(tmp_path):
    out = io.StringIO()
    lines = ['{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}',
             '{"jsonrpc":"2.0","method":"notifications/initialized"}', "not json", "[]",
             '{"jsonrpc":"2.0","id":2,"method":"tools/list"}', '{"jsonrpc":"2.0","id":3,"method":"nope"}',
             '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"rm"}}']
    serve(CerberusMCP(str(tmp_path), str(tmp_path)), io.StringIO("\n".join(lines) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, None, None, 2, 3, 4]   # the notification gets no reply
    assert replies[0]["result"]["protocolVersion"] == "2025-03-26"
    assert {t["name"] for t in replies[3]["result"]["tools"]} == {"verify_patch", "run_stats", "get_run"}
    assert (replies[4]["error"]["code"], replies[5]["error"]["code"]) == (-32601, -32602)


def test_mcp_stays_inside_its_root(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    fx.make_repo(str(tmp_path / "allowed-sibling"))
    server = CerberusMCP(str(allowed), str(tmp_path))
    base = dict(issue_title="t", reproduction_test="def test_a(): pass", diff="x")
    for repo in ("..", "/", "../allowed-sibling/calcrepo"):
        error, text = _call(server, "verify_patch", repo_dir=repo, **base)
        assert error and "outside" in text
    assert _call(server, "get_run", run_id="../../etc")[0] is True
    assert _call(server, "verify_patch", repo_dir=".")[1].startswith("Invalid arguments")


def test_mcp_verdict_comes_from_the_gate(tmp_path):
    repo = fx.make_repo(str(tmp_path))
    server = CerberusMCP(str(tmp_path), str(tmp_path / "runs"), isolation=ISOLATION_HOST_UNSAFE)
    path = os.path.join(repo, "calc", "rates.py")
    original = open(path, encoding="utf-8").read()
    for new, verdict in ((fx.GOOD, "ADMITTED"), (fx.NO_FIX, "REFUSED")):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(original.replace(fx.OLD, new))
        diff = subprocess.run(["git", "diff"], cwd=repo, capture_output=True, text=True, check=True).stdout
        subprocess.run(["git", "checkout", "-q", "."], cwd=repo, check=True)
        error, text = _call(server, "verify_patch", repo_dir="calcrepo", issue_title=fx.TITLE, issue_body=fx.BODY,
                            reproduction_test=fx.REPRO, diff=diff)
        assert not error and json.loads(text)["status"] == verdict


def test_mcp_command_keeps_stdout_clean(tmp_path):
    msg = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_stats","arguments":{}}}\n'
    p = subprocess.run([sys.executable, "main.py", "agent", "mcp", "--root", str(tmp_path), "--runs", str(tmp_path)],
                       cwd=ROOT, input=msg, capture_output=True, text=True, timeout=60)
    assert json.loads(p.stdout)["result"]["isError"] is False, p.stderr
