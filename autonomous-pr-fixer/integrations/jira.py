"""Read a bug from Jira Cloud and, when asked, comment the result back.

JIRA_BASE_URL (https://<site>.atlassian.net), JIRA_EMAIL and JIRA_API_TOKEN come from the environment. The issue
description needs a Python code block with the reproduction test, unless a test file is given on the command line.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

KEY = re.compile(r"^[A-Z][A-Z0-9_]+-(\d+)$")
WIKI_CODE = re.compile(r"\{code(?::[^}]*)?\}\s*\n(.*?)\{code\}", re.DOTALL)
FENCED = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL)
TEST = re.compile(r"^\s*(?:async\s+)?def\s+test_", re.MULTILINE)
Transport = Callable[[str, str, Tuple[str, str], Optional[Dict[str, Any]]], Tuple[int, Any]]


class JiraError(RuntimeError):
    pass


@dataclass
class JiraIssue:
    key: str
    number: int
    title: str
    body: str
    reproduction_test: str   # '' when the description has no test block


def _default_transport(method: str, url: str, auth: Tuple[str, str], body: Optional[Dict[str, Any]]) -> Tuple[int, Any]:
    import httpx

    resp = httpx.request(method, url, auth=auth, json=body, timeout=30, headers={"Accept": "application/json"})
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, {}


def extract_test(description: str) -> str:
    for pattern in (WIKI_CODE, FENCED):
        for m in pattern.finditer(description):
            if TEST.search(m.group(1)):
                return m.group(1).strip() + "\n"
    return ""


class JiraClient:
    def __init__(self, transport: Transport = _default_transport):
        self.base = os.environ.get("JIRA_BASE_URL", "").strip().rstrip("/")
        self.auth = (os.environ.get("JIRA_EMAIL", "").strip(), os.environ.get("JIRA_API_TOKEN", "").strip())
        self.transport = transport
        if not (self.base and all(self.auth)):
            raise JiraError("Set JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN.")
        if urlsplit(self.base).scheme != "https":
            raise JiraError("JIRA_BASE_URL must start with https://, because the API token is sent to it.")

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        try:
            status, data = self.transport(method, f"{self.base}/rest/api/2/{path}", self.auth, body)
        except Exception as exc:
            raise JiraError(f"Jira could not be reached ({type(exc).__name__}).") from None
        if status not in (200, 201):
            raise JiraError(f"Jira answered HTTP {status} for {method} {path.split('?')[0]}.")
        return data

    def issue(self, key: str) -> JiraIssue:
        m = KEY.match(key)
        if not m:
            raise JiraError(f"{key!r} is not a Jira issue key such as SHOP-123.")
        fields = (self._call("GET", f"issue/{key}?fields=summary,description") or {}).get("fields") or {}
        body = fields.get("description") or ""
        return JiraIssue(key, int(m.group(1)), fields.get("summary") or key, body, extract_test(body))

    def comment(self, key: str, text: str) -> None:
        if not KEY.match(key):
            raise JiraError(f"{key!r} is not a Jira issue key such as SHOP-123.")
        self._call("POST", f"issue/{key}/comment", {"body": "{noformat}\n" + text.replace("{noformat}", "") + "\n{noformat}"})


def result_text(state: Any) -> str:
    """Plain text for a finished RepairState. It claims only what the gate decided."""
    status = state.final_status.value if state.final_status else "UNKNOWN"
    cost = "not known" if state.estimated_cost is None else f"${state.estimated_cost:.4f}"
    lines = [f"Cerberus repair run {state.run_id}: {status}",
             f"Attempts: {state.current_iteration}. Model: {state.model}. Cost: {cost}."]
    if status == "ADMITTED":
        lines += [f"The gate admitted a patch to: {', '.join(state.changed_files)}.",
                  "It has not been merged. A person still has to review it."]
    else:
        lines.append(f"No patch was admitted. {state.final_message}"[:500])
    return "\n".join(lines)
