"""WhatsApp Cloud API webhook (design §10: POST /api/v1/webhooks/whatsapp).

GET: Meta's subscription check (hub.verify_token must match a channel's verify token).
POST: signature-checked with the channel's app secret; each message becomes a job, so the
webhook answers fast and Meta's retries are absorbed (messages are de-duplicated by wamid).
"""

import hmac
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.channels.whatsapp import channel_secrets, parse_inbound, signature_ok
from app.db import session_scope
from app.errors import AppError
from app.models import Channel, Job
from app.services.orgs import org_active

router = APIRouter(tags=["whatsapp"])
log = logging.getLogger("supportbot.whatsapp")
MAX_BODY = 1_000_000


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
async def verify(mode: Annotated[str | None, Query(alias="hub.mode")] = None,
                 token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
                 challenge: Annotated[str | None, Query(alias="hub.challenge")] = None):
    if mode != "subscribe" or not token or not challenge:
        raise AppError(403, "forbidden", "verification failed")
    async with session_scope(bypass=True) as s:
        tokens = (await s.scalars(select(Channel.config["verify_token"].astext).where(Channel.kind == "whatsapp"))).all()
    if not any(t and hmac.compare_digest(t, token) for t in tokens):
        raise AppError(403, "forbidden", "verification failed")
    return challenge[:200]


@router.post("/webhooks/whatsapp")
async def receive(request: Request, x_hub_signature_256: Annotated[str | None, Header()] = None):
    body = await request.body()
    if len(body) > MAX_BODY:
        raise AppError(413, "too_large", "payload too large")
    try:
        data = json.loads(body)
    except ValueError as e:
        raise AppError(400, "bad_request", "invalid JSON") from e
    by_phone: dict[str, list[dict]] = {}
    for entry in data.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            pid = (value.get("metadata") or {}).get("phone_number_id")
            if pid:
                by_phone.setdefault(str(pid), []).extend(parse_inbound(value))
    if not by_phone:
        return {"ok": True, "queued": 0}
    async with session_scope(bypass=True) as s:
        channels = (await s.scalars(select(Channel).where(Channel.kind == "whatsapp",
                                                          Channel.config["phone_number_id"].astext.in_(list(by_phone))))).all()
        for ch in channels:
            s.expunge(ch)
    verified = []
    for ch in channels:
        _, app_secret = await channel_secrets(ch)
        if app_secret and signature_ok(app_secret, body, x_hub_signature_256):
            verified.append(ch)
    if channels and not verified:
        raise AppError(401, "unauthorized", "invalid signature")
    queued = 0
    for ch in verified:
        if not ch.enabled or not await org_active(ch.org_id):
            continue
        async with session_scope(org_id=ch.org_id) as s:
            for m in by_phone.get(ch.config["phone_number_id"], []):
                s.add(Job(kind="whatsapp_inbound", payload={"org_id": str(ch.org_id), "channel_id": str(ch.id), **m}))
                queued += 1
    return {"ok": True, "queued": queued}
