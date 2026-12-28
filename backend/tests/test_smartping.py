"""Phone calls through Smartping VoiceStreaming (decision 81): stream key, framing (20 ms), PCM16 or mu-law,
transfer on hand-off, hang up, and the outbound call API. Smartping is simulated; the model is FakeLive."""

import asyncio
import base64
import json
from uuid import UUID

from sqlalchemy import select
from starlette.websockets import WebSocketState

from app.channels.smartping import codec_of, e164, frames, transfer
from app.db import session_scope
from app.llm.live import FakeLive
from app.models import Conversation, Record
from tests.test_phase3_acceptance import next_day
from tests.test_phase5 import add_secret, org_admin
from tests.test_twilio import FakeTwilioWS, _until

DID = "+912269084581"
CALLER = "9876543210"
CUSTOM = {"FirstName": "Jane"}


def test_numbers_codec_and_frames():
    assert e164("+912269084581") == e164("912269084581") == e164("02269084581") == e164("2269084581") == DID
    assert codec_of({"encoding": "audio/mulaw"}) == "mulaw" and codec_of({"encoding": "audio/l16"}) == "pcm16" and codec_of(None) == "mulaw"
    buf = bytearray()
    out = frames(b"\xff" * 350, "mulaw", "S1", buf)
    assert [len(base64.b64decode(m["media"]["payload"])) for m in out] == [160, 160] and len(buf) == 30
    assert len(frames(b"\xff" * 130, "mulaw", "S1", buf)) == 1 and len(buf) == 0
    assert len(frames(b"\x00" * 640, "pcm16", "S1", bytearray())) == 2  # 20 ms of 8 kHz PCM16 = 320 bytes
    q = transfer({"transfer_type": "queue", "transfer_queue_id": "q-1"}, conversation_id="c1")
    assert q == {"event": "transfer", "transfer": {"type": "queue", "queue_id": "q-1", "other_data": {"contact_unique_id": "c1"}}}
    assert transfer({"transfer_type": "external_number", "transfer_number": "+919812345678"}, conversation_id="c1")["transfer"]["number"] == "919812345678"
    assert transfer({"transfer_type": "none"}, conversation_id="c1") is None


class FakeSmartpingWS(FakeTwilioWS):
    def __init__(self, query: dict):
        super().__init__()
        self.query_params = query
        self.accepted = False

    async def accept(self):
        self.accepted = True


def start_msg(encoding="audio/mulaw", custom=None):
    return {"event": "start", "sequenceNumber": "1", "streamSid": "ST1",
            "start": {"callSid": "CALL1", "tracks": ["inbound"], "mediaFormat": {"encoding": encoding, "sampleRate": 8000, "channels": 1},
                      "customParameters": custom or CUSTOM}}


NUMBERS = {"sping": "+912269084581", "spxfer": "+912269084582", "spout": "+912269084583"}


async def _setup(api, client, uniq, name, extra=None):
    org, h = await org_admin(api, uniq, name)
    bot = await api.hospital(h)
    body = {"provider": "smartping", "phone_number": NUMBERS[name], **(extra or {})}
    r = await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json=body)
    assert r.status_code == 200, r.text
    return org, h, bot, r.json()


