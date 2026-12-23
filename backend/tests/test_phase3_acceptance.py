"""Phase 3 'Done when' (design §15):
- the full hospital sample conversation (§13) works in the playground
- 50 parallel booking requests for a 20-capacity day create exactly 20 records with unique tokens
- an invalid phone is re-asked
"""

import asyncio
from datetime import date, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.db import session_scope
from app.models import Record
from tests.conftest import drain_jobs
from tests.pdfgen import brochure_pdf
from tests.scripted import ScriptedProvider, server_update


def next_day(weekdays: set[int], start_offset: int = 1) -> date:
    from datetime import datetime

    d = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=start_offset)
    while d.weekday() not in weekdays:
        d += timedelta(days=1)
    return d


@pytest.fixture
def scripted(monkeypatch):
    holder = {}

    def install(plan):
        prov = ScriptedProvider(plan)

        async def fake_chat_provider(s, org_id, cfg):
            return prov

        monkeypatch.setattr("app.engine.orchestrator.chat_provider", fake_chat_provider)
        holder["p"] = prov
        return prov

    return install


async def test_hospital_sample_conversation(api, client, uniq, scripted):
    _, h = await api.org_admin("p3conv", uniq)
    bot = await api.hospital(h)
    await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")
    await drain_jobs()
    visit = next_day({0, 1, 2, 3, 4, 5})  # OPD runs Mon-Sat
    token_prefix = f"OPD-{visit:%Y%m%d}-"

    def plan(text: str, system: str):
        t = text.lower()
        if t == "what services do you provide?":
            return ("list_department", {})
        if "operation" in t:
            return ("search_knowledge", {"query": "surgery operation process admission"})
        if "book" in t:
            return ("book_appointment", {"department": "OPD", "appointment_date": visit.isoformat()})
        if t.startswith("ravi"):
            return ("book_appointment", {"patient_name": "Ravi Kumar", "age": 34, "gender": "male"})
        if t.replace(" ", "").isdigit():
            return ("book_appointment", {"phone": t})
        if t.startswith("status"):
            _, code, phone = text.split()
            return ("check_appointment_status", {"ref_code": code, "phone": phone})
        if t.startswith("cancel"):
            _, code, phone = text.split()
            return ("cancel_appointment", {"ref_code": code, "phone": phone})
        if "medicine" in t:
            return "I can't give medical advice. Please consult the OPD doctor; for emergencies call 108."
        return server_update(system) or "Okay."

    scripted(plan)

    # 1. Services -> list_department
    r = await api.chat(h, bot["id"], "what services do you provide?")
    cid = r["session"]["conversation_id"]
    assert r["debug"]["tool_calls"][0]["name"] == "list_department"
    assert "General Medicine" in r["message"]["text"] and "Cardiology" in r["message"]["text"]

    # 2. Hinglish knowledge question -> search_knowledge with a citation
    r = await api.chat(h, bot["id"], "operation ke liye kya process hai?", cid)
    assert r["debug"]["tool_calls"][0]["name"] == "search_knowledge"
    assert r["message"]["citations"], r["message"]

    # 3. Booking starts with partial details -> incomplete, asks for name + age
    r = await api.chat(h, bot["id"], "kal OPD appointment book kar do", cid)
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "incomplete"
    assert {m["key"] for m in res["missing"]} == {"patient_name", "age", "phone"}
    assert "Patient's full name?" in r["message"]["text"]

    # 4. Name, age, gender -> only the phone is still missing (nothing is asked twice)
    r = await api.chat(h, bot["id"], "Ravi Kumar, 34, male", cid)
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "incomplete" and [m["key"] for m in res["missing"]] == ["phone"]

    # 5. Invalid phone is re-asked
    r = await api.chat(h, bot["id"], "12345", cid)
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "incomplete" and res["invalid"][0]["key"] == "phone"
    assert "10-digit mobile number" in r["message"]["text"]

    # 6. Valid phone -> needs_confirmation with a masked summary and Confirm/Edit buttons
    r = await api.chat(h, bot["id"], "9876543221", cid)
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "needs_confirmation"
    assert "General Medicine" in res["summary"] and "Ravi Kumar" in res["summary"] and "98xxxxxx21" in res["summary"]
    assert "9876543221" not in res["summary"]
    buttons = r["message"]["buttons"]
    assert [b["label"] for b in buttons] == ["Confirm", "Edit"]
    confirm = buttons[0]["payload"]
    async with session_scope(bypass=True) as s:
        assert await s.scalar(select(func.count()).select_from(Record).where(Record.bot_id == UUID(bot["id"]), Record.created_via == "bot")) == 0

    # 7. Confirm -> executed by the server, token returned
    r = await api.chat(h, bot["id"], "Confirm", cid, payload=confirm)
    assert r["debug"]["confirmation"] == "executed"
    token = r["message"]["record"]["ref_code"]
    assert token == token_prefix + "001"
    assert token in r["message"]["text"] and "Reporting time 09:00" in r["message"]["text"]
    assert r["message"]["buttons"] == []

    # 8. Double tap on Confirm: same answer, still one booking
    r = await api.chat(h, bot["id"], "Confirm", cid, payload=confirm)
    assert r["debug"]["confirmation"] == "replayed"
    async with session_scope(bypass=True) as s:
        rows = (await s.scalars(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.created_via == "bot"))).all()
    assert len(rows) == 1 and rows[0].ref_code == token and rows[0].status == "Booked"
    assert rows[0].data["phone"] == "9876543221" and rows[0].data["age"] == 34 and rows[0].data["gender"] == "Male"

    # 9. No medical advice
    r = await api.chat(h, bot["id"], "can you tell me which medicine for fever?", cid)
    assert "108" in r["message"]["text"]

    # 10. Status check needs token + the right phone
    r = await api.chat(h, bot["id"], f"status {token} 9000000000", cid)
    assert r["debug"]["tool_calls"][0]["result"]["status"] == "not_found"
    r = await api.chat(h, bot["id"], f"status {token} 9876543221", cid)
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "found" and res["record"]["status"] == "Booked"
    assert "phone" not in res["record"]  # PII is never read back

    # 11. Cancel -> confirmation -> "haan" -> Cancelled
    r = await api.chat(h, bot["id"], f"cancel {token} 9876543221", cid)
    assert r["debug"]["tool_calls"][0]["result"]["status"] == "needs_confirmation"
    r = await api.chat(h, bot["id"], "haan", cid)
    assert r["debug"]["confirmation"] == "executed"
    assert f"{token} is cancelled" in r["message"]["text"]
    async with session_scope(bypass=True) as s:
        rec = await s.scalar(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.ref_code == token))
    assert rec.status == "Cancelled" and rec.data["status"] == "Cancelled"


