"""Real-time voice (decision 72), driven through the offline Gemini Live stand-in (FakeLive).

FakeLive turns `realtimeInput.text` into "speech": an input transcription, then either a tool call
(`call <tool> {json}`) or a spoken echo. That exercises the real relay, tools, confirmation and storage.
"""

import asyncio
import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db import session_scope
from app.engine.voice import VoiceError, VoiceSession, spoken_digits, spoken_yes
from app.llm.live import FakeLive, setup_message
from app.models import Conversation, Message, Record
from app.services import bots as bots_svc
from tests.test_phase3_acceptance import next_day


def test_spoken_yes_and_digits():
    for t in ("Yes.", "Yes, please", "Haan ji, kar do", "okay confirm it", "हाँ", "Theek hai"):
        assert spoken_yes(t), t
    for t in ("No", "yes no wait", "Can you change the date to Monday instead please", "", "Monday"):
        assert not spoken_yes(t), t
    assert spoken_digits("4 8 2 9 1 0") == "482910" and spoken_digits("my code is 4829") == "my code is 4829"


def test_setup_message_shape():
    from app.llm.base import ToolSpec

    m = setup_message(model="gemini-4-live", system="S", tools=[ToolSpec("t", "d", {"type": "object", "properties": {}})], voice_name="Kore")
    s = m["setup"]
    assert s["model"] == "models/gemini-4-live" and s["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert s["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Kore"
    assert s["tools"][0]["functionDeclarations"][0]["name"] == "t" and "inputAudioTranscription" in s and "outputAudioTranscription" in s


class Call:
    def __init__(self, sess: VoiceSession, out: list):
        self.sess, self.out = sess, out

    def events(self, kind: str) -> list[dict]:
        return [e for e in self.out if isinstance(e, dict) and e.get("type") == kind]

    async def wait_turns(self, n: int) -> None:
        for _ in range(200):
            if len(self.events("turn_end")) >= n:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"expected {n} turns, got {self.out[-5:]}")

    async def say(self, text: str, turns: int = 1) -> None:
        before = len(self.events("turn_end"))
        await self.sess.on_json({"type": "text", "text": text})
        await self.wait_turns(before + turns)


async def _open(api, uniq, channel="playground", voice: dict | None = None):
    org, h = await api.org_admin("voice", uniq)
    bot = await api.hospital(h)
    org_id = UUID(org)
    async with session_scope(org_id=org_id) as s:
        b = await bots_svc.get_bot(s, org_id, UUID(bot["id"]))
        snap = await bots_svc.build_snapshot(s, b)
        if voice:
            snap["config"]["voice"] = {**(snap["config"].get("voice") or {}), **voice}
        conv = Conversation(org_id=org_id, bot_id=b.id, bot_version_id=None, channel=channel, state={})
        s.add(conv)
        await s.flush()
        cid = conv.id
    out: list = []

    async def sj(d):
        out.append(d)

    async def sb(b_):
        out.append(b_)

    up = FakeLive()
    sess = VoiceSession(org_id=org_id, conversation_id=cid, snapshot=snap, channel=channel, send_json=sj, send_bytes=sb, upstream=up)
    ready = await sess.open()
    pump = asyncio.create_task(sess.pump())
    call = Call(sess, out)
    await call.wait_turns(1)  # the greeting
    return org_id, cid, sess, call, pump, up, ready


