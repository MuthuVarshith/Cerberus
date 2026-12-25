"""POST /alerts to incident, issue, repair and report. GitHub and the model are stand-ins; the gate is real."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

import github.webhook_handler as wh
from github.alerts import AlertError, load_services, parse_alerts
from github.app_service import AppSettings, CerberusApp, Job
from github.incident_service import MAX_NEW_PER_HOUR, render_incident
from github.issue_commands import extract_reproduction_test
from github.issue_report import render_pr_body
from github.run_store import RunStore
from harness.docker_sandbox import ISOLATION_HOST_UNSAFE
from repair.incident.pipeline import handle_incident, named_files
from repair.incident.tracebacks import clean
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
        monkeypatch.setattr("repair.incident.describe.create_model", lambda *a, **k: model)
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
        app.incidents.submit = lambda _service, work, *args: work(*args)   # in order, before the response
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
    for bad in ([], {"alerts": {}}, {"service": "rates-api"}):
        with pytest.raises(AlertError):
            parse_alerts(bad)


def test_one_unreadable_alert_does_not_hold_up_the_batch(setup):
    client, app, _gh, _m = setup()
    good = {"status": "firing", "fingerprint": "f", "labels": {"service": "rates-api", "alertname": "Down"}}
    body = {"alerts": [1, {"labels": {"alertname": "no service"}}, good] + [{"labels": {}}] * 60}
    results = client.post("/alerts", json=body, headers=AUTH).json()["results"]
    assert [r["status"] for r in results[:3]] == ["ignored", "ignored", "opened"]
    assert "first 50 of 63" in results[-1]["reason"]
    assert len(app.store.recent_incidents()) == 1


def test_a_long_word_does_not_stall_the_service():
    for word in ("a" * 900_000, "eyJ" * 300_000, "a@" * 400_000, "-----BEGIN PRIVATE KEY-----" * 30_000):
        started = time.monotonic()
        parse_alerts({**ALERT, "title": word, "details": word})
        assert time.monotonic() - started < 5
    assert clean("mail jo.b+x@mail.example.com, key ghp_" + "a" * 36) == "mail [EMAIL], key [REDACTED]"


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
    client, app, gh, model = setup()
    send(client, title="p99 latency above 2s", details={"value": "2.7s"})
    assert "Needs a person" in gh.issues[0][2] and "2.7s" in gh.issues[0][2] and model.calls == 0


SLOW = {"title": "wrong rates in the daily report", "details": {"value": "whole=0 rows are missing, ask jo@example.com"}}


def _fix(app, gh, said, user="alice", delivery="d1", command="fix"):
    return app.route("issue_comment", delivery, {
        "action": "created", "sender": {"login": user, "type": "User"}, "installation": {"id": 5},
        "repository": {"full_name": "acme/rates"}, "issue": {"number": 41, "title": "t", "body": gh.issues[0][2]},
        "comment": {"body": f"/cerberus {command} {said}", "user": {"login": user}, "author_association": "MEMBER"}})


def test_without_a_crash_a_maintainer_says_what_the_code_should_do(setup):
    prompts = []
    client, app, gh, _m = setup([lambda messages: prompts.append(messages[0].text) or REPAIR[0], *REPAIR[1:]])
    send(client, **SLOW)
    assert extract_reproduction_test(gh.issues[0][2]) is None and "/cerberus fix split_amount" in gh.issues[0][2]
    response, job = _fix(app, gh, "percent(5, 0) should return 0.0")
    assert response["status"] == "queued"
    app.execute(job)
    run = app.store.latest_issue_run("acme/rates", 41)
    assert (run["status"], run["pr_url"]) == ("admitted", None)
    (prompt,) = prompts
    assert "Expected: percent(5, 0) should return 0.0" in prompt and "The code this names: calc/rates.py" in prompt
    assert "whole=0 rows" in prompt and "## calc/rates.py" in prompt
    assert "jo@example.com" not in prompt
    report = gh.comments[-1][1]
    assert "A model wrote the reproduction test" in report and "def test_" in report and "/cerberus approve" in report


def _draft(sentence, why="whole is zero"):
    return respond(text=json.dumps({"sentence": sentence, "why": why}))


WRONG = respond(text='{"wrong_result": true, "why": "rows are missing"}')


def test_a_drafted_description_starts_nothing_until_a_person_posts_it(setup):
    prompts = []
    client, app, gh, model = setup([WRONG, lambda m: prompts.append(m[0].text) or _draft("percent(5, 0) in calc/rates.py should return 0.0"),
                                    *REPAIR])
    send(client, **SLOW)
    assert "/cerberus suggest" in gh.issues[0][2] and model.calls == 0
    assert _fix(app, gh, "", user="mallory", command="suggest")[1] is None
    _response, job = _fix(app, gh, "", delivery="d2", command="suggest")
    app.execute(job)
    assert "whole=0 rows" in prompts[0] and "def percent" in prompts[0] and "jo@example.com" not in prompts[0]
    comment = gh.comments[-1][1]
    assert "Draft, not checked" in comment and "/cerberus fix percent(5, 0) in calc/rates.py should return 0.0" in comment
    assert model.calls == 2 and app.store.latest_issue_run("acme/rates", 41) is None
    app.settings.user_cooldown_seconds = 0
    app.execute(_fix(app, gh, "percent(5, 0) in calc/rates.py should return 0.0", delivery="d3")[1])
    assert app.store.latest_issue_run("acme/rates", 41)["status"] == "admitted"


def test_a_draft_has_to_name_code_the_model_was_shown(setup):
    client, app, gh, model = setup([WRONG, _draft("nothing_like(this) should work"), respond(text="percent is wrong")])
    send(client, **SLOW)
    app.execute(_fix(app, gh, "", command="suggest")[1])
    assert "could not draft" in gh.comments[-1][1] and model.calls == 3


def test_auto_repair_drafts_at_once_and_says_nothing_without_a_draft(setup):
    client, app, gh, model = setup([respond(text='{"wrong_result": false, "why": "it is about latency"}'),
                                    _draft("percent(5, 0) should return 0.0")], auto_repair=True)
    send(client, **SLOW)
    assert model.calls == 1 and gh.comments == [] and app.store.latest_issue_run("acme/rates", 41) is None


def test_a_draft_cannot_break_out_of_its_block(setup):
    client, app, gh, _m = setup([WRONG, _draft("percent(1, 0) ```\n@everyone [x](http://evil.example)", "```\n@everyone")])
    send(client, **SLOW)
    app.execute(_fix(app, gh, "", command="suggest")[1])
    outside = re.sub(r"(?ms)^```.*?^```$", "", gh.comments[-1][1])
    assert "percent" in gh.comments[-1][1] and "everyone" not in outside and "evil" not in outside


def test_a_crash_needs_no_draft(setup):
    client, app, gh, model = setup()
    send(client)
    assert _fix(app, gh, "", command="suggest")[0]["reason"] == "nothing to describe" and model.calls == 0


def test_a_description_has_to_name_code_and_come_from_a_maintainer(setup):
    client, app, gh, model = setup(REPAIR)
    send(client, **SLOW)
    assert _fix(app, gh, "")[0]["reason"] == "no crash and no description"
    assert _fix(app, gh, "percent(5, 0) should return 0.0", user="mallory", delivery="d2")[1] is None
    _response, job = _fix(app, gh, "it should be faster", delivery="d3")
    app.execute(job)
    assert app.store.latest_issue_run("acme/rates", 41)["status"] == "refused" and model.calls == 0
    assert "names no code" in gh.comments[-1][1] and "split_amount" in gh.comments[-1][1]


def test_a_wrong_description_does_not_start_a_repair(setup):
    passes = respond(text="```python\nfrom calc.rates import percent\n\ndef test_ok():\n    assert percent(1, 2) == 50.0\n```")
    client, app, gh, model = setup([passes] * 3)
    send(client, **SLOW)
    app.execute(_fix(app, gh, "`percent` of 1 and 2 should be 50.0")[1])
    run = app.store.latest_issue_run("acme/rates", 41)
    assert (run["status"], run["final_status"], model.calls) == ("refused", "NOT_REPRODUCED", 3)


def test_the_command_line_takes_a_description_too(tmp_path):
    repo, log = fx.make_repo(str(tmp_path)), tmp_path / "app.log"
    log.write_text("rows with whole=0 are missing\n", encoding="utf-8")
    for note, status in (("percent(5, 0) should return 0.0", "TRIAGED"), ("make it faster", "NO_REPOSITORY_CRASH"),
                         ("", "NO_REPOSITORY_CRASH")):
        out = handle_incident(repo, str(log), fx.config(), note=note, triage_only=True, out_root=str(tmp_path / "out"))
        assert out["status"] == status, note
        with open(os.path.join(out["out_dir"], "incident.md"), encoding="utf-8") as f:
            assert ("whole=0" in f.read()) == (status == "TRIAGED")


def test_the_code_a_sentence_names(tmp_path):
    repo = fx.make_repo(str(tmp_path))
    for said in ("percent(5, 0) is wrong", "`percent` is wrong", "calc.rates.percent is wrong", "see calc/rates.py", "rates.py"):
        assert "calc/rates.py" in named_files(repo, "HEAD", said), said
    for said in ("the percent is wrong", "nothing_like(this)", "../calc/other.py", "$(id) `;ls`", ""):
        assert named_files(repo, "HEAD", said) == [], said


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


def test_a_video_link_in_an_alert_is_not_used(setup):
    client, app, gh, _m = setup()
    link = "https://github.com/user-attachments/assets/0b1f0f5e-1111-4222-8333-444455556666"
    send(client, details={"log": link})
    job = Job("run_1", "issue_fix", "acme", "rates", 41, 5, "alice", extra={"issue_body": gh.issues[0][2]})
    assert link in gh.issues[0][2]
    assert app._route_issue(gh, "d1", job, None)[0]["reason"] == "no crash and no description"
    assert "/cerberus fix split_amount" in gh.comments[-1][1]


def test_alert_text_stays_inert_in_the_issue(setup):
    client, _app, gh, _m = setup()
    frame = '  File "/app/calc/rates.py", line 2, in {}\n    x\n'
    forged = "Traceback (most recent call last):\n" + frame.format("f @acme/oncall ![x](https://evil.example)")
    send(client, title="a | b", details={"log": forged + "www.evil.example: x\n"})
    assert "Needs a person" in gh.issues[0][2] and "| `a \\| b` |" in gh.issues[0][2]
    send(client, title="c", details={"log": "Traceback (most recent call last):\n" + frame.format("f") + "www.evil.example: x\n"})
    outside = re.sub(r"(`{3,}).*?\1|`[^`\n]*`", "", gh.issues[1][2], flags=re.S)
    assert "## Crash" in outside and "evil" not in outside


def test_resolved_before_or_during_the_investigation(setup, monkeypatch):
    client, app, gh, _m = setup(auto_repair=True)
    queued = []
    monkeypatch.setattr(app.incidents, "submit", lambda _service, work, *args: queued.append((work, args)))
    send(client)
    send(client, status="resolved")
    for work, args in queued:
        work(*args)
    assert gh.issues == [] and gh.comments == []

    monkeypatch.setattr(app.incidents, "submit", lambda _service, work, *args: work(*args))
    opened = gh.create_issue

    def resolved_meanwhile(*args):
        send(client, title="second", dedup_key="second", status="resolved")
        return opened(*args)

    monkeypatch.setattr(gh, "create_issue", resolved_meanwhile)
    send(client, title="second", dedup_key="second")
    assert len(gh.issues) == 1 and len(gh.comments) == 1 and "Incident report" in gh.comments[0][1]
    assert app.store.issue_runs_for("acme/rates", 41) == []


def test_waiting_work_does_not_hold_up_the_response(setup):
    client, app, gh, _m = setup()
    del app.incidents.submit   # the real queue
    with app._lock_for("acme/rates"):   # a repair is running there
        started = time.monotonic()
        send(client)
        assert client.get("/health").status_code == 200 and time.monotonic() - started < 5
        assert gh.issues == []
    done = threading.Event()
    app.incidents.submit("rates-api", done.set)
    assert done.wait(20) and len(gh.issues) == 1


def test_a_failed_write_is_retried_with_the_next_alert(setup, monkeypatch):
    client, app, gh, _m = setup()
    path = app.incidents.log_path
    monkeypatch.setattr(app.incidents, "log_path", lambda _i: "/nonexistent/alert.txt")
    send(client)
    assert app.store.recent_incidents()[0]["status"] == "error"
    monkeypatch.setattr(app.incidents, "log_path", path)
    send(client)
    assert app.store.recent_incidents()[0]["status"] == "open" and len(gh.issues) == 1


def test_github_spelling_of_the_repository_is_used(setup, monkeypatch):
    client, app, gh, _m = setup(repos=("acme/rates",))
    app.incidents.services["rates-api"].repos = ["Acme/Rates"]
    monkeypatch.setattr(gh, "get_repo", lambda *_a: {"private": True, "default_branch": "main", "full_name": "acme/rates"})
    send(client)
    assert app.incidents.log_for_issue("acme/rates", 41)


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


def test_merging_the_fix_does_not_end_the_incident():
    row = {"run_id": "r", "issue_number": 7, "status": "admitted"}
    assert render_pr_body(row, {}, None, None, "alice", "", closes=False).startswith("Refs #7\n")
    assert render_pr_body(row, {}, None, None, "alice", "").startswith("Fixes #7\n")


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
