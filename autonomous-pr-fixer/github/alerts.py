"""Alerts from monitoring tools, and the operator's map from service names to repositories.

An alert is data from outside. It names a service; which repositories that means, and whether a repair may start
without a person, comes only from the services file (CERBERUS_SERVICES_FILE).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from repair.incident.tracebacks import INSTALLED, clean, find_crashes, strings

MAX_ALERTS = 50
MAX_TEXT = 200_000
_SHA = re.compile(r"[0-9a-f]{40}")


class AlertError(ValueError):
    pass


class Service(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repos: List[str] = Field(min_length=1, max_length=10, description="owner/name; the first one gets alerts without a crash")
    installation_id: Optional[int] = Field(None, description="GitHub App installation; default: the one last seen for the repository")
    auto_repair: bool = Field(False, description="Start a repair without waiting for /cerberus fix")
    allow_public_issue: bool = Field(False, description="Open issues, with tracebacks, in a public repository")


@dataclass
class Alert:
    service: str
    title: str
    severity: str
    resolved: bool
    alert_id: str    # the sender's own id, "" when it has none
    commit: str      # deployed commit, "" unless a full SHA was given
    text: str        # cleaned of known secrets and e-mail addresses
    key: str         # alerts with the same service and key are one incident
    exception: str = ""


def load_services(path: str) -> Dict[str, Service]:
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        services = {str(name): Service.model_validate(value) for name, value in data.items()}
    except (OSError, AttributeError, ValidationError, ValueError) as exc:
        raise AlertError(f"services file {path}: {exc}") from None
    for name, service in services.items():
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+$)[A-Za-z0-9_.-]+", r) for r in service.repos):
            raise AlertError(f"services file {path}: {name}: repos must be owner/name")
    return services


def _line(value: Any, limit: int) -> str:
    return clean(" ".join(str(value or "").split())[:10_000])[:limit]


def _alert(service: Any, title: Any, severity: Any, status: Any, alert_id: Any, commit: Any, body: Any) -> Alert:
    if not service or not title:
        raise AlertError("an alert needs a service and a title")
    text = clean("\n".join(strings(body)))[-MAX_TEXT:]
    crashes = find_crashes(text)
    alert_id = str(alert_id or "")[:200]
    if alert_id:
        source = alert_id
    elif crashes:
        frames = [f for f in crashes[-1].frames if not INSTALLED.search(f.path)] or crashes[-1].frames
        source = "|".join([crashes[-1].exception, *(f"{f.path}:{f.function}" for f in frames)])
    else:
        source = str(title)
    return Alert(service=str(service)[:100], title=_line(title, 200), severity=_line(severity, 30) or "unknown",
                 resolved=str(status or "").lower() in ("resolved", "ok"), alert_id=alert_id,
                 commit=str(commit) if _SHA.fullmatch(str(commit or "")) else "", text=text,
                 key=hashlib.sha256(source.encode("utf-8")).hexdigest()[:16],
                 exception=crashes[-1].exception if crashes else "")


def parse_alerts(payload: Any) -> List[Union[Alert, AlertError]]:
    """Cerberus's own format, or what Prometheus Alertmanager and Grafana send. In a batch, an alert that cannot be
    read becomes an AlertError, so that it does not hold up the others."""
    if not isinstance(payload, dict):
        raise AlertError("the body must be a JSON object")
    if "alerts" not in payload:
        return [_alert(payload.get("service"), payload.get("title"), payload.get("severity"), payload.get("status"),
                       payload.get("dedup_key"), payload.get("commit"), payload.get("details"))]
    if not isinstance(payload["alerts"], list):
        raise AlertError("alerts must be a list")
    out: List[Union[Alert, AlertError]] = []
    for item in payload["alerts"][:MAX_ALERTS]:
        labels, notes = (item.get("labels"), item.get("annotations")) if isinstance(item, dict) else (None, None)
        if not isinstance(labels, dict):
            out.append(AlertError("an alert needs labels"))
            continue
        notes = notes if isinstance(notes, dict) else {}
        try:
            out.append(_alert(labels.get("service") or labels.get("job"), notes.get("summary") or labels.get("alertname"),
                              labels.get("severity"), item.get("status"), item.get("fingerprint"), labels.get("commit"), notes))
        except AlertError as exc:
            out.append(exc)
    if len(payload["alerts"]) > MAX_ALERTS:
        out.append(AlertError(f"only the first {MAX_ALERTS} of {len(payload['alerts'])} alerts were read"))
    return out


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _flat(value: Any) -> str:
    """One line, so that a message cannot add lines to the traceback built around it."""
    return " ".join(str(value or "").splitlines()).strip()


def _event_alert(service: Any, title: Any, severity: Any, status: str, alert_id: Any, commit: Any, body: List[str]) -> Alert:
    if not alert_id:   # it is what links "resolved" to the incident
        raise AlertError("the event has no incident or issue id")
    return _alert(service, _flat(title), _flat(severity), status, alert_id, commit, body)


def _sentry_traceback(event: Dict[str, Any]) -> List[str]:
    """Sentry sends stack frames as data, oldest call first and the original exception first, as Python prints them."""
    lines: List[str] = []
    for error in map(_dict, _list(_dict(event.get("exception")).get("values"))):
        frames: List[str] = []
        for f in map(_dict, _list(_dict(error.get("stacktrace")).get("frames"))):
            # abs_path shows whether a file is an installed package; filename does not.
            path, line = _flat(f.get("abs_path") or f.get("filename")).replace('"', ""), f.get("lineno")
            if path and isinstance(line, int) and line > 0:
                frames.append(f'  File "{path}", line {line}, in {_flat(f.get("function")) or "<unknown>"}')
                if _flat(f.get("context_line")):
                    frames.append("    " + _flat(f["context_line"]))
        name, module, value = _flat(error.get("type")), _flat(error.get("module")), _flat(error.get("value"))
        if not frames or not name:
            continue
        if lines:
            lines += ["", "During handling of the above exception, another exception occurred:", ""]
        if module and module not in ("builtins", "__main__"):
            name = f"{module}.{name}"
        lines += ["Traceback (most recent call last):", *frames, f"{name}: {value}" if value else name]
    return lines


def parse_sentry(payload: Any) -> List[Alert]:
    """An issue alert, or an issue that was resolved. Empty for every other Sentry webhook."""
    if not isinstance(payload, dict):
        raise AlertError("the body must be a JSON object")
    action, data = payload.get("action"), _dict(payload.get("data"))
    if action == "resolved" and "issue" in data:
        issue = _dict(data["issue"])
        return [_event_alert(_dict(issue.get("project")).get("slug"), issue.get("title"), issue.get("level"), "resolved",
                             issue.get("id"), "", [])]
    if action != "triggered" or "event" not in data:
        return []
    event = _dict(data["event"])
    # An issue alert has the project's number in a field, but its slug only in the event's API address.
    slug = re.search(r"/projects/[^/]+/([^/]+)/events/", str(event.get("url") or ""))
    if not slug:
        raise AlertError("the event's url does not name its project")
    details = [f"{key}: {_flat(event[key])}" for key in
               ("message", "culprit", "environment", "release", "web_url", "datetime") if event.get(key)]
    return [_event_alert(slug.group(1), event.get("title"), event.get("level"), "firing", event.get("issue_id"),
                         event.get("release"), details + _sentry_traceback(event))]


def parse_pagerduty(payload: Any) -> List[Alert]:
    """An incident that was triggered or resolved (v3 webhooks). Empty for every other PagerDuty event."""
    event = payload.get("event") if isinstance(payload, dict) else None
    if not isinstance(event, dict):
        raise AlertError("the body must be a JSON object with an event")
    status = {"incident.triggered": "firing", "incident.resolved": "resolved"}.get(str(event.get("event_type")))
    if status is None:
        return []
    incident = _dict(event.get("data"))
    details = [f"{key}: {_flat(incident[key])}" for key in ("number", "urgency", "html_url") if incident.get(key)]
    return [_event_alert(_dict(incident.get("service")).get("summary"), incident.get("title"),
                         _dict(incident.get("priority")).get("summary") or incident.get("urgency"), status,
                         incident.get("id"), "", details)]