async def test_voice_booking_spoken_yes_tap_and_decline(api, uniq):
    org_id, cid, sess, call, pump, up, ready = await _open(api, uniq)
    try:
        assert ready["type"] == "ready" and ready["max_seconds"] == 300
        assert "VOICE CALL" in up.setup["systemInstruction"]["parts"][0]["text"]
        assert {f["name"] for f in up.setup["tools"][0]["functionDeclarations"]} >= {"book_appointment", "check_appointment_status"}
        assert any(isinstance(e, bytes) for e in call.out)  # spoken audio is relayed as binary frames
        await sess.on_audio(b"\x00\x00" * 1600)
        assert up.audio_frames == 1

        day = next_day({0, 1, 2, 3, 4})  # Mon-Fri: every department used below (incl. Surgery) is open
        args = {"patient_name": "Ravi Kumar", "age": 30, "phone": "9876543210", "department": "OPD", "appointment_date": day.isoformat()}
        await call.say("call book_appointment " + json.dumps(args))
        btn = call.events("buttons")[-1]["buttons"]
        assert btn[0]["payload"].startswith("confirm:pa_")
        async with session_scope(org_id=org_id) as s:
            assert (await s.scalar(select(Record).where(Record.ref_code == f"OPD-{day:%Y%m%d}-001"))) is None  # nothing saved yet

        # The caller says yes: the SERVER hears it in the transcript and saves (echo turn + the note's turn).
        await call.say("Haan ji, kar do", turns=2)
        rec = call.events("record")[-1]["record"]
        assert rec["ref_code"] == f"OPD-{day:%Y%m%d}-001"
        async with session_scope(org_id=org_id) as s:
            assert await s.scalar(select(Record).where(Record.ref_code == rec["ref_code"])) is not None
            msgs = (await s.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.id))).all()
            conv = await s.get(Conversation, cid)
        users = [m.content for m in msgs if m.role == "user"]
        assert "Haan ji, kar do" in users and all(m.meta and m.meta.get("voice") for m in msgs if m.role == "user")
        assert any(m.role == "tool" and m.tool_name == "book_appointment" and m.tool_args["phone"] != "9876543210" for m in msgs)  # PII masked
        assert any(m.role == "assistant" and (m.meta or {}).get("record") for m in msgs) and conv.outcome == "booked"
        assert call.events("debug") and "pending_action" not in conv.state

        # A tap on Confirm works too.
        args2 = {**args, "patient_name": "Sita Devi", "phone": "9876500000", "department": "PAED"}
        await call.say("call book_appointment " + json.dumps(args2))
        pid = call.events("buttons")[-1]["buttons"][0]["payload"]
        before = len(call.events("turn_end"))
        await sess.on_json({"type": "confirm", "payload": pid})
        await call.wait_turns(before + 1)
        assert call.events("record")[-1]["record"]["ref_code"].startswith("PAED-")

        # "No" discards it; nothing is saved.
        args3 = {**args, "patient_name": "Mohan Lal", "phone": "9876511111", "department": "SURG"}
        await call.say("call book_appointment " + json.dumps(args3))
        await call.say("nahi", turns=2)
        async with session_scope(org_id=org_id) as s:
            conv = await s.get(Conversation, cid)
            assert "pending_action" not in conv.state
            assert await s.scalar(select(Record).where(Record.data["patient_name"].astext == "Mohan Lal")) is None

        # A yes with nothing pending saves nothing and is just an answer.
        n = len(call.events("record"))
        await call.say("yes")
        assert len(call.events("record")) == n
    finally:
        await sess.end("stopped")
        pump.cancel()
    assert call.events("ended")[-1]["reason"] == "stopped"


async def test_voice_refuses_human_mode_and_budget(api, uniq):
    org_id, cid, sess, call, pump, up, _ = await _open(api, uniq, channel="widget")
    await sess.end("stopped")
    pump.cancel()
    async with session_scope(org_id=org_id) as s:
        conv = await s.get(Conversation, cid)
        conv.mode = "human"
    again = VoiceSession(org_id=org_id, conversation_id=cid, snapshot=sess.snapshot, channel="widget",
                         send_json=call.sess.send_json, send_bytes=call.sess.send_bytes, upstream=FakeLive())
    with pytest.raises(VoiceError) as e:
        await again.open()
    assert e.value.code == "human_mode"


async def test_voice_settings_and_public_config(api, client, uniq):
    _, h = await api.org_admin("vcfg", uniq)
    bot = await api.hospital(h)
    r = await client.get(f"/api/admin/bots/{bot['id']}", headers=h)
    cfg = r.json()["draft_config"] if "draft_config" in r.json() else r.json()["config"]
    assert cfg["voice"] == {"enabled": False, "model": "gemini-4-live", "voice_name": None, "max_minutes": 5, "api_key_secret": None,
                            "greeting": None, "end_call": False, "caller_number": "confirm", "silence_seconds": None}
    bad = await client.patch(f"/api/admin/bots/{bot['id']}", headers=h, json={"config": {**cfg, "voice": {**cfg["voice"], "max_minutes": 60}}})
    assert bad.status_code == 422


