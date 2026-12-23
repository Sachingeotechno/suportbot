"""Public chat API (design §10 'Public chat API', §11).

Auth: `X-Bot-Key` (public widget key, restricted to its allowed origins, or a server key)
plus a signed `session_token` per conversation. Bots are served from their PUBLISHED snapshot.
"""

import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.deps import client_ip
from app.errors import AppError, forbidden, not_found
from app.models import ApiKey, Bot, BotVersion, Contact, Conversation, Message
from app.schemas.channels import FeedbackIn, MessageIn, SessionIn
from app.security import create_session_token, decode_session_token, sha256_hex
from app.services.channels import widget_settings
from app.services.orgs import org_active
from app.services.conversations import inbound
from app.services.live import hub, next_event
from app.services.ratelimit import chat_limiter

router = APIRouter(tags=["public chat"])
log = logging.getLogger("supportbot.public")
_SNAPSHOTS: "OrderedDict[UUID, dict]" = OrderedDict()  # bot_version_id -> snapshot (immutable, so no invalidation)


def _snapshot_cache(version: BotVersion) -> dict:
    snap = _SNAPSHOTS.get(version.id)
    if snap is None:
        snap = _SNAPSHOTS[version.id] = version.snapshot
        while len(_SNAPSHOTS) > 128:
            _SNAPSHOTS.popitem(last=False)
    else:
        _SNAPSHOTS.move_to_end(version.id)
    return snap


@dataclass
class PublicCtx:
    bot: Bot
    key: ApiKey
    version: BotVersion
    snapshot: dict


def request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin and origin != "null":
        return origin.rstrip("/").lower()
    ref = request.headers.get("referer")  # same-origin GETs carry no Origin header
    if ref:
        p = urlparse(ref)
        if p.scheme and p.netloc:
            return f"{p.scheme}://{p.netloc}".lower()
    return None


async def resolve_key(request: Request, slug: str | None, raw_key: str | None) -> tuple[ApiKey, Bot]:
    if not raw_key:
        raise AppError(401, "unauthorized", "missing X-Bot-Key")
    async with session_scope(bypass=True) as s:
        key = await s.scalar(select(ApiKey).where(ApiKey.key_hash == sha256_hex(raw_key)))
        bot = await s.get(Bot, key.bot_id) if key else None
    if key is None or key.revoked_at is not None or bot is None or (slug is not None and bot.slug != slug):
        raise AppError(401, "unauthorized", "invalid bot key")
    if not await org_active(bot.org_id):
        raise AppError(404, "bot_unavailable", "this bot is not available right now")
    if key.kind == "public_widget":
        origin = request_origin(request)
        allowed = {o.lower() for o in (key.allowed_origins or [])} | {o.rstrip("/").lower() for o in get_settings().public_origins}
        if origin is None or origin not in allowed:
            log.info("rejected origin %s for key %s", origin, key.prefix)
            raise forbidden("this website is not allowed to use this bot")
    return key, bot


async def public_ctx(request: Request, slug: str, x_bot_key: Annotated[str | None, Header()] = None) -> PublicCtx:
    key, bot = await resolve_key(request, slug, x_bot_key)
    if bot.status != "live" or bot.published_version_id is None:
        raise AppError(404, "bot_unavailable", "this bot is not available right now")
    async with session_scope(org_id=bot.org_id) as s:
        version = await s.get(BotVersion, bot.published_version_id)
    return PublicCtx(bot=bot, key=key, version=version, snapshot=_snapshot_cache(version))


Public = Annotated[PublicCtx, Depends(public_ctx)]


def _session(token: str, ctx: PublicCtx) -> UUID:
    dec = decode_session_token(token)
    if dec is None or dec[1] != ctx.bot.id:
        raise AppError(401, "invalid_session", "session expired, please start a new chat")
    return dec[0]


