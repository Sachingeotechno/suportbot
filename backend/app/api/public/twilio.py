"""Phone calls through Twilio (decision 74); the call relay is shared with Plivo (decision 78).

1. A call comes in: Twilio POSTs /api/v1/webhooks/twilio/voice (signed with the account's auth token).
   We find the channel by the number called, open a conversation, and answer with TwiML that
   connects the call to our media stream, passing a short-lived call token as a <Parameter>.
2. Twilio opens the WebSocket /api/v1/twilio/stream and sends 8 kHz mu-law audio. We relay it to the
   same VoiceSession the widget uses (tools, server-side "yes" or keypad 1 to confirm, transcripts).
3. After a booking, the caller gets the reference number by SMS (if turned on for the channel).
"""

import asyncio
import base64
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, Header, Request, WebSocket
from fastapi.responses import Response
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.channels import plivo as plivo_api
from app.channels.twilio import (
    Inbound,
    Outbound,
    PcmInbound,
    PcmOutbound,
    TwilioError,
    call_token,
    local_number,
    read_call_token,
    send_sms,
    signature_ok,
)
from app.channels.whatsapp import _secret
from app.config import get_settings
from app.db import session_scope
from app.engine.voice import VoiceError, VoiceSession
from app.models import Bot, BotVersion, Channel, Contact, Conversation
from app.services.fields import mask
from app.services.orgs import org_active

router = APIRouter(tags=["twilio"])
log = logging.getLogger("supportbot.twilio")

SORRY = {"en": "Sorry, this number cannot take calls right now. Please try again later.",
         "hi": "माफ़ कीजिए, अभी इस नंबर पर बात नहीं हो सकती। कृपया बाद में फ़ोन करें।"}


def twiml(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="text/xml")


def sorry() -> Response:
    return twiml(f'<Say language="en-IN">{escape(SORRY["en"])}</Say><Hangup/>')


def public_url(request: Request) -> str:
    """The URL Twilio called (it signs exactly that). Behind a tunnel/proxy, use the forwarded scheme and host."""
    base = get_settings().public_base_url
    if base:
        return base.rstrip("/") + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")


async def find_channel(number: str, provider: str) -> Channel | None:
    """The phone channel for the number called (numbers are unique across orgs), if its org is active."""
    async with session_scope(bypass=True) as s:
        ch = await s.scalar(select(Channel).where(Channel.kind == "phone", Channel.config["phone_number"].astext == number))
        if ch is not None:
            s.expunge(ch)
    if ch is None or (ch.config.get("provider") or "twilio") != provider or not await org_active(ch.org_id):
        return None
    return ch


async def start_conversation(ch: Channel, caller: str, state: dict) -> UUID | None:
    """Opens the call's conversation, or None when the bot cannot take calls (disabled, paused, unpublished)."""
    async with session_scope(org_id=ch.org_id) as s:
        bot = await s.get(Bot, ch.bot_id)
        if not ch.enabled or bot is None or bot.status != "live" or bot.published_version_id is None:
            return None
        contact = await s.scalar(select(Contact).where(Contact.bot_id == bot.id, Contact.channel == "phone", Contact.external_id == caller))
        if contact is None:
            contact = Contact(org_id=ch.org_id, bot_id=bot.id, channel="phone", external_id=caller, phone=caller)
            s.add(contact)
            await s.flush()
        conv = Conversation(org_id=ch.org_id, bot_id=bot.id, bot_version_id=bot.published_version_id, contact_id=contact.id,
                            channel="phone", state=state)
        s.add(conv)
        await s.flush()
        return conv.id


def stream_base(url: str) -> str:
    """https://host/api/v1/webhooks/... -> wss://host/api/v1"""
    return url.split("/api/")[0].replace("https://", "wss://").replace("http://", "ws://") + "/api/v1"


@router.post("/webhooks/twilio/voice")
async def incoming_call(request: Request, x_twilio_signature: Annotated[str | None, Header()] = None):
    form = {k: str(v) for k, v in (await request.form()).items()}
    to, caller = form.get("To", ""), form.get("From", "")
    ch = await find_channel(to, "twilio")
    if ch is None:
        log.info("twilio call to an unknown number or a suspended organization")
        return sorry()
    token = await _secret(ch.org_id, ch.config.get("auth_token_secret"))
    url = public_url(request)
    if not token or not signature_ok(token, url, form, x_twilio_signature) or form.get("AccountSid") != ch.config.get("account_sid"):
        log.warning("twilio webhook: bad signature for %s (check the webhook URL in Twilio is exactly %s)", ch.id, url)
        return Response(status_code=403)
    conv_id = await start_conversation(ch, caller, {"call_sid": form.get("CallSid")})
    if conv_id is None:
        return sorry()
    tok = call_token(channel_id=ch.id, conversation_id=conv_id, caller=caller)
    log.info("twilio call from %s to bot %s", mask(caller), ch.bot_id)
    stream = stream_base(url) + "/twilio/stream"
    return twiml(f'<Connect><Stream url={quoteattr(stream)}><Parameter name="token" value={quoteattr(tok)}/></Stream></Connect>')


