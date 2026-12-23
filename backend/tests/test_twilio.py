"""Phone calls through Twilio (decision 74): signature, TwiML, the media stream relay, keypad
confirmation, caller number and the booking SMS. Twilio is simulated; the model is FakeLive."""

import asyncio
import base64
import json
import re
from uuid import UUID

from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.channels.twilio import Inbound, Outbound, local_number, signature_ok
from app.db import session_scope
from app.llm.live import FakeLive
from app.models import Contact, Conversation, Record
from tests.test_phase3_acceptance import next_day
from tests.test_phase5 import add_secret, org_admin

SID = "AC" + "0" * 32
NUMBER = "+14155550123"
CALLER = "+919876543210"
TOKEN = "twilio-test-auth-token"
URL = "http://test/api/v1/webhooks/twilio/voice"


def sign(params: dict, url: str = URL, token: str = TOKEN) -> str:
    import base64 as b64
    import hashlib
    import hmac

    data = url + "".join(k + params[k] for k in sorted(params))
    return b64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def test_signature_matches_twilio_docs_example():
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234", "From": "+12349013030", "To": "+18005551212"}
    assert signature_ok("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", params, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=")
    assert not signature_ok("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", params, "bad")


def test_audio_conversion_and_numbers():
    pcm16 = Inbound().convert(b"\xff" * 160)  # 20 ms of mu-law silence at 8 kHz
    assert len(pcm16) == 640 and set(pcm16) == {0}  # -> 20 ms of 16 kHz PCM16
    out = Outbound()
    assert len(out.convert(b"\x00\x00" * 241)) == 80 and len(out.convert(b"\x00\x00" * 2)) == 1  # leftovers carry over
    assert local_number("+919876543210") == "9876543210" and local_number("+14155550123") == "14155550123"


class FakeTwilioWS:
    """Plays Twilio's side of a Media Stream WebSocket."""

    def __init__(self):
        self.inq: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.client_state = WebSocketState.CONNECTED

    async def accept(self):
        pass

    async def receive_text(self) -> str:
        m = await self.inq.get()
        if m is None:
            raise WebSocketDisconnect(1000)
        return json.dumps(m)

    async def send_text(self, t: str):
        self.sent.append(json.loads(t))

    async def close(self, code: int = 1000):
        self.client_state = WebSocketState.DISCONNECTED

    def put(self, m):
        self.inq.put_nowait(m)

    def events(self, kind):
        return [m for m in self.sent if m.get("event") == kind]


async def _until(cond, what):
    for _ in range(250):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


async def test_phone_call_books_with_keypad_and_sends_sms(api, client, uniq, monkeypatch):
    from app.api.public import twilio as tw

    org, h = await org_admin(api, uniq, "phone")
    bot = await api.hospital(h)
    await add_secret(client, h, "twilio-token", "api_token", TOKEN)
    body = {"account_sid": SID, "auth_token_secret": "twilio-token", "phone_number": NUMBER}
    assert (await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json={**body, "auth_token_secret": "nope"})).status_code == 422
    r = await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json=body)
    assert r.status_code == 200 and r.json()["webhook_path"] == "/api/v1/webhooks/twilio/voice" and r.json()["sms_after_booking"]
    # the same number cannot ring a second bot
    _, h2 = await org_admin(api, uniq, "phone2")
    bot2 = await api.hospital(h2)
    await add_secret(client, h2, "twilio-token", "api_token", TOKEN)
    assert (await client.put(f"/api/admin/bots/{bot2['id']}/channels/phone", headers=h2, json=body)).status_code == 409

    form = {"AccountSid": SID, "CallSid": "CA" + "1" * 32, "From": CALLER, "To": NUMBER, "CallStatus": "ringing"}
    # not published yet: a polite message and hang up
    r = await client.post("/api/v1/webhooks/twilio/voice", data=form, headers={"X-Twilio-Signature": sign(form)})
    assert r.status_code == 200 and "<Hangup/>" in r.text
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    assert (await client.post("/api/v1/webhooks/twilio/voice", data=form, headers={"X-Twilio-Signature": "forged"})).status_code == 403
    r = await client.post("/api/v1/webhooks/twilio/voice", data=form, headers={"X-Twilio-Signature": sign(form)})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml")
    assert '<Stream url="ws://test/api/v1/twilio/stream">' in r.text
    token = re.search(r'name="token" value="([^"]+)"', r.text).group(1)

    fake = FakeLive()

    async def upstream(*a, **k):
        return fake

    sms: list[dict] = []

    async def fake_sms(**k):
        sms.append(k)
        return "SM1"

    monkeypatch.setattr("app.engine.voice.make_upstream", upstream)
    monkeypatch.setattr(tw, "send_sms", fake_sms)

    ws = FakeTwilioWS()
    ws.put({"event": "connected"})
    ws.put({"event": "start", "streamSid": "MZ1", "start": {"streamSid": "MZ1", "customParameters": {"token": "forged"}}})
    await tw.media_stream(ws)  # a stream without our call token is refused
    assert ws.client_state == WebSocketState.DISCONNECTED and not ws.sent

    ws = FakeTwilioWS()
    ws.put({"event": "connected"})
    ws.put({"event": "start", "streamSid": "MZ1", "start": {"streamSid": "MZ1", "customParameters": {"token": token}}})
    call = asyncio.create_task(tw.media_stream(ws))
    await _until(lambda: ws.events("media"), "greeting audio")
    assert ws.events("media")[0]["streamSid"] == "MZ1" and len(base64.b64decode(ws.events("media")[0]["media"]["payload"])) == 800
    system = fake.setup["systemInstruction"]["parts"][0]["text"]
    assert "calling from 9876543210" in system and "ending 3210" in system and "press 1" in system and "SMS" in system

    ws.put({"event": "media", "media": {"track": "inbound", "payload": base64.b64encode(b"\xff" * 160).decode()}})
    await _until(lambda: fake.audio_frames == 1, "caller audio relayed")

    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Ravi Kumar", "age": 30, "phone": "9876543210", "department": "OPD", "appointment_date": day.isoformat()}
    await fake.send({"realtimeInput": {"text": "call book_appointment " + json.dumps(args)}})  # the caller "speaks"
    async with session_scope(org_id=UUID(org)) as s:
        conv = await s.scalar(select(Conversation).where(Conversation.bot_id == UUID(bot["id"]), Conversation.channel == "phone"))
        cid = conv.id
    for _ in range(250):
        async with session_scope(org_id=UUID(org)) as s:
            if ((await s.get(Conversation, cid)).state or {}).get("pending_action"):
                break
        await asyncio.sleep(0.02)
    ws.put({"event": "dtmf", "dtmf": {"digit": "1", "track": "inbound_track"}})  # keypad 1 = confirm
    await _until(lambda: sms, "booking SMS")
    ref = f"OPD-{day:%Y%m%d}-001"
    assert sms[0]["to"] == CALLER and sms[0]["from_"] == NUMBER and ref in sms[0]["body"] and sms[0]["account_sid"] == SID

    ws.put({"event": "stop"})
    await asyncio.wait_for(call, 10)
    async with session_scope(org_id=UUID(org)) as s:
        assert await s.scalar(select(Record).where(Record.ref_code == ref)) is not None
        conv = await s.get(Conversation, cid)
        contact = await s.get(Contact, conv.contact_id)
    assert contact.phone == CALLER and conv.state.get("call_sid") == form["CallSid"] and conv.outcome == "booked"
    assert ws.client_state == WebSocketState.DISCONNECTED