async def test_smartping_inbound_call_books_and_hangs_up(api, client, uniq, monkeypatch):
    from app.api.public import smartping as sp

    org, h, bot, out = await _setup(api, client, uniq, "sping")
    assert out["provider"] == "smartping" and out["webhook_path"] == "/api/v1/smartping/stream/" and len(out["stream_key"]) >= 30
    assert out["sms_after_booking"] is False and out["account_sid"] is None
    key = out["stream_key"]
    # saving again keeps the key; rotating changes it
    again = (await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json={"provider": "smartping", "phone_number": DID})).json()
    assert again["stream_key"] == key
    # queue transfer needs a queue id
    bad = await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json={"provider": "smartping", "phone_number": DID, "transfer_type": "queue"})
    assert bad.status_code == 422 and "transfer_queue_id" in bad.json()["error"]["fields"]

    fake = FakeLive()

    async def upstream(*a, **k):
        return fake

    monkeypatch.setattr("app.engine.voice.make_upstream", upstream)
    q = {"bot_phone_number": DID.lstrip("+"), "origination_number": CALLER, "call_direction": "inbound", "call_uuid": "CALL1"}

    ws = FakeSmartpingWS(q)
    await sp.media_stream(ws, key="wrong-key-wrong-key-wrong-key")  # unknown key: refused before accept
    assert not ws.accepted and ws.client_state == WebSocketState.DISCONNECTED

    ws = FakeSmartpingWS(q)  # bot not published yet: hang up politely
    ws.put({"event": "connected", "protocol": "Call", "version": "1.0.0"})
    ws.put(start_msg())
    await sp.media_stream(ws, key=key)
    assert ws.events("hangupCall") and ws.client_state == WebSocketState.DISCONNECTED

    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    ws = FakeSmartpingWS(q)
    ws.put({"event": "connected", "protocol": "Call", "version": "1.0.0"})
    ws.put(start_msg())
    call = asyncio.create_task(sp.media_stream(ws, key=key))
    await _until(lambda: ws.events("media"), "greeting audio")
    sizes = {len(base64.b64decode(m["media"]["payload"])) for m in ws.events("media")}
    assert sizes == {160} and ws.events("media")[0]["streamSid"] == "ST1"
    assert "calling from 9876543210" in fake.setup["systemInstruction"]["parts"][0]["text"]
    assert "SMS" not in fake.setup["systemInstruction"]["parts"][0]["text"]

    ws.put({"event": "media", "sequenceNumber": 3, "streamSid": "ST1",
            "media": {"track": "inbound", "chunk": 1, "timestamp": "2026-12-23 10:00:00.0", "payload": base64.b64encode(b"\xff" * 160).decode()}})
    await _until(lambda: fake.audio_frames == 1, "caller audio relayed")

    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Ravi Kumar", "age": 30, "phone": CALLER, "department": "OPD", "appointment_date": day.isoformat()}
    await fake.send({"realtimeInput": {"text": "call book_appointment " + json.dumps(args)}})
    async with session_scope(org_id=UUID(org)) as s:
        cid = (await s.scalar(select(Conversation).where(Conversation.bot_id == UUID(bot["id"]), Conversation.channel == "phone",
                                                         Conversation.state["call_uuid"].astext == "CALL1").order_by(Conversation.started_at.desc()))).id
    for _ in range(250):
        async with session_scope(org_id=UUID(org)) as s:
            if ((await s.get(Conversation, cid)).state or {}).get("pending_action"):
                break
        await asyncio.sleep(0.02)
    await fake.send({"realtimeInput": {"text": "yes"}})  # the caller says yes
    ref = f"OPD-{day:%Y%m%d}-001"
    for _ in range(250):
        async with session_scope(org_id=UUID(org)) as s:
            if await s.scalar(select(Record).where(Record.ref_code == ref)):
                break
        await asyncio.sleep(0.02)
    ws.put({"event": "stop", "sequenceNumber": 9, "streamSid": "ST1", "stop": {"callSid": "CALL1"}})
    await asyncio.wait_for(call, 10)
    async with session_scope(org_id=UUID(org)) as s:
        assert await s.scalar(select(Record).where(Record.ref_code == ref)) is not None
        conv = await s.get(Conversation, cid)
    assert conv.state.get("direction") == "inbound"
    assert not ws.events("hangupCall")  # the caller hung up first: nothing to hang up


async def test_smartping_handoff_transfers_to_queue(api, client, uniq, monkeypatch):
    from app.api.public import smartping as sp

    _, h, bot, out = await _setup(api, client, uniq, "spxfer", {"transfer_type": "queue", "transfer_queue_id": "daf72882-7434"})
    r = await client.patch(f"/api/admin/bots/{bot['id']}", headers=h,
                           json={"config": {"handoff": {"enabled": True, "business_hours": "Mon-Sat 9-5", "contact": "the help desk"}}})
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    fake = FakeLive()

    async def upstream(*a, **k):
        return fake

    monkeypatch.setattr("app.engine.voice.make_upstream", upstream)
    ws = FakeSmartpingWS({"origination_number": CALLER, "call_direction": "inbound"})
    ws.put({"event": "connected"})
    ws.put(start_msg(encoding="audio/l16"))  # linear PCM: frames are 320 bytes
    call = asyncio.create_task(sp.media_stream(ws, key=out["stream_key"]))
    await _until(lambda: ws.events("media"), "greeting audio")
    assert {len(base64.b64decode(m["media"]["payload"])) for m in ws.events("media")} == {320}
    await fake.send({"realtimeInput": {"text": 'call handoff_to_human {"reason": "wants a person"}'}})
    await asyncio.wait_for(call, 10)
    xfer = ws.events("transfer")
    assert xfer and xfer[0]["transfer"]["type"] == "queue" and xfer[0]["transfer"]["queue_id"] == "daf72882-7434"
    assert not ws.events("hangupCall")