@router.get("/bots/{slug}/config")
async def bot_config(ctx: Public):
    cfg = ctx.snapshot["config"]
    return {
        "bot": {"name": ctx.bot.name, "slug": ctx.bot.slug},
        "avatar_url": cfg.get("avatar_url"),
        "widget": widget_settings(ctx.bot),
        "greeting": cfg.get("greeting") or {},
        "quick_replies": cfg.get("quick_replies") or [],
        "languages": cfg.get("languages") or ["en"],
        "disclaimer": cfg.get("disclaimer") or "",
        "voice": {"enabled": bool((cfg.get("voice") or {}).get("enabled")), "max_minutes": (cfg.get("voice") or {}).get("max_minutes", 5)},
    }


@router.post("/bots/{slug}/sessions")
async def start_session(body: SessionIn, ctx: Public, request: Request):
    s_ = get_settings()
    if not chat_limiter.hit(f"sess:{client_ip(request)}", s_.chat_sessions_per_minute):
        raise AppError(429, "rate_limited", "too many new chats, please wait a minute")
    bot = ctx.bot
    since = datetime.now(UTC) - timedelta(hours=s_.chat_session_hours)
    async with session_scope(org_id=bot.org_id) as s:
        contact = await s.scalar(select(Contact).where(Contact.bot_id == bot.id, Contact.channel == "widget", Contact.external_id == body.visitor_id))
        if contact is None:
            contact = Contact(org_id=bot.org_id, bot_id=bot.id, channel="widget", external_id=body.visitor_id,
                              attributes={k: str(v)[:200] for k, v in body.metadata.items()})
            s.add(contact)
            await s.flush()
        conv = await s.scalar(
            select(Conversation).where(Conversation.contact_id == contact.id, Conversation.channel == "widget",
                                       Conversation.mode != "closed", Conversation.last_message_at >= since)
            .order_by(Conversation.last_message_at.desc()).limit(1))
        resumed = conv is not None
        if conv is None:
            conv = Conversation(org_id=bot.org_id, bot_id=bot.id, bot_version_id=ctx.version.id, contact_id=contact.id, channel="widget",
                                state={"lang": body.lang, "lang_pref": body.lang} if body.lang else {})
            s.add(conv)
            await s.flush()
        else:
            conv.bot_version_id = ctx.version.id
            if body.lang:
                conv.state = {**conv.state, "lang": body.lang, "lang_pref": body.lang}
        cid = conv.id
    return {"session_token": create_session_token(cid, bot.id), "conversation_id": str(cid), "resumed": resumed}


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post("/bots/{slug}/messages")
async def send_message(body: MessageIn, ctx: Public, request: Request):
    conv_id = _session(body.session_token, ctx)
    if not chat_limiter.hit(f"msg:{conv_id}", get_settings().chat_messages_per_minute):
        raise AppError(429, "rate_limited", "you are sending messages too fast, please wait a moment")
    async with session_scope(org_id=ctx.bot.org_id) as s:
        conv = await s.get(Conversation, conv_id)
        if conv is None or conv.bot_id != ctx.bot.id:
            raise AppError(401, "invalid_session", "session expired, please start a new chat")
        if conv.mode == "closed":
            raise AppError(401, "invalid_session", "this chat has ended, please start a new one")

    async def events():
        async for ev, data in inbound(org_id=ctx.bot.org_id, conversation_id=conv_id, snapshot=ctx.snapshot,
                                      text=body.text, payload=body.payload, lang=body.lang):
            if ev != "debug":  # the debug trace is for the admin playground only
                yield ev, data

    if "text/event-stream" in request.headers.get("accept", ""):
        async def stream():
            try:
                async for ev, data in events():
                    yield _sse(ev, data)
            except Exception as e:  # never leave the widget hanging
                log.exception("public chat turn failed")
                yield _sse("error", {"message": "Sorry, something went wrong. Please try again."})
                del e
            yield _sse("done", {})

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    message: dict = {}
    async for ev, data in events():
        if ev == "message":
            message = data
    return {"conversation_id": str(conv_id), "message": message}


