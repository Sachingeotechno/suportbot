"""Phone calls through Plivo Audio Streaming (decision 78).

1. A call comes in: Plivo POSTs the Answer URL /api/v1/webhooks/plivo/voice, signed (X-Plivo-Signature-V3)
   with the account's auth token. We find the channel by the number called, open a conversation, and answer
   with Plivo XML: a bidirectional <Stream> to /api/v1/plivo/stream carrying a short-lived call token.
2. Plivo opens that WebSocket and sends 8 kHz mu-law audio. The relay (tools, "yes" or keypad 1 to confirm,
   transcripts, booking SMS) is the one Twilio calls use.
"""

import asyncio
import base64
import json
from typing import Annotated
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import APIRouter, Header, Request, WebSocket
from fastapi.responses import Response
from starlette.websockets import WebSocketDisconnect

from app.api.public.twilio import SORRY, Wire, find_channel, load_call, log, public_url, relay_call, start_conversation, stream_base
from app.channels.plivo import e164, signature_ok
from app.channels.twilio import call_token
from app.channels.whatsapp import _secret
from app.services.fields import mask

router = APIRouter(tags=["plivo"])


def plivo_xml(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="application/xml")


def sorry() -> Response:
    return plivo_xml(f'<Speak language="en-US">{escape(SORRY["en"])}</Speak><Hangup/>')


@router.post("/webhooks/plivo/voice")
async def incoming_call(request: Request,
                        x_plivo_signature_v3: Annotated[str | None, Header()] = None,
                        x_plivo_signature_ma_v3: Annotated[str | None, Header()] = None,
                        x_plivo_signature_v3_nonce: Annotated[str | None, Header()] = None):
    form = {k: str(v) for k, v in (await request.form()).items()}
    to, caller = e164(form.get("To", "")), e164(form.get("From", ""))
    ch = await find_channel(to, "plivo")
    if ch is None:
        log.info("plivo call to an unknown number or a suspended organization")
        return sorry()
    token = await _secret(ch.org_id, ch.config.get("auth_token_secret"))
    url = public_url(request)
    signed = token and any(signature_ok(token, url, form, x_plivo_signature_v3_nonce, h)
                           for h in (x_plivo_signature_v3, x_plivo_signature_ma_v3) if h)
    if not signed:
        log.warning("plivo webhook: bad signature for %s (check the Answer URL in Plivo is exactly %s)", ch.id, url)
        return Response(status_code=403)
    conv_id = await start_conversation(ch, caller, {"call_uuid": form.get("CallUUID")})
    if conv_id is None:
        return sorry()
    tok = call_token(channel_id=ch.id, conversation_id=conv_id, caller=caller)
    log.info("plivo call from %s to bot %s", mask(caller), ch.bot_id)
    # Plivo's extraHeaders only allow letters and digits, so the token rides in the stream URL (it expires in 2 min).
    stream = stream_base(url) + "/plivo/stream?t=" + quote(tok, safe="")
    return plivo_xml('<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">'
                     f"{escape(stream)}</Stream>")


def _parse(m: dict) -> tuple | None:
    ev = m.get("event")
    if ev == "media" and (m.get("media") or {}).get("track", "inbound") == "inbound":
        return ("audio", (m.get("media") or {}).get("payload") or "")
    if ev == "dtmf":
        return ("dtmf", (m.get("dtmf") or {}).get("digit"))
    if ev == "stop":
        return ("stop",)
    return None


@router.websocket("/plivo/stream")
async def media_stream(ws: WebSocket):
    call = await load_call(ws.query_params.get("t") or "")
    if call is None:
        await ws.close(code=1008)  # before accept: Plivo sees 403
        return
    await ws.accept()
    sid: str | None = None
    try:  # Plivo sends "start" (callId, streamId, media format) before any audio
        for _ in range(3):
            m = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
            if m.get("event") == "start":
                sid = (m.get("start") or {}).get("streamId") or m.get("streamId")
                break
    except (TimeoutError, ValueError, WebSocketDisconnect):
        pass
    if not sid:
        await ws.close(code=4403)
        return
    wire = Wire(audio=lambda ulaw: {"event": "playAudio", "media": {"contentType": "audio/x-mulaw", "sampleRate": 8000,
                                                                    "payload": base64.b64encode(ulaw).decode()}},
                clear=lambda: {"event": "clearAudio", "streamId": sid}, parse=_parse)
    await relay_call(ws, *call, wire, provider="plivo")
