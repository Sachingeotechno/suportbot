"""Voice calls for visitors: WebSocket /api/v1/bots/{slug}/voice (decision 72).

Browsers cannot set headers on a WebSocket, so the widget key and session token come in the first
message, never in the URL (URLs land in proxy logs). The website check uses the Origin header the
browser always sends on a WebSocket handshake.
"""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.config import get_settings
from app.db import session_scope
from app.deps import client_ip
from app.engine.voice import VoiceError, VoiceSession
from app.errors import AppError
from app.models import BotVersion
from app.security import decode_session_token
from app.services.ratelimit import chat_limiter

router = APIRouter(tags=["voice"])
log = logging.getLogger("supportbot.voice")
MAX_FRAME = 64 * 1024  # 2 s of 16 kHz PCM16; the widget sends 100 ms frames


async def refuse(ws: WebSocket, code: str, message: str) -> None:
    try:
        await ws.send_json({"type": "error", "code": code, "message": message})
        await ws.close(code=4400)
    except Exception:
        pass


async def first_message(ws: WebSocket) -> dict:
    try:
        msg = await asyncio.wait_for(ws.receive_text(), 10)
        data = json.loads(msg)
    except (asyncio.TimeoutError, ValueError, KeyError, WebSocketDisconnect):
        raise VoiceError("bad_start", "send {\"type\": \"start\", ...} first") from None
    if not isinstance(data, dict) or data.get("type") != "start":
        raise VoiceError("bad_start", "send {\"type\": \"start\", ...} first")
    return data


async def serve(ws: WebSocket, sess: VoiceSession) -> None:
    """Run an opened-or-not session until the call ends; always closes the socket."""
    try:
        ready = await sess.open()
    except VoiceError as e:
        await refuse(ws, e.code, e.message)
        return
    await ws.send_json(ready)

    async def client() -> None:
        while not sess.closed:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                await sess.end("disconnected")
                return
            if m.get("bytes") is not None:
                if len(m["bytes"]) <= MAX_FRAME:
                    await sess.on_audio(m["bytes"])
            elif m.get("text"):
                try:
                    data = json.loads(m["text"])
                except ValueError:
                    continue
                if isinstance(data, dict):
                    await sess.on_json(data)

    tasks = [asyncio.create_task(t) for t in (client(), sess.pump(), sess.run_timer())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                log.error("voice call failed", exc_info=t.exception())
                try:
                    await ws.send_json({"type": "error", "code": "internal", "message": "the call stopped because of an error"})
                except Exception:
                    pass
    finally:
        for t in tasks:
            t.cancel()
        await sess.end(sess.ended_reason or "disconnected")
        if ws.client_state == WebSocketState.CONNECTED:
            try:
                await ws.close()
            except Exception:
                pass


def ws_senders(ws: WebSocket):
    async def send_json(d: dict) -> None:
        if ws.client_state == WebSocketState.CONNECTED:
            await ws.send_json(d)

    async def send_bytes(b: bytes) -> None:
        if ws.client_state == WebSocketState.CONNECTED:
            await ws.send_bytes(b)

    return send_json, send_bytes


@router.websocket("/bots/{slug}/voice")
async def voice_call(ws: WebSocket, slug: str):
    from app.api.public.chat import _snapshot_cache, resolve_key

    await ws.accept()
    try:
        start = await first_message(ws)
        if not chat_limiter.hit(f"voice:{client_ip(ws)}", get_settings().chat_sessions_per_minute):
            raise VoiceError("rate_limited", "too many calls, please wait a minute")
        try:
            _key, bot = await resolve_key(ws, slug, start.get("key"))
        except AppError as e:
            raise VoiceError(e.code, e.message) from None
        if bot.status != "live" or bot.published_version_id is None:
            raise VoiceError("bot_unavailable", "this bot is not available right now")
        async with session_scope(org_id=bot.org_id) as s:
            version = await s.get(BotVersion, bot.published_version_id)
        snapshot = _snapshot_cache(version)
        if not (snapshot["config"].get("voice") or {}).get("enabled"):
            raise VoiceError("voice_disabled", "voice is not turned on for this bot")
        dec = decode_session_token(str(start.get("session_token") or ""))
        if dec is None or dec[1] != bot.id:
            raise VoiceError("invalid_session", "session expired, please start a new chat")
    except VoiceError as e:
        await refuse(ws, e.code, e.message)
        return
    send_json, send_bytes = ws_senders(ws)
    await serve(ws, VoiceSession(org_id=bot.org_id, conversation_id=dec[0], snapshot=snapshot, channel="widget",
                                 send_json=send_json, send_bytes=send_bytes))