async def test_smartping_outbound_call_api(api, client, uniq, monkeypatch):
    from app.api.public import smartping as sp

    _, h, bot, out = await _setup(api, client, uniq, "spout")
    r = await client.post(f"/api/admin/bots/{bot['id']}/channels/phone/call", headers=h, json={"phone_number": CALLER})
    assert r.status_code == 409  # not published
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    r = await client.post(f"/api/admin/bots/{bot['id']}/channels/phone/call", headers=h, json={"phone_number": CALLER})
    assert r.status_code == 422 and "api_base_url" in r.json()["error"]["fields"]

    await add_secret(client, h, "smartping-token", "api_token", "sp-test-token")
    body = {"provider": "smartping", "phone_number": NUMBERS["spout"], "auth_token_secret": "smartping-token",
            "api_base_url": "https://voice.smartping.example", "public_url": "https://bot.example.com"}
    out = (await client.put(f"/api/admin/bots/{bot['id']}/channels/phone", headers=h, json=body)).json()
    sent: list[dict] = []

    async def fake_call(**k):
        sent.append(k)
        return {"status": "queued"}

    monkeypatch.setattr("app.channels.smartping.call_customer", fake_call)
    r = await client.post(f"/api/admin/bots/{bot['id']}/channels/phone/call", headers=h,
                          json={"phone_number": CALLER, "name": "Priya Sharma", "purpose": "to confirm tomorrow's appointment"})
    assert r.status_code == 200, r.text
    k = sent[0]
    assert k["phone_number"] == CALLER and k["did_number"] == NUMBERS["spout"] and k["api_token"] == "sp-test-token"
    assert k["stream_url"] == f"wss://bot.example.com/api/v1/smartping/stream/{out['stream_key']}"
    assert k["custom"] == {"customer_number": "+919876543210", "First_Name": "Priya", "Last_Name": "Sharma", "purpose": "to confirm tomorrow's appointment"}

    # Smartping then opens the stream for the outbound call; the bot greets by name and says why it called
    fake = FakeLive()

    async def upstream(*a, **kw):
        return fake

    monkeypatch.setattr("app.engine.voice.make_upstream", upstream)
    ws = FakeSmartpingWS({"bot_phone_number": DID, "origination_number": DID, "call_direction": "outbound"})
    ws.put({"event": "connected"})
    ws.put(start_msg(custom=k["custom"]))
    call = asyncio.create_task(sp.media_stream(ws, key=out["stream_key"]))
    await _until(lambda: ws.events("media"), "greeting audio")
    system = fake.setup["systemInstruction"]["parts"][0]["text"]
    assert "OUTBOUND call" in system and "Priya Sharma" in system and "confirm tomorrow's appointment" in system
    assert "calling from 9876543210" in system  # the customer's number, not the DID
    ws.put(None)
    await asyncio.wait_for(call, 10)


def test_caller_audio_on_any_track_and_no_echo():
    """Outbound calls can label the customer's voice "outbound": take the first track seen, ignore a later second one."""
    from app.api.public.smartping import _parse

    def media(track):
        return {"event": "media", "media": {"track": track, "payload": "AAA="}}

    lock: dict = {}
    assert _parse(media("outbound"), lock) == ("audio", "AAA=")  # outbound call: customer audio arrives as "outbound"
    assert _parse(media("inbound"), lock) is None  # a later second track (bot echo) is ignored
    assert _parse(media("outbound"), lock) == ("audio", "AAA=")
    lock = {}
    assert _parse(media("inbound"), lock) == ("audio", "AAA=")  # inbound calls unchanged
    assert _parse(media("outbound"), lock) is None
    assert _parse({"event": "media", "media": {"payload": "AAA="}}, {}) == ("audio", "AAA=")  # no label: caller audio
    assert _parse({"event": "stop"}) == ("stop",)


def test_outbound_call_skips_the_inbound_greeting():
    from app.api.public.smartping import outbound_rules
    from app.engine.voice import opening_note

    cfg = {"voice": {"greeting": "Welcome! Are you an existing customer?"}}
    assert "Welcome!" in opening_note(cfg)
    note = opening_note(cfg, outbound="OUTBOUND call" in outbound_rules({"First_Name": "Asha", "purpose": "follow up"}))
    assert "Welcome!" not in note and "OUTBOUND" in note
