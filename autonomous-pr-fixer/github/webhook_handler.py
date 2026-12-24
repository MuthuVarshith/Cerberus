"""
FastAPI service for the Cerberus GitHub App.

Endpoints: `GET /health`, `GET /ready`, `GET /metrics` (404 unless CERBERUS_METRICS_TOKEN is set, then
bearer-token only), `POST /webhook`, `POST /alerts` (404 unless CERBERUS_ALERT_TOKEN is set, then
bearer-token only), `POST /alerts/sentry` and `POST /alerts/pagerduty` (404 unless CERBERUS_SENTRY_SECRET or
CERBERUS_PAGERDUTY_SECRET is set, then signed bodies only). Nothing else is exposed.

Security properties:
  - HMAC SHA-256 signature verification (X-Hub-Signature-256), constant-time
  - Fails closed: an unset GITHUB_WEBHOOK_SECRET rejects every delivery
  - Idempotent: deliveries are claimed by X-GitHub-Delivery in a SQLite store, so
    redeliveries never start a second run, including across restarts
  - Work happens in background tasks; each run is a subprocess with a timeout
  - Only users with write access can trigger runs; bot events are ignored
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from typing import Any, Callable, Dict, Optional

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)
app = FastAPI(title="Cerberus: verification gate for bug-fix patches")

_cerberus_app = None
MAX_ALERT_BYTES = 1_000_000
MAX_WEBHOOK_BYTES = 25 * 1024 * 1024   # GitHub sends nothing larger


def _get_webhook_secret() -> Optional[bytes]:
    """Return the webhook secret bytes from env, or None if not set."""
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    return secret.encode("utf-8") if secret else None


def _unsigned_deliveries_allowed() -> bool:
    """True only when an operator has explicitly opted out of verification (local replay)."""
    return os.environ.get("CERBERUS_ALLOW_UNSIGNED_WEBHOOKS", "").lower() in ("1", "true", "yes")


def _verify_signature(payload_bytes: bytes, signature_header: Optional[str]) -> bool:
    """Verify the HMAC-SHA256 signature. Returns True only for a valid signature.

    Fails closed. A missing secret is a misconfiguration, not permission to skip
    the check: without it the endpoint cannot distinguish GitHub from anyone else
    who found the URL, and this handler dispatches work on repository code.
    """
    secret = _get_webhook_secret()
    if secret is None:
        if _unsigned_deliveries_allowed():
            logger.warning(
                "GITHUB_WEBHOOK_SECRET is not set and CERBERUS_ALLOW_UNSIGNED_WEBHOOKS "
                "is enabled: accepting an UNVERIFIED delivery. Never use this in production."
            )
            return True
        logger.error("GITHUB_WEBHOOK_SECRET is not set: rejecting delivery.")
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret, payload_bytes, hashlib.sha256).hexdigest()
    # As bytes: compare_digest raises TypeError on text that is not ASCII.
    return hmac.compare_digest(expected.encode("utf-8"), signature_header.encode("utf-8"))


def set_cerberus_app(instance) -> None:
    """Install a configured CerberusApp (used by tests and custom deployments)."""
    global _cerberus_app
    _cerberus_app = instance


def get_cerberus_app():
    """Build the App from the environment on first use."""
    global _cerberus_app
    if _cerberus_app is None:
        from github.app_auth import InstallationTokenProvider
        from github.app_service import AppSettings, CerberusApp
        from github.run_store import RunStore

        settings = AppSettings.from_env()
        tokens = InstallationTokenProvider(settings.app_id, settings.private_key_pem)
        store = RunStore(settings.db_path)
        interrupted = store.recover_interrupted()
        if interrupted:
            logger.warning("marked %d interrupted run(s) as ERROR on startup", len(interrupted))
        _cerberus_app = CerberusApp(settings, store, tokens.token)
    return _cerberus_app


def _required_secret(variable: str) -> str:
    """The endpoint does not exist until its secret is configured."""
    secret = os.environ.get(variable, "").strip()
    if not secret:
        raise HTTPException(status_code=404, detail="Not Found")
    return secret


def _require_bearer(variable: str, authorization: Optional[str]) -> None:
    token = _required_secret(variable)
    if not hmac.compare_digest((authorization or "").encode("utf-8"), f"Bearer {token}".encode("utf-8")):
        raise HTTPException(status_code=401, detail="Unauthorized", headers={"WWW-Authenticate": "Bearer"})


@app.get("/health")
def health() -> Dict[str, str]:
    """Liveness probe."""
    return {"status": "healthy", "service": "Cerberus"}


@app.get("/ready")
def ready() -> Dict[str, str]:
    """Readiness probe: the App is configured and its run store answers. Says only yes or no."""
    try:
        if not _get_webhook_secret():
            raise RuntimeError("GITHUB_WEBHOOK_SECRET is not set")
        get_cerberus_app().store.ping()
    except Exception as exc:
        logger.error("not_ready error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Not ready.")
    return {"status": "ready"}


@app.get("/metrics", response_class=PlainTextResponse)
def metrics(authorization: Optional[str] = Header(default=None)) -> str:
    from github.monitoring import render_metrics

    _require_bearer("CERBERUS_METRICS_TOKEN", authorization)
    try:
        store = get_cerberus_app().store
    except Exception as exc:
        logger.error("github_app_not_configured error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Cerberus GitHub App is not configured.")
    return render_metrics(store.metrics_snapshot())


async def _limited_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(status_code=413, detail="Payload too large.")
    return bytes(body)


def _receive_alerts(parse: Callable[[Any], list], body: bytes, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    from github.alerts import AlertError

    try:
        # JSON can escape half a surrogate pair, which cannot be stored or posted.
        text = json.dumps(json.loads(body), ensure_ascii=False).encode("utf-8", "replace")
        parsed = parse(json.loads(text))
    except AlertError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="Malformed JSON payload.")
    if not parsed:
        return {"results": [{"status": "ignored", "reason": "there is no alert that Cerberus handles in this delivery"}]}
    try:
        incidents = get_cerberus_app().incidents
    except Exception as exc:
        logger.error("github_app_not_configured error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Cerberus GitHub App is not configured.")
    results, work = incidents.receive(parsed)
    for method, incident_id in work:
        background_tasks.add_task(getattr(incidents, method), incident_id)
    return {"results": results}


@app.post("/alerts")
async def alerts(
    request: Request, background_tasks: BackgroundTasks, authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Receive alerts from a monitoring tool (docs/incident-commander.md)."""
    from github.alerts import parse_alerts

    _require_bearer("CERBERUS_ALERT_TOKEN", authorization)
    return _receive_alerts(parse_alerts, await _limited_body(request, MAX_ALERT_BYTES), background_tasks)


