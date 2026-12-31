"""Conversations & handoff (design §10 'Conversations'): inbox, transcript, takeover, operator
reply, release, and a live SSE stream of handoffs/messages for the org."""

import time
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import get_settings
from app.deps import OrgContext, require, tenant_session
from app.schemas.common import Page
from app.services import bots as bots_svc
from app.services import conversations as convs
from app.services.live import hub, next_event, sse

router = APIRouter(tags=["conversations"])
Operator = Annotated[OrgContext, Depends(require("operator"))]


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.get("/conversations", response_model=Page[dict])
async def list_all(ctx: Operator, bot_id: UUID | None = None, mode: str | None = None, channel: str | None = None,
                   outcome: str | None = None, q: str | None = Query(None, max_length=100),
                   date_from: Annotated[datetime | None, Query(alias="from")] = None,
                   date_to: Annotated[datetime | None, Query(alias="to")] = None,
                   page: int = Query(1, ge=1), size: int = Query(30, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        items, total = await convs.list_conversations(s, ctx.org_id, bot_id=bot_id, mode=mode, channel=channel, outcome=outcome, q=q,
                                                      date_from=date_from, date_to=date_to, page=page, size=size)
    return Page(items=items, total=total, page=page, size=size)


@router.get("/bots/{bot_id}/conversations", response_model=Page[dict])
async def list_for_bot(bot_id: UUID, ctx: Operator, mode: str | None = None, channel: str | None = None, outcome: str | None = None,
                       q: str | None = Query(None, max_length=100), page: int = Query(1, ge=1), size: int = Query(30, ge=1, le=100)):
    async with tenant_session(ctx) as s:
        await bots_svc.get_bot(s, ctx.org_id, bot_id)  # 404 for another org's bot, like every other bot route
    return await list_all(ctx, bot_id=bot_id, mode=mode, channel=channel, outcome=outcome, q=q, date_from=None, date_to=None, page=page, size=size)


@router.get("/conversations/waiting")
async def waiting(ctx: Operator):
    async with tenant_session(ctx) as s:
        return {"waiting": await convs.waiting_count(s, ctx.org_id)}


@router.get("/conversations/{cid}")
async def detail(cid: UUID, ctx: Operator):
    async with tenant_session(ctx) as s:
        return await convs.conversation_detail(s, await convs.get_conversation(s, ctx.org_id, cid))


@router.get("/conversations/{cid}/thread")
async def thread(cid: UUID, ctx: Operator):
    """This conversation and all earlier ones of the same person (same phone number, or same contact), oldest first."""
    async with tenant_session(ctx) as s:
        return await convs.person_thread(s, await convs.get_conversation(s, ctx.org_id, cid))


@router.post("/conversations/{cid}/takeover")
async def takeover(cid: UUID, ctx: Operator):
    async with tenant_session(ctx) as s:
        c = await convs.takeover(s, await convs.get_conversation(s, ctx.org_id, cid), ctx.user, ip=ctx.ip)
        return await convs.conversation_detail(s, c)


@router.post("/conversations/{cid}/messages", status_code=201)
async def reply(cid: UUID, body: ReplyIn, ctx: Operator):
    async with tenant_session(ctx) as s:
        c = await convs.get_conversation(s, ctx.org_id, cid)
        m = await convs.operator_reply(s, c, ctx.user, body.text.strip(), is_admin=ctx.has("org_admin"))
        return (await convs.message_out(s, [m]))[0]


@router.post("/conversations/{cid}/release")
async def release(cid: UUID, ctx: Operator):
    async with tenant_session(ctx) as s:
        c = await convs.release(s, await convs.get_conversation(s, ctx.org_id, cid), ctx.user, ip=ctx.ip)
        return await convs.conversation_detail(s, c)


@router.get("/handoff/stream")
async def stream(ctx: Operator, wait: int = Query(0, ge=0, le=300)):
    """SSE: `handoff`, `message` and `mode` events for this org (ids only; fetch details via the API).
    The stream ends after `wait` seconds (default LIVE_STREAM_SECONDS); clients reconnect."""
    org = str(ctx.org_id)
    duration = wait or get_settings().live_stream_seconds

    async def gen():
        yield ": connected\n\n"
        end = time.monotonic() + duration
        async with hub.subscribe(lambda ev: ev.get("org_id") == org) as q:
            yield sse("ready", {})
            while (left := end - time.monotonic()) > 0:
                ev = await next_event(q, min(15.0, left))
                if ev is None:
                    yield ": ping\n\n"
                    continue
                yield sse(ev["kind"], {k: v for k, v in ev.items() if k not in ("kind", "org_id")})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
