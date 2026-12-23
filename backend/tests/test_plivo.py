"""Phone calls through Plivo Audio Streaming (decision 78): V3 signature, Plivo XML, the stream relay,
keypad confirmation and the booking SMS. Plivo is simulated; the model is FakeLive."""

import asyncio
import base64
import hashlib
import hmac
import json
import re
from urllib.parse import unquote
from uuid import UUID

from sqlalchemy import select
from starlette.websockets import WebSocketState

from app.channels.plivo import e164, signature_ok
from app.db import session_scope
from app.llm.live import FakeLive
from app.models import Conversation, Record
from tests.test_phase3_acceptance import next_day
from tests.test_phase5 import add_secret, org_admin
from tests.test_twilio import FakeTwilioWS, _until

AUTH_ID = "MA" + "A1B2C3D4E5F6G7H8I9"
NUMBER = "+14155550199"
CALLER = "+919876543210"
TOKEN = "plivo-test-auth-token"
URL = "http://test/api/v1/webhooks/plivo/voice"
NONCE = "12345678901234567890"


def sign(params: dict, url: str = URL, token: str = TOKEN, nonce: str = NONCE) -> str:
    data = url + "".join(k + params[k] for k in sorted(params)) + "." + nonce
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha256).digest()).decode()


def test_signature_v3_and_numbers():
    params = {"CallUUID": "abc", "From": "919876543210", "To": "14155550199"}
    good = sign(params)
    assert signature_ok(TOKEN, URL, params, NONCE, good)
    assert signature_ok(TOKEN, URL, params, NONCE, f"old-token-signature, {good}")  # several active tokens
    assert not signature_ok(TOKEN, URL, params, "other-nonce", good)
    assert not signature_ok(TOKEN, URL, {**params, "To": "1"}, NONCE, good)
    assert not signature_ok(TOKEN, URL, params, None, good)
    assert e164("919876543210") == "+919876543210" and e164("+1 415 555 0199") == "+14155550199"


class FakePlivoWS(FakeTwilioWS):
    def __init__(self, token: str):
        super().__init__()
        self.query_params = {"t": token}
        self.accepted = False

    async def accept(self):
        self.accepted = True


async def test_plivo_call_books_with_keypad_and_sends_sms(api, client, uniq, monkeypatch):
    from app.api.public import plivo as pl

    org, h = await org_admin(api, uniq, "plivo")
    bot = await api.hospital(h)
    await add_secret(client, h, "plivo-token", "api_token", TOKEN)
    body = {"provider": "plivo", "auth_token_secret": "plivo-token", "phone_number": NUMBER}
    r = await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json=body)
    assert r.status_code == 422 and "auth_id" in r.json()["error"]["fields"]
    r = await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json={**body, "auth_id": AUTH_ID})
    assert r.status_code == 200
    out = r.json()
    assert out["provider"] == "plivo" and out["auth_id"] == AUTH_ID and out["account_sid"] is None
    assert out["webhook_path"] == "/api/v1/webhooks/plivo/voice"
    assert (await client.get(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h)).json()["provider"] == "plivo"

    form = {"CallUUID": "c0ffee00-0000-4000-8000-000000000001", "From": CALLER.lstrip("+"), "To": NUMBER.lstrip("+"),
            "Direction": "inbound", "CallStatus": "ringing"}
    signed = {"X-Plivo-Signature-V3": sign(form), "X-Plivo-Signature-V3-Nonce": NONCE}
    # the Twilio webhook does not answer for a Plivo number
    tw = await client.post("/api/v1/webhooks/twilio/voice", data={"To": NUMBER, "From": CALLER}, headers={"X-Twilio-Signature": "x"})
    assert "<Hangup/>" in tw.text
    # not published yet: a polite message and hang up
    r = await client.post("/api/v1/webhooks/plivo/voice", data=form, headers=signed)
    assert r.status_code == 200 and "<Hangup/>" in r.text and "<Speak" in r.text
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    forged = {"X-Plivo-Signature-V3": "forged", "X-Plivo-Signature-V3-Nonce": NONCE}
    assert (await client.post("/api/v1/webhooks/plivo/voice", data=form, headers=forged)).status_code == 403
    r = await client.post("/api/v1/webhooks/plivo/voice", data=form, headers=signed)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert 'bidirectional="true"' in r.text and 'contentType="audio/x-mulaw;rate=8000"' in r.text
    m = re.search(r">(ws://test/api/v1/plivo/stream\?t=[^<]+)</Stream>", r.text)
    assert m
    token = unquote(m.group(1).split("?t=")[1])

    fake = FakeLive()

    async def upstream(*a, **k):
        return fake

    sms: list[dict] = []

    async def fake_sms(**k):
        sms.append(k)
        return "uuid"

    monkeypatch.setattr("app.engine.voice.make_upstream", upstream)
    monkeypatch.setattr("app.channels.plivo.send_sms", fake_sms)

    ws = FakePlivoWS("forged")
    await pl.media_stream(ws)  # a stream without our call token is refused before it is accepted
    assert not ws.accepted and ws.client_state == WebSocketState.DISCONNECTED

    ws = FakePlivoWS(token)
    ws.put({"event": "start", "sequenceNumber": 1,
            "start": {"callId": form["CallUUID"], "streamId": "S1", "tracks": ["inbound"],
                      "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000}}})
    call = asyncio.create_task(pl.media_stream(ws))
    await _until(lambda: ws.events("playAudio"), "greeting audio")
    first = ws.events("playAudio")[0]["media"]
    assert first["contentType"] == "audio/x-mulaw" and first["sampleRate"] == 8000 and len(base64.b64decode(first["payload"])) == 800
    assert "calling from 9876543210" in fake.setup["systemInstruction"]["parts"][0]["text"]

    ws.put({"event": "media", "streamId": "S1", "media": {"track": "inbound", "chunk": 1, "payload": base64.b64encode(b"\xff" * 160).decode()}})
    await _until(lambda: fake.audio_frames == 1, "caller audio relayed")

    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Ravi Kumar", "age": 30, "phone": "9876543210", "department": "OPD", "appointment_date": day.isoformat()}
    await fake.send({"realtimeInput": {"text": "call book_appointment " + json.dumps(args)}})
    async with session_scope(org_id=UUID(org)) as s:
        cid = (await s.scalar(select(Conversation).where(Conversation.bot_id == UUID(bot["id"]), Conversation.channel == "phone"))).id
    for _ in range(250):
        async with session_scope(org_id=UUID(org)) as s:
            if ((await s.get(Conversation, cid)).state or {}).get("pending_action"):
                break
        await asyncio.sleep(0.02)
    ws.put({"event": "dtmf", "streamId": "S1", "dtmf": {"track": "inbound", "digit": "1"}})  # keypad 1 = confirm
    await _until(lambda: sms, "booking SMS")
    ref = f"OPD-{day:%Y%m%d}-001"
    assert sms[0]["to"] == CALLER and sms[0]["from_"] == NUMBER and sms[0]["auth_id"] == AUTH_ID and ref in sms[0]["body"]

    ws.put(None)  # Plivo closes the socket when the caller hangs up
    await asyncio.wait_for(call, 10)
    async with session_scope(org_id=UUID(org)) as s:
        assert await s.scalar(select(Record).where(Record.ref_code == ref)) is not None
        conv = await s.get(Conversation, cid)
    assert conv.state.get("call_uuid") == form["CallUUID"] and conv.outcome == "booked"
