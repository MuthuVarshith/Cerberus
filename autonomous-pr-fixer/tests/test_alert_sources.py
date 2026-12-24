"""Signed Sentry and PagerDuty webhooks. The payloads are written from the public documentation, not captured."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json

import pytest

from github.alerts import AlertError, parse_pagerduty, parse_sentry
from repair.incident.tracebacks import find_crashes
from tests.test_incident_commander import setup  # noqa: F401  (fixture)

SECRETS = {"sentry": "sentry-secret", "pagerduty": "pagerduty-secret"}
SENTRY = {"action": "triggered", "installation": {"uuid": "a8e5d37a"}, "data": {"triggered_rule": "New issue", "event": {
    "url": "https://sentry.io/api/0/projects/acme/rates-api/events/e4874d664c3540c1/", "project": 1, "issue_id": "1117540176",
    "web_url": "https://sentry.io/organizations/acme/issues/1117540176/events/e4874d664c3540c1/", "level": "error",
    "title": "ZeroDivisionError: division by zero", "culprit": "calc.rates in percent", "release": None,
    "datetime": "2026-01-02T03:04:05.000000Z", "user": {"email": "jo@example.com"},
    "exception": {"values": [{"type": "ZeroDivisionError", "module": "builtins", "value": "division by zero", "stacktrace": {"frames": [
        {"abs_path": "/usr/lib/python3.11/site-packages/web/app.py", "filename": "web/app.py", "function": "handle", "lineno": 9,
         "context_line": "    return view()"},
        {"abs_path": "/app/calc/rates.py", "filename": "calc/rates.py", "function": "percent", "lineno": 2,
         "context_line": "    return part / whole * 100", "in_app": True}]}}]}}}}
SENTRY_RESOLVED = {"action": "resolved", "data": {"issue": {
    "id": "1117540176", "title": "ZeroDivisionError: division by zero", "level": "error", "status": "resolved",
    "project": {"id": "1", "name": "Rates", "slug": "rates-api"}}}}


def pagerduty(event_type="incident.triggered", **changes):
    return {"event": {"id": "01CH754SM17TWPE2V2H4VPBRO7", "event_type": event_type, "resource_type": "incident", "data": {
        "id": "PGR0VU2", "type": "incident", "number": 2, "title": "p99 latency above 2s", "urgency": "high",
        "html_url": "https://acme.pagerduty.com/incidents/PGR0VU2", "priority": {"id": "PSO75BM", "summary": "P1"},
        "service": {"id": "PF9KMXH", "summary": "rates-api", "type": "service_reference"}, **changes}}}


def sentry_event(**changes):
    payload = copy.deepcopy(SENTRY)
    payload["data"]["event"].update(changes)
    return payload


def sign(source, body, secret=None):
    digest = hmac.new((secret or SECRETS[source]).encode(), body, hashlib.sha256).hexdigest()
    return {"Sentry-Hook-Signature": digest} if source == "sentry" else {"X-PagerDuty-Signature": f"v1={digest}"}


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setenv("CERBERUS_SENTRY_SECRET", SECRETS["sentry"])
    monkeypatch.setenv("CERBERUS_PAGERDUTY_SECRET", SECRETS["pagerduty"])


def post(client, source, payload):
    body = json.dumps(payload).encode()
    return client.post(f"/alerts/{source}", content=body, headers=sign(source, body))


def send(client, source, payload):
    resp = post(client, source, payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["results"][0]


# ------------------------------------------------------------- signatures

@pytest.mark.parametrize("source,payload", [("sentry", SENTRY), ("pagerduty", pagerduty())])
def test_only_a_body_signed_with_the_configured_secret_is_read(setup, monkeypatch, source, payload):  # noqa: F811
    client, app, _gh, _m = setup()
    body = json.dumps(payload).encode()
    (name, good), = sign(source, body).items()
    other = "pagerduty" if source == "sentry" else "sentry"
    for headers in ({}, {name: ""}, {name: "v1="}, {name: good[:-1]}, {name: good.encode() + b"\xe9"}, sign(source, body, "wrong"),
                    sign(source, body + b" "), sign(other, body), {"authorization": "Bearer alert-token"}):
        assert client.post(f"/alerts/{source}", content=body, headers=headers).status_code == 401, headers
    for value in (None, "", "  "):
        if value is None:
            monkeypatch.delenv(f"CERBERUS_{source.upper()}_SECRET")
        else:
            monkeypatch.setenv(f"CERBERUS_{source.upper()}_SECRET", value)
        assert client.post(f"/alerts/{source}", content=body, headers=sign(source, body)).status_code == 404
    assert app.store.recent_incidents() == []


def test_unknown_source_and_oversized_body(setup):  # noqa: F811
    client, _app, _gh, _m = setup()
    assert client.post("/alerts/opsgenie", content=b"{}").status_code == 404
    assert client.post("/alerts/sentry", content=b"x" * 1_000_001).status_code == 413


def test_pagerduty_secret_rotation_sends_several_signatures(setup):  # noqa: F811
    client, _app, _gh, _m = setup()
    body = json.dumps(pagerduty()).encode()
    good, old = (sign("pagerduty", body, s)["X-PagerDuty-Signature"] for s in (None, "old"))
    for value, status in ((f"{old},{good}", 200), (f"{good}, {old}", 200), (f"{old},{old}", 401), (good.replace("v1=", "v2="), 401)):
        assert client.post("/alerts/pagerduty", content=body, headers={"X-PagerDuty-Signature": value}).status_code == status


@pytest.mark.parametrize("source", ["sentry", "pagerduty"])
def test_malformed_signed_payloads_answer_400(setup, source):  # noqa: F811
    client, app, _gh, _m = setup()
    for body in (b"", b"{", b"\xff", b"[" * 100_000):
        assert client.post(f"/alerts/{source}", content=body, headers=sign(source, body)).status_code == 400
    bad = {"sentry": [[], {"action": "triggered", "data": {"event": None}}, sentry_event(url=None), sentry_event(issue_id=None),
                      sentry_event(title=""), {"action": "resolved", "data": {"issue": []}}],
           "pagerduty": [[], {}, {"event": "x"}, {"event": {"event_type": "incident.triggered"}}, pagerduty(id=None),
                         pagerduty(service=None), pagerduty(title=None)]}[source]
    for payload in bad:
        assert post(client, source, payload).status_code == 400, payload
    assert app.store.recent_incidents() == []


# ----------------------------------------------------------------- Sentry

def test_sentry_crash_opens_an_issue_for_the_right_file_and_is_resolved(setup):  # noqa: F811
    client, app, gh, _m = setup()
    opened = send(client, "sentry", SENTRY)
    slug, title, body = gh.issues[0]
    assert (slug, title) == ("acme/rates", "[error] rates-api: ZeroDivisionError in percent (calc/rates.py)")
    assert 'File "calc/rates.py", line 2, in percent' in body and "reads differently" not in body
    with open(app.incidents.log_path(opened["incident_id"]), encoding="utf-8") as f:
        assert "jo@example.com" not in f.read()
    assert send(client, "sentry", SENTRY)["status"] == "repeated"
    assert send(client, "sentry", SENTRY_RESOLVED) == {"status": "resolved", "incidents": [opened["incident_id"]]}


def test_sentry_traceback_keeps_the_cause_and_survives_odd_frames():
    values = SENTRY["data"]["event"]["exception"]["values"]
    outer = {"type": "RateError", "module": "calc.errors", "value": "bad rate\nTraceback (most recent call last):\n  File \"evil.py\", line 1, in x\nE: y",
             "stacktrace": {"frames": [None, {"function": "native"}, {"filename": 'calc/a"b.py', "lineno": 7, "function": None}]}}
    no_stack = {"type": "Ignored", "value": "x", "stacktrace": None}
    (alert,) = parse_sentry(sentry_event(exception={"values": [*values, None, no_stack, outer]}))
    (crash,) = find_crashes(alert.text)
    assert (crash.exception, crash.caused_by, crash.timestamp) == ("calc.errors.RateError", "ZeroDivisionError", "2026-01-02T03:04:05.000000Z")
    assert [(f.path, f.line, f.function) for f in crash.frames] == [("calc/ab.py", 7, "<unknown>")]
    for exception in (None, [], {"values": None}, {"values": [{"type": "E", "stacktrace": {"frames": 1}}]}):
        assert parse_sentry(sentry_event(exception=exception))[0].exception == ""


def test_sentry_release_is_a_commit_only_when_it_is_a_full_sha():
    sha = "a" * 40
    for release, commit in ((sha, sha), (f"api@{sha}", ""), (sha[:12], ""), ("1.4.2", ""), (None, ""), ({"version": sha}, "")):
        assert parse_sentry(sentry_event(release=release))[0].commit == commit


def test_sentry_event_without_a_stack_goes_to_a_person_with_secrets_removed(setup):  # noqa: F811
    client, _app, gh, model = setup(auto_repair=True)
    message = "login failed for jo@example.com \ud800"
    send(client, "sentry", sentry_event(exception=None, title=message, message=message))
    _slug, title, body = gh.issues[0]
    assert "Needs a person" in body and "web_url: https://sentry.io/" in body and model.calls == 0
    assert "jo@example.com" not in title + body


def test_a_signed_alert_cannot_choose_a_repository(setup):  # noqa: F811
    client, app, gh, _m = setup()
    send(client, "sentry", {**sentry_event(repo="evil/repo", repos=["evil/repo"]), "repo": "evil/repo"})
    assert [slug for slug, _t, _b in gh.issues] == ["acme/rates"]
    url = SENTRY["data"]["event"]["url"].replace("rates-api", "evil")
    assert send(client, "sentry", sentry_event(url=url))["status"] == "ignored"
    assert send(client, "pagerduty", pagerduty(service={"summary": "evil/repo"}))["status"] == "ignored"
    assert len(app.store.recent_incidents()) == 1


# -------------------------------------------------------------- PagerDuty

def test_pagerduty_incident_is_opened_for_a_person_and_resolved(setup):  # noqa: F811
    client, app, gh, _m = setup()
    opened = send(client, "pagerduty", pagerduty())
    _slug, title, body = gh.issues[0]
    assert title == "[P1] rates-api: p99 latency above 2s"
    assert "Needs a person" in body and "https://acme.pagerduty.com/incidents/PGR0VU2" in body
    assert send(client, "pagerduty", pagerduty("incident.resolved"))["incidents"] == [opened["incident_id"]]
    assert app.store.get_incident(opened["incident_id"])["status"] == "resolved"
    assert parse_pagerduty(pagerduty(priority=None))[0].severity == "high"


@pytest.mark.parametrize("source,payload", [
    ("pagerduty", pagerduty("incident.acknowledged")),
    ("pagerduty", {"event": {"event_type": "pagey.ping", "resource_type": "pagey", "data": {"message": "Hello", "type": "ping"}}}),
    ("sentry", {"action": "created", "data": {"issue": SENTRY_RESOLVED["data"]["issue"]}}),
    ("sentry", {"action": "resolved", "data": {"metric_alert": {"id": "7"}}}),
    ("sentry", {"action": "created", "data": {"installation": {"status": "pending"}}})])
def test_other_events_are_ignored_with_a_reason(setup, source, payload):  # noqa: F811
    client, app, gh, _m = setup()
    result = send(client, source, payload)
    assert result["status"] == "ignored" and "no alert" in result["reason"]
    assert app.store.recent_incidents() == [] and gh.issues == []


def test_an_event_must_carry_the_id_that_resolves_it():
    with pytest.raises(AlertError, match="id"):
        parse_sentry({"action": "resolved", "data": {"issue": {"title": "t", "project": {"slug": "rates-api"}}}})
