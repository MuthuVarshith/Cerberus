"""Slack notifications through an incoming webhook (SLACK_WEBHOOK_URL). One-way: approval stays in GitHub.

A failed notification is logged and dropped. It never changes a run, and the webhook URL, which is a secret, is
never logged.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
ALLOWED_HOSTS = {"hooks.slack.com", "hooks.slack-gov.com"}
Post = Callable[[str, Dict[str, Any]], int]


def _default_post(url: str, body: Dict[str, Any]) -> int:
    import httpx

    return httpx.post(url, json=body, timeout=10).status_code


def escape(text: str) -> str:
    """Slack's three control characters; without this, text could mention @channel or fake a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def notify(text: str, post: Post = _default_post) -> bool:
    """Send an already escaped message. False when Slack is not configured or did not accept it."""
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        logger.warning("SLACK_WEBHOOK_URL is not a Slack incoming webhook; notification dropped")
        return False
    try:
        status = post(url, {"text": text[:3000]})
    except Exception as exc:   # the message of an HTTP error can contain the URL, so only its type is logged
        logger.warning("slack notification failed: %s", type(exc).__name__)
        return False
    if status != 200:
        logger.warning("slack notification refused: HTTP %s", status)
    return status == 200


def repair_message(row: Dict[str, Any], result: Optional[Dict[str, Any]], pr_url: str = "") -> str:
    result = result or {}
    link = f"<https://github.com/{escape(row['repo'])}/issues/{row['issue_number']}|{escape(row['repo'])}#{row['issue_number']}>"
    if pr_url:
        return f"Cerberus opened a pull request for {link}: {escape(pr_url)}"
    status = row.get("status")
    head = {"admitted": "admitted a patch and is waiting for `/cerberus approve`",
            "refused": "did not find a patch the gate admits"}.get(str(status), "could not finish the repair")
    cost = result.get("estimated_cost")
    details = [f"run `{escape(str(row['run_id']))}`", f"attempts {result.get('attempts', 0)}",
               "cost not known" if cost is None else f"cost ${cost:.4f}"]
    if result.get("failure_code"):
        details.append(f"`{escape(str(result['failure_code']))}`")
    return f"Cerberus {head}: {link} ({', '.join(details)})"


def incident_message(row: Dict[str, Any], what: str) -> str:
    """Service, severity and exception type only; the alert's own text stays in GitHub."""
    name = f"incident `{escape(str(row.get('incident_id')))}`"
    if row.get("repo") and row.get("issue_number"):
        name = f"<https://github.com/{escape(row['repo'])}/issues/{row['issue_number']}|incident {escape(row['incident_id'])}>"
    kind = f", `{escape(row['exception'])}`" if row.get("exception") else ""
    return f"Cerberus {name} {escape(what)} (service `{escape(str(row.get('service')))}`, severity {escape(str(row.get('severity')))}{kind})"
