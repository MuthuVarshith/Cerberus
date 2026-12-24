"""Alerts from monitoring tools, and the operator's map from service names to repositories.

An alert is data from outside. It names a service; which repositories that means, and whether a repair may start
without a person, comes only from the services file (CERBERUS_SERVICES_FILE).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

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
    return " ".join(clean(str(value or "")).split())[:limit]


def _alert(service: Any, title: Any, severity: Any, status: Any, alert_id: Any, commit: Any, body: Any) -> Alert:
    if not service or not title:
        raise AlertError("an alert needs a service and a title")
    text = clean("\n".join(strings(body))[-MAX_TEXT:])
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


def parse_alerts(payload: Any) -> List[Alert]:
    """Cerberus's own format, or what Prometheus Alertmanager and Grafana send."""
    if not isinstance(payload, dict):
        raise AlertError("the body must be a JSON object")
    if "alerts" not in payload:
        return [_alert(payload.get("service"), payload.get("title"), payload.get("severity"), payload.get("status"),
                       payload.get("dedup_key"), payload.get("commit"), payload.get("details"))]
    if not isinstance(payload["alerts"], list) or len(payload["alerts"]) > MAX_ALERTS:
        raise AlertError(f"alerts must be a list of at most {MAX_ALERTS}")
    out = []
    for item in payload["alerts"]:
        labels, notes = (item.get("labels"), item.get("annotations")) if isinstance(item, dict) else (None, None)
        if not isinstance(labels, dict):
            raise AlertError("each alert needs labels")
        notes = notes if isinstance(notes, dict) else {}
        out.append(_alert(labels.get("service") or labels.get("job"), notes.get("summary") or labels.get("alertname"),
                          labels.get("severity"), item.get("status"), item.get("fingerprint"), labels.get("commit"), notes))
    return out
