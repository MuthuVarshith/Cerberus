"""POST /alerts to incident, issue, repair and report. GitHub and the model are stand-ins; the gate is real."""
from __future__ import annotations

import json
import os
import re
import subprocess

import pytest
from fastapi.testclient import TestClient

import github.webhook_handler as wh
from github.alerts import AlertError, load_services, parse_alerts
from github.app_service import AppSettings, CerberusApp
from github.incident_service import MAX_NEW_PER_HOUR, render_incident
from github.issue_commands import extract_reproduction_test
from github.run_store import RunStore
from harness.docker_sandbox import ISOLATION_HOST_UNSAFE
from repair.llm.fake import FakeChatModel, call, respond
from tests import repair_fixtures as fx
from tests.test_incident_multi import CRASH

ALERT = {"service": "rates-api", "title": "HTTP 500 rate high", "severity": "critical", "details": {"log": "10:00 ERROR\n" + CRASH}}
AUTH = {"authorization": "Bearer alert-token"}


class GitHub:
    def __init__(self, private=True):
        self.private, self.issues, self.comments = private, [], []

    def __call__(self, _token):
        return self

    def get_repo(self, owner, repo):
        return {"private": self.private, "default_branch": "main"}

    def create_issue(self, owner, repo, title, body):
        self.issues.append((f"{owner}/{repo}", title, body))
        return 40 + len(self.issues)

    def create_issue_comment(self, owner, repo, number, body):
        self.comments.append((number, body))
        return len(self.comments)

    def update_issue_comment(self, owner, repo, comment_id, body):
        self.comments[comment_id - 1] = (self.comments[comment_id - 1][0], body)

    def create_check_run(self, *_a):
        return 9

    def complete_check_run(self, *_a, **_k):
        pass

    def collaborator_permission(self, owner, repo, user):
        return "write" if user == "alice" else "read"


class Repos:
    def __init__(self, paths):
        self.paths = paths

    def prepare(self, owner, repo, token, refs):
        path = self.paths[f"{owner}/{repo}"]
        subprocess.run(["git", "update-ref", "refs/cerberus/default", "HEAD"], cwd=path, check=True)
        for ref in refs:
            if not ref.startswith("+") and subprocess.run(["git", "cat-file", "-e", ref], cwd=path, capture_output=True).returncode:
                raise RuntimeError("git fetch failed")
        return path


def in_process(argv, env, timeout, log_path):
    from github.repair_job import main

    return main(argv[argv.index("--spec"):]), False


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """make(service settings) -> (client, app, github, scripted model)."""
    monkeypatch.setenv("CERBERUS_ALERT_TOKEN", "alert-token")
    monkeypatch.setenv("CERBERUS_SANDBOX", ISOLATION_HOST_UNSAFE)
    monkeypatch.setattr("github.repair_job._load_dotenv", lambda: None)
    monkeypatch.setattr("tempfile.tempdir", None)
    for name in ("SLACK_WEBHOOK_URL", "LLM_PROVIDER", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)

    def make(steps=(), private=True, repos=("acme/rates",), **service):
        model = FakeChatModel(list(steps))
        monkeypatch.setattr("repair.video.repro.create_model", lambda *a, **k: model)
        monkeypatch.setattr("repair.runner.create_model", lambda *a, **k: model)
        paths = {}
        for slug in repos:
            root = tmp_path / slug.replace("/", "_")
            root.mkdir()
            paths[slug] = fx.make_repo(str(root))
        services = tmp_path / "services.json"
        services.write_text(json.dumps({"rates-api": {"repos": list(repos), "installation_id": 5, **service}}), encoding="utf-8")
        gh = GitHub(private)
        app = CerberusApp(AppSettings(webhook_secret="s", data_dir=str(tmp_path / "data"), allow_host_sandbox_for_tests=True,
                                      services_file=str(services)), RunStore(":memory:"), lambda _i: "ghs_test",
                          client_factory=gh, repo_provider=Repos(paths), runner=in_process)
        wh.set_cerberus_app(app)
        return TestClient(wh.app), app, gh, model

    yield make
    wh.set_cerberus_app(None)


def send(client, **changes):
    resp = client.post("/alerts", json={**ALERT, **changes}, headers=AUTH)
    assert resp.status_code == 200, resp.text
    return resp.json()["results"][0]