@router.get("/bots/{slug}/sessions/{conversation_id}/messages")
async def history(conversation_id: UUID, ctx: Public, x_session_token: Annotated[str | None, Header()] = None):
    if _session(x_session_token or "", ctx) != conversation_id:
        raise AppError(401, "invalid_session", "session expired, please start a new chat")
    async with session_scope(org_id=ctx.bot.org_id) as s:
        conv = await s.get(Conversation, conversation_id)
        if conv is None:
            raise not_found("conversation")
        rows = (await s.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.role.in_(VISIBLE))
                                .order_by(Message.id.desc()).limit(50))).all()
        state, mode = conv.state or {}, conv.mode
    pending = state.get("pending_action") or {}
    live_payload = f"confirm:{pending['id']}" if pending.get("status") == "awaiting_confirmation" else None
    out = []
    for i, m in enumerate(reversed(rows)):
        meta = m.meta or {}
        last = i == len(rows) - 1
        buttons = meta.get("buttons") or []
        # Buttons are only actionable while their pending action is still waiting.
        if not (last and buttons and buttons[0]["payload"] == live_payload):
            buttons = []
        out.append(_public_message(m, buttons))
    return {"conversation_id": str(conversation_id), "lang": state.get("lang_pref"), "mode": mode, "messages": out}


VISIBLE = ("user", "assistant", "operator", "system")


def _public_message(m: Message, buttons: list | None = None) -> dict:
    meta = m.meta or {}
    return {"id": m.id, "role": m.role, "text": m.content or "", "citations": m.citations or [], "buttons": buttons or [],
            "record": meta.get("record"), "feedback": m.feedback, "created_at": m.created_at}


@router.get("/bots/{slug}/sessions/{conversation_id}/events")
async def session_events(conversation_id: UUID, ctx: Public, after: int = Query(0, ge=0), wait: int = Query(0, ge=0, le=300),
                         x_session_token: Annotated[str | None, Header()] = None):
    """SSE for live chats: operator/system messages after `after` and mode changes. The stream
    ends after `wait` seconds (default LIVE_STREAM_SECONDS); the widget reconnects with the last id."""
    if _session(x_session_token or "", ctx) != conversation_id:
        raise AppError(401, "invalid_session", "session expired, please start a new chat")
    org_id, cid = ctx.bot.org_id, str(conversation_id)
    duration = wait or get_settings().live_stream_seconds

    async def read(last: int) -> tuple[list[Message], str]:
        async with session_scope(org_id=org_id) as s:
            conv = await s.get(Conversation, conversation_id)
            rows = (await s.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.id > last,
                                                          Message.role.in_(("operator", "system")))
                                    .order_by(Message.id).limit(50))).all()
            return list(rows), (conv.mode if conv else "closed")

    async def gen():
        last, mode = after, None
        end = time.monotonic() + duration
        async with hub.subscribe(lambda ev: ev.get("conversation_id") == cid) as q:
            while True:
                rows, now_mode = await read(last)
                for m in rows:
                    last = m.id
                    yield _sse("message", _public_message(m))
                if now_mode != mode:
                    mode = now_mode
                    yield _sse("mode", {"mode": mode})
                left = end - time.monotonic()
                if left <= 0:
                    break
                # Wake on a notification, or re-read every 10 s in case one was missed.
                if await next_event(q, min(10.0, left)) is None:
                    yield ": ping\n\n"
        yield _sse("done", {"after": last})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/messages/{message_id}/feedback", status_code=204)
async def feedback(message_id: int, body: FeedbackIn):
    dec = decode_session_token(body.session_token)
    if dec is None:
        raise AppError(401, "invalid_session", "session expired")
    conv_id, bot_id = dec
    async with session_scope(bypass=True) as s:
        bot = await s.get(Bot, bot_id)
    if bot is None:
        raise not_found("message")
    async with session_scope(org_id=bot.org_id) as s:
        m = await s.get(Message, message_id)
        if m is None or m.conversation_id != conv_id or m.role != "assistant":
            raise not_found("message")
        m.feedback = body.value or None
