"""notify_webhook job (outbox for the `notify` step, design §5 phase 5 'notifications').

Each delivery is a `webhook_deliveries` row; every attempt updates it. The body is POSTed as JSON
with headers
  X-SupportBot-Event: <action>.success
  X-SupportBot-Delivery: <delivery id>       (receivers de-duplicate on it; retries reuse it)
  X-SupportBot-Timestamp: <unix seconds>
  X-SupportBot-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>.<body>">   (when a secret is named)
The URL is re-checked against private addresses at send time. Up to WEBHOOK_MAX_ATTEMPTS tries.
"""

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from uuid import UUID

import httpx
from sqlalchemy import select

from app.db import session_scope
from app.models import Secret, WebhookDelivery
from app.rag.urlfetch import check_url
from app.security import decrypt_secret


def http_client() -> httpx.AsyncClient:
    """Factory (tests replace it with a MockTransport client)."""
    return httpx.AsyncClient(timeout=10, follow_redirects=False)


def sign(secret: str, ts: int, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


async def notify_webhook(payload: dict, attempt: int) -> None:
    org_id = UUID(payload["org_id"])
    async with session_scope(org_id=org_id) as s:
        d = await s.get(WebhookDelivery, UUID(payload["delivery_id"]))
        if d is None or d.status == "delivered":
            return
        d.attempts, d.status = d.attempts + 1, "retrying" if d.attempts else "pending"
        url, event, body_obj, secret_name, did = d.url, d.event, d.body, d.secret, str(d.id)
        secret = None
        if secret_name:
            sec = await s.scalar(select(Secret).where(Secret.name == secret_name, Secret.kind == "webhook_secret"))
            secret = decrypt_secret(sec.ciphertext) if sec else None
    code, error = None, None
    try:
        await check_url(url)
        body = json.dumps(body_obj, ensure_ascii=False, default=str).encode()
        ts = int(time.time())
        headers = {"Content-Type": "application/json", "User-Agent": "SupportBot-Webhook/1.0", "X-SupportBot-Event": event,
                   "X-SupportBot-Delivery": did, "X-SupportBot-Timestamp": str(ts)}
        if secret:
            headers["X-SupportBot-Signature"] = sign(secret, ts, body)
        async with http_client() as c:
            r = await c.post(url, content=body, headers=headers)
        code = r.status_code
        if code >= 300:
            error = f"HTTP {code}: {r.text[:200]}"
    except Exception as e:  # noqa: BLE001 — record, then let the job retry
        error = f"{type(e).__name__}: {e}"[:500]
    async with session_scope(org_id=org_id) as s:
        d = await s.get(WebhookDelivery, UUID(did))
        d.response_code, d.last_error = code, error
        if error is None:
            d.status, d.delivered_at = "delivered", datetime.now(UTC)
        else:
            d.status = "retrying"
    if error:
        raise RuntimeError(error)


async def mark_failed(payload: dict, error: str) -> None:
    async with session_scope(org_id=UUID(payload["org_id"])) as s:
        d = await s.get(WebhookDelivery, UUID(payload["delivery_id"]))
        if d is not None and d.status != "delivered":
            d.status, d.last_error = "failed", error[:500]