async def test_voice_end_call_greeting_and_caller_number(api, uniq):
    """voice.greeting is the first line, end_call lets the bot hang up after its goodbye (decision 86)."""
    from app.api.public.twilio import caller_rules
    from app.engine.voice import opening_note

    org_id, cid, sess, call, pump, up, _ = await _open(
        api, uniq, channel="phone", voice={"greeting": "Welcome to the clinic. Booking or a question?", "end_call": True})
    try:
        names = {f["name"] for f in up.setup["tools"][0]["functionDeclarations"]}
        assert "end_call" in names
        assert opening_note(sess.cfg).endswith("Welcome to the clinic. Booking or a question?")
        assert "Greet the caller in one short sentence" in opening_note({"voice": {}})
        # A summary waiting for a yes blocks the hang-up.
        day = next_day({0, 1, 2, 3, 4})
        args = {"patient_name": "Ravi Kumar", "age": 30, "phone": "9876543210", "department": "OPD", "appointment_date": day.isoformat()}
        await call.say("call book_appointment " + json.dumps(args))
        await call.say('call end_call {"reason": "done"}')
        assert not sess.closed and "end_call: refused" in json.dumps(call.out[-12:], default=str)
        await call.say("nahi", turns=2)  # cancel it; now the bot may hang up
        await call.say('call end_call {"reason": "done"}')
        for _ in range(100):
            if call.events("ended"):
                break
            await asyncio.sleep(0.02)
        assert call.events("ended")[-1]["reason"] == "completed" and sess.closed
    finally:
        await sess.end("stopped")
        pump.cancel()

    # Off by default: no end_call tool, and the usual short greeting.
    _, _, sess2, _, pump2, up2, _ = await _open(api, uniq, channel="phone")
    try:
        assert "end_call" not in {f["name"] for f in up2.setup["tools"][0]["functionDeclarations"]}
    finally:
        await sess2.end("stopped")
        pump2.cancel()

    ask = caller_rules("+919876543210", sms=False)
    use = caller_rules("+919876543210", sms=False, mode="use")
    assert "Shall I use the number" in ask and "Shall I use the number" not in use
    assert "without asking" in use and "9876543210" in use


async def test_voice_silent_caller_is_asked_again_then_the_call_ends(api, uniq):
    """voice.silence_seconds: one silence gets the question again, a second in a row ends the call."""
    org_id, cid, sess, call, pump, up, _ = await _open(api, uniq, channel="phone", voice={"end_call": True, "silence_seconds": 0.3})
    timer = asyncio.create_task(sess.run_timer())
    try:
        await call.wait_turns(2)  # silence after the greeting: asked again
        assert "Ask your last question again" in json.dumps(call.events("transcript"))
        await call.say("hello")  # speaking resets the count
        assert sess.silences == 0 and not sess.closed
        for _ in range(200):
            if call.events("ended"):
                break
            await asyncio.sleep(0.02)
        ended = call.events("ended")
        assert ended and ended[-1]["reason"] == "completed" and sess.closed  # two more silences: goodbye, then hang up
        assert "has not answered twice" in json.dumps(call.events("transcript"))
    finally:
        timer.cancel()
        await sess.end("stopped")
        pump.cancel()


async def test_voice_silence_needs_end_call(api, uniq):
    """Without end_call the bot never hangs up on its own, so silence_seconds does nothing."""
    _, _, sess, call, pump, _, _ = await _open(api, uniq, channel="phone", voice={"silence_seconds": 0.3})
    timer = asyncio.create_task(sess.run_timer())
    try:
        await asyncio.sleep(1.5)
        assert len(call.events("turn_end")) == 1 and not sess.closed
    finally:
        timer.cancel()
        await sess.end("stopped")
        pump.cancel()