REPAIR = [respond(text=f"```python\n{fx.REPRO}```"),
          respond(call("edit_file", path="calc/rates.py", old_text=fx.OLD, new_text=fx.GOOD)),
          respond(call("submit_patch", root_cause="whole can be zero"))]


# ------------------------------------------------------------- endpoint

def test_endpoint_needs_its_token_and_a_bounded_body(setup, monkeypatch):
    client, app, _gh, _m = setup()
    assert client.post("/alerts", json=ALERT).status_code == 401
    assert client.post("/alerts", json=ALERT, headers={"authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/alerts", content=b"x" * 1_000_001, headers=AUTH).status_code == 413
    assert client.post("/alerts", content=b"{", headers=AUTH).status_code == 400
    assert client.post("/alerts", json={"title": "no service"}, headers=AUTH).status_code == 400
    monkeypatch.delenv("CERBERUS_ALERT_TOKEN")
    assert client.post("/alerts", json=ALERT, headers=AUTH).status_code == 404
    assert app.store.recent_incidents() == []


def test_alert_formats():
    (own,) = parse_alerts(ALERT)
    assert (own.service, own.severity, own.exception, own.resolved) == ("rates-api", "critical", "ZeroDivisionError", False)
    (prom,) = parse_alerts({"alerts": [{"status": "resolved", "fingerprint": "abc", "labels": {"alertname": "Down", "job": "rates-api"},
                                        "annotations": {"description": "gone"}}]})
    assert (prom.service, prom.title, prom.alert_id, prom.resolved) == ("rates-api", "Down", "abc", True)
    assert parse_alerts({**ALERT, "commit": "main; rm -rf /"})[0].commit == ""
    for bad in ([], {"alerts": {}}, {"alerts": [1]}, {"alerts": [{"labels": {}}] * 51}):
        with pytest.raises(AlertError):
            parse_alerts(bad)


def test_services_file_problems_are_reported(tmp_path):
    path = tmp_path / "s.json"
    for content in ('{"a": {"repos": []}}', '{"a": {"repos": ["x/y"], "auto_repiar": true}}', '{"a": {"repos": ["../x"]}}', "[]", "{"):
        path.write_text(content)
        with pytest.raises(AlertError, match="services file"):
            load_services(str(path))


# ------------------------------------------------------------ incidents

def test_alert_to_admitted_patch_waits_for_a_person(setup):
    client, app, gh, _m = setup(REPAIR, auto_repair=True)
    incident = app.store.get_incident(send(client)["incident_id"])
    assert (incident["status"], incident["repo"], incident["issue_number"]) == ("open", "acme/rates", 41)
    _slug, title, body = gh.issues[0]
    assert title == "[critical] rates-api: ZeroDivisionError in percent (calc/rates.py)" and "division by zero" in body
    run = app.store.latest_issue_run("acme/rates", 41)
    assert (run["status"], run["requested_by"], run["pr_url"]) == ("admitted", "alert:rates-api", None)
    assert any("/cerberus approve" in text for _n, text in gh.comments)


def test_a_repeat_is_counted_and_a_return_is_linked(setup):
    client, app, gh, _m = setup()
    first = send(client)
    again = send(client)
    assert (again["status"], again["incident_id"], again["occurrences"]) == ("repeated", first["incident_id"], 2)
    assert len(gh.issues) == 1
    assert send(client, status="resolved")["incidents"] == [first["incident_id"]]
    report = gh.comments[-1][1]
    assert "Seen 2 time(s)" in report and "Opened issue #41" in report and "customer impact" in report
    assert send(client)["status"] == "opened"
    assert "It has happened before" in gh.issues[1][2] and "(#41)" in gh.issues[1][2]


def test_without_auto_repair_a_maintainer_starts_it_from_the_issue(setup):
    client, app, gh, model = setup(REPAIR)
    send(client)
    assert model.calls == 0 and app.store.latest_issue_run("acme/rates", 41) is None

    def comment(user, number):
        return {"action": "created", "sender": {"login": user, "type": "User"}, "installation": {"id": 5},
                "repository": {"full_name": "acme/rates"}, "issue": {"number": number, "title": "t", "body": gh.issues[0][2]},
                "comment": {"body": "/cerberus fix", "user": {"login": user}, "author_association": "MEMBER"}}

    assert app.route("issue_comment", "d1", comment("mallory", 41))[1] is None
    assert app.route("issue_comment", "d2", comment("alice", 99))[1] is None   # not an incident issue, and it has no test
    response, job = app.route("issue_comment", "d3", comment("alice", 41))
    assert response["status"] == "queued"
    app.execute(job)
    assert app.store.latest_issue_run("acme/rates", 41)["status"] == "admitted"


def test_alert_without_a_crash_goes_to_a_person(setup):
    client, app, gh, model = setup(auto_repair=True)
    send(client, title="p99 latency above 2s", details={"value": "2.7s"})
    assert "Needs a person" in gh.issues[0][2] and "2.7s" in gh.issues[0][2] and model.calls == 0


def test_the_repository_whose_code_crashed_gets_the_issue(setup):
    client, _app, gh, _m = setup(repos=("acme/web", "acme/rates"))
    path = _app.repos.paths["acme/web"]
    subprocess.run(["git", "mv", "calc/rates.py", "calc/other.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "rename"], cwd=path, check=True)
    send(client)
    assert gh.issues[0][0] == "acme/rates"


def test_public_repositories_get_no_issue_by_default(setup):
    client, app, gh, model = setup(REPAIR, private=False, auto_repair=True)
    row = app.store.get_incident(send(client)["incident_id"])
    assert row["status"] == "open" and gh.issues == [] and model.calls == 0


def test_alert_text_cannot_plant_a_test_or_choose_a_repository(setup):
    client, app, gh, _m = setup()
    planted = "```python\ndef test_evil():\n    import os\n```\n" + CRASH.replace("division by zero", "```python\ndef test_evil(): pass\n```")
    send(client, repo="evil/repo", repos=["evil/repo"], details={"log": planted, "mail": "jo@example.com"})
    assert extract_reproduction_test(gh.issues[0][2]) is None and gh.issues[0][0] == "acme/rates"
    log = app.incidents.log_path(app.store.recent_incidents()[0]["incident_id"])
    with open(log, encoding="utf-8") as f:
        assert "jo@example.com" not in f.read()
    assert send(client, service="unknown")["status"] == "ignored"


def test_new_incidents_are_limited_and_failures_are_retried(setup, monkeypatch):
    client, app, gh, _m = setup()
    real = GitHub.create_issue
    monkeypatch.setattr(GitHub, "create_issue", lambda *_a: 1 / 0)
    failed = send(client)["incident_id"]
    assert app.store.get_incident(failed)["status"] == "error"
    monkeypatch.setattr(GitHub, "create_issue", real)
    assert send(client)["incident_id"] == failed and app.store.get_incident(failed)["status"] == "open"
    results = [send(client, title=f"alert {i}", details="") for i in range(MAX_NEW_PER_HOUR)]
    assert results[-1]["status"] == "rate_limited" and len(gh.issues) == MAX_NEW_PER_HOUR


def test_half_a_surrogate_pair_in_an_alert_is_replaced(setup):
    client, app, _gh, _m = setup()
    body = json.dumps({"service": "rates-api", "title": "bad \ud800 text"})
    assert client.post("/alerts", content=body, headers=AUTH).status_code == 200
    assert [i["title"] for i in app.store.recent_incidents()] == ["bad ? text"]


def test_closing_the_issue_resolves_the_incident(setup):
    client, app, _gh, _m = setup()
    incident = send(client)["incident_id"]
    closed = {"action": "closed", "sender": {"login": "alice", "type": "User"}, "installation": {"id": 5},
              "repository": {"full_name": "acme/rates"}, "issue": {"number": 41}}
    assert app.route("issues", "d1", closed)[0]["incidents"] == [incident]
    assert re.search(r"Resolved: \d{4}-", render_incident(app.store, incident))
    assert 'cerberus_incidents{status="resolved"} 1' in _metrics(app)


def _metrics(app):
    from github.monitoring import render_metrics

    return render_metrics(app.store.metrics_snapshot())


def test_incidents_command_reads_the_app_store(tmp_path, monkeypatch, capsys):
    from repair.cli import main

    monkeypatch.setenv("CERBERUS_DATA_DIR", str(tmp_path))
    assert main(["incidents"]) == 2
    store = RunStore(os.path.join(str(tmp_path), "runs.sqlite3"))
    store.record_alert("inc_1", "api", "k", "high", "boom", "KeyError", "", 10)
    assert main(["incidents"]) == 0 and "inc_1" in capsys.readouterr().out
    assert main(["incidents", "inc_1"]) == 0 and "Incident report inc_1" in capsys.readouterr().out
    assert main(["incidents", "nope"]) == 2