def caller_rules(caller: str, sms: bool, mode: str = "confirm") -> str:
    num = local_number(caller)
    if not num:
        return ""
    if mode == "use":  # voice.caller_number = "use" (decision 86)
        ask = f"""When a form needs their mobile number, use {num} without asking for it or reading it out.
  Only if the caller says they want a different number, ask for it and repeat it back."""
    else:
        ask = f"""When a form needs their mobile number, ask
  "Shall I use the number you are calling from, ending {num[-4:]}?" If they agree, use {num}; if not, ask for the number and repeat it back."""
    return f"""
- This is a PHONE call. The caller is calling from {num}. {ask}
- After a booking is saved, read the reference number slowly.""" + (" Then say it will also come by SMS to the number they are calling from." if sms else "")


def sms_on(ch: Channel) -> bool:
    """Booking SMS: Twilio and Plivo can send it; Smartping's voice API has no SMS."""
    return (ch.config.get("provider") or "twilio") != "smartping" and bool(ch.config.get("sms_after_booking", True))


@dataclass
class Wire:
    """How one provider frames call audio on its WebSocket."""
    audio: Callable[[bytes], dict | list[dict]]  # 8 kHz audio to the caller (one or more messages)
    clear: Callable[[], dict]  # stop what is playing (the caller spoke over the bot)
    parse: Callable[[dict], tuple | None]  # ("audio", b64) | ("dtmf", digit) | ("stop",) | None
    codec: str = "mulaw"  # mulaw | pcm16, both 8 kHz
    finish: Callable[[str], dict | None] | None = None  # last message for an end reason (hang up, transfer)


async def load_call(token: str) -> tuple[Channel, UUID, str, BotVersion] | None:
    claims = read_call_token(token)
    if not claims:
        return None
    ch_id, conv_id, caller = UUID(claims["ch"]), UUID(claims["cv"]), claims["from"]
    async with session_scope(bypass=True) as s:
        ch = await s.get(Channel, ch_id)
        if ch is not None:
            s.expunge(ch)
    if ch is None or not ch.enabled:
        return None
    async with session_scope(org_id=ch.org_id) as s:
        bot = await s.get(Bot, ch.bot_id)
        version = await s.get(BotVersion, bot.published_version_id) if bot and bot.published_version_id else None
    return (ch, conv_id, caller, version) if version is not None else None


def _twilio_parse(m: dict) -> tuple | None:
    ev = m.get("event")
    if ev == "media" and (m.get("media") or {}).get("track", "inbound") == "inbound":
        return ("audio", (m.get("media") or {}).get("payload") or "")
    if ev == "dtmf":
        return ("dtmf", (m.get("dtmf") or {}).get("digit"))
    if ev == "stop":
        return ("stop",)
    return None


@router.websocket("/twilio/stream")
async def media_stream(ws: WebSocket):
    await ws.accept()
    sid: str | None = None
    start: dict = {}
    try:  # Twilio sends "connected" then "start" (with our token) before any audio
        for _ in range(3):
            m = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
            if m.get("event") == "start":
                start, sid = m.get("start") or {}, m.get("streamSid")
                break
    except (TimeoutError, ValueError, WebSocketDisconnect):
        pass
    call = await load_call(str((start.get("customParameters") or {}).get("token") or "")) if sid else None
    if call is None:
        await ws.close(code=4403)
        return
    wire = Wire(audio=lambda ulaw: {"event": "media", "streamSid": sid, "media": {"payload": base64.b64encode(ulaw).decode()}},
                clear=lambda: {"event": "clear", "streamSid": sid}, parse=_twilio_parse)
    await relay_call(ws, *call, wire, provider="twilio")


