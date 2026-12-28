"""Phone calls through Smartping VoiceStreaming (decision 81).

Smartping opens wss://<host>/api/v1/smartping/stream/<channel stream key>?bot_phone_number=...&origination_number=...&call_direction=...&call_uuid=... for every inbound call to the DID and every outbound call
we request. There is no webhook or signature, so the per-channel stream key in the URL is the credential; a
connection without a matching key is refused before it is accepted. After "connected" and "start", the call runs
through the same relay as Twilio and Plivo.
"""

import asyncio
import hmac
import json
import logging

from fastapi import APIRouter, WebSocket
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from app.api.public.twilio import Wire, load_call, relay_call, start_conversation
from app.channels.smartping import codec_of, e164, frames, hangup, transfer
from app.channels.twilio import call_token
from app.db import session_scope
from app.models import Channel
from app.services.fields import mask
from app.services.orgs import org_active

router = APIRouter(tags=["smartping"])
log = logging.getLogger("supportbot.smartping")


async def channel_for_key(key: str) -> Channel | None:
    if not key or len(key) < 20:
        return None
    async with session_scope(bypass=True) as s:
        ch = await s.scalar(select(Channel).where(Channel.kind == "phone", Channel.config["provider"].astext == "smartping",
                                                  Channel.config["stream_key"].astext == key))
        if ch is not None:
            s.expunge(ch)
    if ch is None or not hmac.compare_digest(str(ch.config.get("stream_key")), key) or not await org_active(ch.org_id):
        return None
    return ch


def _parse(m: dict, lock: dict | None = None) -> tuple | None:
    """Caller audio is the FIRST media track Smartping sends: on inbound calls it is labelled "inbound", but on
    outbound calls the customer's voice can arrive as "outbound" (both labels are in Smartping's guide). The customer's
    line streams from the moment the call connects, so it always comes first; a second track that starts later (an echo
    of the bot's own audio) is ignored, so the bot never hears itself."""
    ev = m.get("event")
    if ev == "media":
        track = (m.get("media") or {}).get("track") or "inbound"
        if lock is None:
            lock = {}
        if lock.setdefault("track", track) != track:
            return None
        return ("audio", (m.get("media") or {}).get("payload") or "")
    if ev == "dtmf":  # not in Smartping's guide; handled in case it is sent Twilio-style
        return ("dtmf", (m.get("dtmf") or {}).get("digit"))
    if ev == "stop":
        return ("stop",)
    return None


def outbound_rules(custom: dict) -> str:
    name = " ".join(str(custom.get(k) or "") for k in ("First_Name", "Last_Name")).strip() or str(custom.get("name") or "")
    purpose = str(custom.get("purpose") or "").strip()
    return ("\n- This is an OUTBOUND call: you called the customer. Greet them" + (f" by name ({name})" if name else "")
            + ", say who you are and why you are calling" + (f": {purpose}" if purpose else "") + ". Keep it short and polite;"
            " if it is a bad time, offer to call back later and end the call.")


@router.websocket("/smartping/stream/{key}")
async def media_stream(ws: WebSocket, key: str):
    q = ws.query_params
    ch = await channel_for_key(key)
    if ch is None:
        await ws.close(code=1008)  # before accept: refused
        return
    await ws.accept()
    sid, start = None, {}
    try:  # "connected", then "start" with the stream id, media format and custom parameters
        for _ in range(5):
            m = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
            if m.get("event") == "start":
                start = m.get("start") or {}
                sid = m.get("streamSid") or start.get("streamSid")
                break
    except (TimeoutError, ValueError, WebSocketDisconnect):
        pass
    if not sid:
        await ws.close(code=4403)
        return
    custom = {str(k): v for k, v in (start.get("customParameters") or {}).items()}
    outbound = "out" in (q.get("call_direction") or "").lower() or bool(custom.get("customer_number"))
    caller = e164(str(custom.get("customer_number") or "") if outbound and custom.get("customer_number")
                  else q.get("origination_number") or "")
    conv_id = await start_conversation(ch, caller, {"call_uuid": q.get("call_uuid") or start.get("callSid"),
                                                    "direction": "outbound" if outbound else "inbound"})
    call = await load_call(call_token(channel_id=ch.id, conversation_id=conv_id, caller=caller)) if conv_id else None
    if call is None:  # bot paused, unpublished or the channel is off
        await ws.send_text(json.dumps(hangup()))
        await ws.close()
        return
    codec = codec_of(start.get("mediaFormat"))
    buf = bytearray()

    def finish(reason: str) -> dict | None:
        seen["ended:" + (reason or "?")] = 1
        if reason == "hangup":  # the caller already hung up
            return None
        if reason == "handoff":
            return transfer(ch.config, conversation_id=str(conv_id)) or hangup()
        return hangup()

    # What Smartping actually sends, for diagnosing calls: media frames per track and other events (no audio, no numbers).
    seen: dict[str, int] = {}
    lock: dict = {}
    began = asyncio.get_running_loop().time()

    def parse(m: dict) -> tuple | None:
        ev = str(m.get("event") or "?")
        k = f"media:{(m.get('media') or {}).get('track', '-')}" if ev == "media" else ev
        seen[k] = seen.get(k, 0) + 1
        return _parse(m, lock)

    wire = Wire(audio=lambda a: frames(a, codec, sid, buf), clear=lambda: (buf.clear(), {"event": "clear", "streamSid": sid})[1],
                parse=parse, codec=codec, finish=finish)
    log.info("smartping %s call with %s to bot %s (%s); start keys=%s mediaFormat=%s tracks=%s", "outbound" if outbound else "inbound",
             mask(caller), ch.bot_id, codec, sorted(start), start.get("mediaFormat"), start.get("tracks"))
    try:
        await relay_call(ws, *call, wire, provider="smartping", extra=outbound_rules(custom) if outbound else "")
    finally:
        log.info("smartping call %s ended after %.0f s; caller track %s; received %s", conv_id,
                 asyncio.get_running_loop().time() - began, lock.get("track"), seen)