async def test_fifty_parallel_bookings_for_twenty_slots(api, client, uniq):
    _, h = await api.org_admin("p3load", uniq)
    bot = await api.hospital(h)
    actions = (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json()
    book = next(a for a in actions if a["name"] == "book_appointment")
    day = next_day({0, 2, 4})  # Cardiology: Mon/Wed/Fri, daily_capacity 20

    async def one(i: int):
        args = {"patient_name": f"Patient {i}", "age": 30, "phone": f"9{i:09d}", "department": "Cardiology", "appointment_date": day.isoformat()}
        r = await client.post(f"/api/admin/actions/{book['id']}/test", headers=h, json={"args": args, "dry_run": False})
        assert r.status_code == 200, r.text
        return r.json()

    results = await asyncio.gather(*(one(i) for i in range(50)))
    ok = [r for r in results if r["status"] == "success"]
    full = [r for r in results if r["status"] == "failed"]
    assert len(ok) == 20 and len(full) == 30
    assert all(r["code"] == "full" for r in full)
    tokens = sorted(r["ref_code"] for r in ok)
    assert tokens == [f"CARD-{day:%Y%m%d}-{n:03d}" for n in range(1, 21)]
    async with session_scope(bypass=True) as s:
        n = await s.scalar(select(func.count()).select_from(Record).where(Record.bot_id == UUID(bot["id"]), Record.data["appointment_date"].astext == day.isoformat()))
        from sqlalchemy import text as sql

        value = (await s.execute(sql("SELECT value FROM sequences WHERE bot_id = :b"), {"b": UUID(bot["id"])})).scalar_one()
    assert n == 20 and value == 20


async def test_invalid_phone_is_reasked(api, client, uniq, scripted):
    _, h = await api.org_admin("p3phone", uniq)
    bot = await api.hospital(h)
    visit = next_day({0, 1, 2, 3, 4, 5})
    scripted(lambda text, system: ("book_appointment", {"patient_name": "Asha Devi", "age": 50, "department": "OPD",
                                                         "appointment_date": visit.isoformat(), "phone": text}))
    r = await api.chat(h, bot["id"], "+91 12345 67890")
    res = r["debug"]["tool_calls"][0]["result"]
    assert res["status"] == "incomplete" and [i["key"] for i in res["invalid"]] == ["phone"]
    assert res["invalid"][0]["ask"] == "Your 10-digit mobile number?"
    assert r["message"]["buttons"] == []
    r = await api.chat(h, bot["id"], "98765 43210", r["session"]["conversation_id"])
    assert r["debug"]["tool_calls"][0]["result"]["status"] == "needs_confirmation"