async def relay_call(ws: WebSocket, ch: Channel, conv_id: UUID, caller: str, version: BotVersion, wire: Wire, *, provider: str,
                     extra: str = "") -> None:
    """Relays one phone call between the provider's audio stream and a VoiceSession (Gemini Live)."""
    inbound, outbound = (PcmInbound(), PcmOutbound()) if wire.codec == "pcm16" else (Inbound(), Outbound())
    buttons: list[dict] = []
    sms_tasks: set[asyncio.Task] = set()
    closed = asyncio.Event()
    loop = asyncio.get_running_loop()
    plays_until = loop.time()  # when the audio sent so far finishes playing at the caller's end

    async def send_bytes(pcm24: bytes) -> None:
        nonlocal plays_until
        plays_until = max(plays_until, loop.time()) + len(pcm24) / 48000  # 24 kHz, 16-bit mono
        ulaw = outbound.convert(pcm24)
        if ulaw and ws.client_state == WebSocketState.CONNECTED:
            out = wire.audio(ulaw)
            for m in out if isinstance(out, list) else [out]:
                await ws.send_text(json.dumps(m))

    async def send_json(e: dict) -> None:
        nonlocal buttons, plays_until
        t = e.get("type")
        if t == "interrupted" and ws.client_state == WebSocketState.CONNECTED:
            plays_until = loop.time()
            await ws.send_text(json.dumps(wire.clear()))  # the caller spoke over the bot
        elif t == "buttons":
            buttons = e.get("buttons") or []
        elif t == "record" and sms_on(ch):
            task = asyncio.create_task(booking_sms(ch, caller, (e.get("record") or {}).get("ref_code"), version.snapshot))
            sms_tasks.add(task)
            task.add_done_callback(sms_tasks.discard)
        elif t == "ended":
            closed.set()

    sess = VoiceSession(org_id=ch.org_id, conversation_id=conv_id, snapshot=version.snapshot, channel="phone",
                        send_json=send_json, send_bytes=send_bytes,
                        confirm_hint="The caller can say yes, or press 1 on the phone keypad to confirm (2 to cancel).",
                        extra_rules=caller_rules(caller, sms_on(ch), ((version.snapshot.get("config") or {}).get("voice") or {}).get("caller_number") or "confirm")
                        + extra)
    try:
        await sess.open()
    except VoiceError as e:
        log.warning("%s call could not start: %s", provider, e.code)
        await ws.close()
        return

    async def client() -> None:
        while not sess.closed:
            try:
                m = json.loads(await ws.receive_text())
            except WebSocketDisconnect:
                await sess.end("disconnected")
                return
            except ValueError:
                continue
            p = wire.parse(m)
            if p is None:
                continue
            if p[0] == "audio":
                await sess.on_audio(inbound.convert(base64.b64decode(p[1])))
            elif p[0] == "dtmf":
                digit = p[1]
                pick = [b for b in buttons if str(b.get("payload", "")).startswith("confirm:")] if digit == "1" else \
                       [b for b in buttons if not str(b.get("payload", "")).startswith("confirm:")] if digit == "2" else []
                if pick:
                    await sess.on_json({"type": "confirm", "payload": pick[0]["payload"]})
            elif p[0] == "stop":
                await sess.end("hangup")
                return

    async def until_closed() -> None:
        await closed.wait()

    tasks = [asyncio.create_task(t) for t in (client(), sess.pump(), sess.run_timer(), until_closed())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                log.error("phone call failed", exc_info=t.exception())
    finally:
        for t in tasks:
            t.cancel()
        await sess.end(sess.ended_reason or "disconnected")
        # Let the last words (the goodbye) finish playing before the line drops; at least 1.5 s, at most 15 s.
        await asyncio.sleep(min(max(plays_until - loop.time() + 0.7, 1.5), 15.0))
        last = wire.finish(sess.ended_reason or "") if wire.finish else None
        if last and ws.client_state == WebSocketState.CONNECTED:
            try:
                await ws.send_text(json.dumps(last))
                await asyncio.sleep(1.0)  # give the provider a moment to act (transfer) before the socket closes
            except Exception:
                pass
        if ws.client_state == WebSocketState.CONNECTED:
            try:
                await ws.close()  # nothing follows the stream in the call script, so the call ends
            except Exception:
                pass
        if sms_tasks:
            await asyncio.wait(sms_tasks, timeout=20)


async def booking_sms(ch: Channel, caller: str, ref: str | None, snapshot: dict) -> None:
    if not ref:
        return
    token = await _secret(ch.org_id, ch.config.get("auth_token_secret"))
    name = (snapshot.get("bot") or {}).get("name") or "Booking"
    body = f"{name}: your booking is confirmed. Reference: {ref}"
    try:
        if (ch.config.get("provider") or "twilio") == "plivo":
            await plivo_api.send_sms(auth_id=ch.config["auth_id"], auth_token=token or "", from_=ch.config["phone_number"], to=caller, body=body)
        else:
            await send_sms(account_sid=ch.config["account_sid"], auth_token=token or "", from_=ch.config["phone_number"], to=caller, body=body)
    except (TwilioError, plivo_api.PlivoError) as e:
        log.warning("booking SMS to %s failed: %s", mask(caller), e)