@app.post("/alerts/{source}")
async def signed_alerts(source: str, request: Request, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    """Receive a webhook from a tool that signs the body instead of sending a token."""
    from github.alerts import parse_pagerduty, parse_sentry

    sources = {"sentry": ("CERBERUS_SENTRY_SECRET", "Sentry-Hook-Signature", "", parse_sentry),
               "pagerduty": ("CERBERUS_PAGERDUTY_SECRET", "X-PagerDuty-Signature", "v1=", parse_pagerduty)}
    if source not in sources:
        raise HTTPException(status_code=404, detail="Not Found")
    variable, header, prefix, parse = sources[source]
    secret = _required_secret(variable)
    body = await _limited_body(request, MAX_ALERT_BYTES)
    expected = (prefix + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()).encode("utf-8")
    # PagerDuty sends one signature per active secret, separated by commas, while a secret is being replaced.
    given = [part.strip().encode("utf-8") for part in request.headers.get(header, "").split(",")]
    if not any(hmac.compare_digest(expected, signature) for signature in given):
        logger.warning("alert_signature_invalid source=%s", source)
        raise HTTPException(status_code=401, detail="Unauthorized")
    return _receive_alerts(parse, body, background_tasks)


@app.post("/webhook")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: Optional[str] = Header(default=None),
    x_github_event: Optional[str] = Header(default=None),
    x_github_delivery: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Receive a GitHub webhook, verify it, and queue at most one run per delivery."""
    raw_body = await _limited_body(request, MAX_WEBHOOK_BYTES)
    if not _verify_signature(raw_body, x_hub_signature_256):
        logger.warning("webhook_signature_invalid delivery_id=%s", x_github_delivery)
        raise HTTPException(status_code=403, detail="Invalid webhook signature.")
    if not x_github_delivery:
        raise HTTPException(status_code=400, detail="Missing X-GitHub-Delivery header.")
    try:
        payload: Dict[str, Any] = json.loads(raw_body)
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON payload.")
    try:
        cerberus = get_cerberus_app()
    except Exception as exc:
        logger.error("github_app_not_configured error=%s", exc)
        raise HTTPException(status_code=503, detail="Cerberus GitHub App is not configured.")

    response, job = cerberus.route(x_github_event or "", x_github_delivery, payload)
    if job is not None:
        background_tasks.add_task(cerberus.execute, job)
        logger.info("run_queued run_id=%s kind=%s repo=%s", job.run_id, job.kind, job.slug)
    return response
