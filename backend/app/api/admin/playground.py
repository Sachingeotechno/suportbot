"""Playground: chat with the DRAFT config over SSE, with a debug trace (design §5 module 10)."""

import json
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.deps import OrgContext, require, tenant_session
from app.engine.orchestrator import handle_message
from app.errors import not_found
from app.models import Conversation
from app.services import bots

router = APIRouter(tags=["playground"])
log = logging.getLogger("supportbot.playground")


class PlaygroundIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None  # omit to start a new session ("Reset session")
    payload: str | None = Field(None, max_length=100, description="Button payload, e.g. confirm:pa_1234")


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post("/bots/{bot_id}/playground/messages")
async def playground_message(bot_id: UUID, body: PlaygroundIn, ctx: Annotated[OrgContext, Depends(require("editor"))]):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        snapshot = await bots.build_snapshot(s, bot)  # draft config, live entity data
        if body.conversation_id:
            conv = await s.get(Conversation, body.conversation_id)
            if conv is None or conv.bot_id != bot.id or conv.channel != "playground":
                raise not_found("playground session")
        else:
            conv = Conversation(org_id=ctx.org_id, bot_id=bot.id, bot_version_id=None, channel="playground", state={})
            s.add(conv)
            await s.flush()
        conv_id = conv.id

    async def stream():
        yield sse("session", {"conversation_id": str(conv_id)})
        try:
            async for event, data in handle_message(org_id=ctx.org_id, conversation_id=conv_id, snapshot=snapshot, text=body.text, payload=body.payload):
                yield sse(event, data)
        except Exception as e:  # never leave the client hanging
            log.exception("playground turn failed")
            yield sse("error", {"message": f"internal error: {type(e).__name__}"})
        yield sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.websocket("/bots/{bot_id}/playground/voice")
async def playground_voice(ws: WebSocket, bot_id: UUID):
    """Voice call against the DRAFT config (works before voice is enabled for visitors).
    First message: {"type":"start","access_token","org_id","conversation_id"?}."""
    from app.api.public.voice import first_message, refuse, serve, ws_senders
    from app.db import session_scope
    from app.deps import client_ip, resolve_org_context
    from app.engine.voice import VoiceError, VoiceSession
    from app.errors import AppError
    from app.models import User
    from app.security import decode_access_token

    await ws.accept()
    try:
        start = await first_message(ws)
        user_id = decode_access_token(str(start.get("access_token") or ""))
        if user_id is None:
            raise VoiceError("unauthorized", "invalid or expired token")
        async with session_scope(user_id=user_id) as s:
            user = await s.get(User, user_id)
        if user is None or not user.is_active:
            raise VoiceError("unauthorized", "user not found or inactive")
        try:
            ctx = await resolve_org_context(user, UUID(str(start.get("org_id"))), client_ip(ws))
        except (AppError, ValueError):
            raise VoiceError("forbidden", "not a member of this organization") from None
        if not ctx.has("editor"):
            raise VoiceError("forbidden", "requires role editor")
        async with tenant_session(ctx) as s:
            try:
                bot = await bots.get_bot(s, ctx.org_id, bot_id)
            except AppError:
                raise VoiceError("not_found", "bot not found") from None
            snapshot = await bots.build_snapshot(s, bot)
            conv = None
            if start.get("conversation_id"):
                conv = await s.get(Conversation, UUID(str(start["conversation_id"])))
                if conv is None or conv.bot_id != bot.id or conv.channel != "playground":
                    conv = None
            if conv is None:
                conv = Conversation(org_id=ctx.org_id, bot_id=bot.id, bot_version_id=None, channel="playground", state={})
                s.add(conv)
                await s.flush()
            conv_id = conv.id
    except VoiceError as e:
        await refuse(ws, e.code, e.message)
        return
    send_json, send_bytes = ws_senders(ws)
    await serve(ws, VoiceSession(org_id=ctx.org_id, conversation_id=conv_id, snapshot=snapshot, channel="playground",
                                 send_json=send_json, send_bytes=send_bytes))
