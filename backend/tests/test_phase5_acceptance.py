"""Phase 5 'Done when' (design §15):
- an operator takes over a live chat and replies
- analytics shows bookings/day
- a bot created from the school template works without code changes
"""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import session_scope
from app.models import Conversation, Entity, Record
from tests.conftest import FAKE_CONFIG, parse_sse
from tests.test_phase3_acceptance import next_day, scripted  # noqa: F401 (fixture)

SITE = "https://site.example"
HANDOFF = {"handoff": {"enabled": True, "business_hours": "Mon-Sat 9-5", "contact": "the help desk"}}


async def live_bot(api, client, h, template="hospital", slug="help-desk", config=None):
    r = await client.post(f"/api/admin/bots/from-template/{template}", headers=h,
                          json={"slug": slug, "config": {**FAKE_CONFIG, **(config or {})}, "sample_data": True})
    assert r.status_code == 201, r.text
    bot = r.json()
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    k = (await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"allowed_origins": [SITE]})).json()
    return bot, k["key"]


class Visitor:
    def __init__(self, client, bot, key, visitor_id):
        self.c, self.base, self.key, self.vid = client, f"/api/v1/bots/{bot['slug']}", key, visitor_id

    def headers(self, **extra):
        return {"X-Bot-Key": self.key, "Origin": SITE, **extra}

    async def start(self):
        r = await self.c.post(f"{self.base}/sessions", headers=self.headers(), json={"visitor_id": self.vid})
        assert r.status_code == 200, r.text
        self.session = r.json()
        return self.session

    async def say(self, text, payload=None):
        r = await self.c.post(f"{self.base}/messages", headers=self.headers(Accept="text/event-stream"),
                              json={"session_token": self.session["session_token"], "text": text, **({"payload": payload} if payload else {})})
        assert r.status_code == 200, r.text
        return parse_sse(r.text)["message"]

    async def history(self):
        r = await self.c.get(f"{self.base}/sessions/{self.session['conversation_id']}/messages",
                             headers=self.headers(**{"X-Session-Token": self.session["session_token"]}))
        assert r.status_code == 200, r.text
        return r.json()

    async def events(self, after=0, wait=3):
        r = await self.c.get(f"{self.base}/sessions/{self.session['conversation_id']}/events?after={after}&wait={wait}",
                             headers=self.headers(**{"X-Session-Token": self.session["session_token"]}))
        assert r.status_code == 200, r.text
        return parse_sse(r.text)["events"]


async def test_operator_takes_over_live_chat_and_replies(api, client, uniq, scripted):  # noqa: F811
    org, h = await api.org_admin("p5op", uniq)
    bot, key = await live_bot(api, client, h, config=HANDOFF)
    op_email = f"{uniq('op')}@p5op.test"
    await api.add_member(org, op_email, "operator")
    op = {**(await api.token(op_email, "Passw0rd!x")), "X-Org-Id": org}

    def plan(text, system):
        if "person" in text.lower():
            return ("handoff_to_human", {"reason": "wants to talk to staff about a bill"})
        return "Happy to help."

    prov = scripted(plan)
    v = Visitor(client, bot, key, "visitor-p5-op-0001")
    await v.start()
    assert (await v.say("hello there"))["text"] == "Happy to help."

    # The bot hands over: the chat is now waiting for a person.
    m = await v.say("I want to talk to a person please")
    assert m["mode"] == "human" and "staff member" in m["text"]
    cid = v.session["conversation_id"]
    inbox = (await client.get("/api/admin/conversations?mode=human", headers=op)).json()
    item = next(i for i in inbox["items"] if i["id"] == cid)
    assert item["handoff_reason"].startswith("wants to talk") and item["outcome"] == "handoff"

    # While nobody has taken over, the visitor's message is stored and the bot stays silent.
    calls = prov.calls
    assert (await v.say("hello? anyone there"))["mode"] == "human"
    assert prov.calls == calls
    assert (await client.get("/api/admin/conversations/waiting", headers=op)).json()["waiting"] >= 1

    # Operator takes over and replies; the visitor's live stream receives both, in order.
    stream = asyncio.create_task(v.events(after=0, wait=3))
    admin_stream = asyncio.create_task(client.get("/api/admin/handoff/stream?wait=3", headers=op))
    await asyncio.sleep(0.5)
    d = (await client.post(f"/api/admin/conversations/{cid}/takeover", headers=op)).json()
    assert d["mode"] == "human" and d["assigned_name"] and [x["role"] for x in d["messages"]][-1] == "system"
    r = await client.post(f"/api/admin/conversations/{cid}/messages", headers=op, json={"text": "Hi, I'm Neha from billing. How can I help?"})
    assert r.status_code == 201 and r.json()["role"] == "operator" and r.json()["author"]
    events = await stream
    texts = [data.get("text") for ev, data in events if ev == "message"]
    assert any("joined the chat" in (t or "") for t in texts) and texts[-1].startswith("Hi, I'm Neha")
    assert ("mode", {"mode": "human"}) in events
    admin_events = parse_sse((await admin_stream).text)["events"]
    kinds = [ev for ev, data in admin_events if data.get("conversation_id") == cid]
    assert "mode" in kinds and "message" in kinds

    # The visitor's history shows the operator's reply; the bot still stays silent.
    hist = await v.history()
    assert hist["mode"] == "human" and hist["messages"][-1]["role"] == "operator"
    assert (await v.say("my bill number is 4471"))["mode"] == "human" and prov.calls == calls

    # Only the assigned operator (or an org admin) may reply; others take over first.
    other_email = f"{uniq('op2')}@p5op.test"
    await api.add_member(org, other_email, "operator")
    op2 = {**(await api.token(other_email, "Passw0rd!x")), "X-Org-Id": org}
    assert (await client.post(f"/api/admin/conversations/{cid}/messages", headers=op2, json={"text": "me too"})).status_code == 409

    # Transcript for the operator includes everything, in order.
    full = (await client.get(f"/api/admin/conversations/{cid}", headers=op)).json()
    roles = [x["role"] for x in full["messages"]]
    assert roles.count("operator") == 1 and roles.count("system") == 1 and "tool" in roles

    # Release: the bot answers again.
    assert (await client.post(f"/api/admin/conversations/{cid}/release", headers=op)).json()["mode"] == "bot"
    assert (await v.say("thanks, what else?"))["text"] == "Happy to help."

    # Viewers cannot use the inbox; other orgs cannot see the conversation.
    viewer_email = f"{uniq('vw')}@p5op.test"
    await api.add_member(org, viewer_email, "viewer")
    vw = {**(await api.token(viewer_email, "Passw0rd!x")), "X-Org-Id": org}
    assert (await client.get("/api/admin/conversations", headers=vw)).status_code == 403
    _, other_org = await api.org_admin("p5op2", uniq)
    assert (await client.get(f"/api/admin/conversations/{cid}", headers=other_org)).status_code == 404
    assert (await client.post(f"/api/admin/conversations/{cid}/takeover", headers=other_org)).status_code == 404
    assert all(i["id"] != cid for i in (await client.get("/api/admin/conversations", headers=other_org)).json()["items"])


async def test_analytics_shows_bookings_per_day(api, client, uniq, scripted):  # noqa: F811
    _, h = await api.org_admin("p5an", uniq)
    bot, key = await live_bot(api, client, h)
    day = next_day({0, 1, 2, 3, 4, 5})

    def plan(text, system):
        if "book" in text.lower():
            return ("book_appointment", {"department": "OPD", "appointment_date": day.isoformat(), "patient_name": "Ram Lal", "age": 60,
                                         "phone": "9876511111"})
        return "Okay."

    scripted(plan)
    v = Visitor(client, bot, key, "visitor-p5-an-0001")
    await v.start()
    m = await v.say("Book an OPD appointment")
    m = await v.say("yes", m["buttons"][0]["payload"])
    assert m["record"]["ref_code"].startswith("OPD-")
    await v.say("thank you")

    # Two older bot bookings, 1 and 3 days ago (local time), plus an admin-entered row that must not count.
    tz = ZoneInfo("Asia/Kolkata")
    today = datetime.now(tz).date()
    async with session_scope(bypass=True) as s:
        ent = await s.scalar(select(Entity).where(Entity.bot_id == UUID(bot["id"]), Entity.key == "appointment"))
        for days_ago, via in ((1, "bot"), (3, "bot"), (1, "admin")):
            at = datetime.combine(today - timedelta(days=days_ago), datetime.min.time(), tz).replace(hour=11).astimezone(UTC)
            s.add(Record(org_id=ent.org_id, bot_id=ent.bot_id, entity_id=ent.id, data={"patient_name": "Old"}, created_via=via, created_at=at))

    q = f"from={(today - timedelta(days=3)).isoformat()}&to={today.isoformat()}"
    ts = (await client.get(f"/api/admin/bots/{bot['id']}/analytics/timeseries?{q}", headers=h)).json()
    assert [d["bookings"] for d in ts["days"]] == [1, 0, 1, 1]
    assert ts["days"][-1]["conversations"] == 1 and ts["days"][-1]["messages"] == 3
    summary = (await client.get(f"/api/admin/bots/{bot['id']}/analytics/summary?{q}", headers=h)).json()
    assert summary["bookings"] == 3 and summary["conversations"] == 1 and summary["handoffs"] == 0
    assert summary["resolution_rate"] == 1.0 and summary["tokens_in"] > 0 and summary["llm_cost_usd"] == 0.0
    top = (await client.get(f"/api/admin/bots/{bot['id']}/analytics/top-questions?{q}", headers=h)).json()
    assert top[0] == {"question": "book an opd appointment", "count": 1}
    # playground chats are not analytics
    await api.chat(h, bot["id"], "Book an OPD appointment")
    assert (await client.get(f"/api/admin/bots/{bot['id']}/analytics/summary?{q}", headers=h)).json()["conversations"] == 1
    # bad ranges are rejected; other orgs see nothing
    assert (await client.get(f"/api/admin/bots/{bot['id']}/analytics/summary?from=2026-12-09&to=2026-12-01", headers=h)).status_code == 422
    _, h2 = await api.org_admin("p5an2", uniq)
    assert (await client.get(f"/api/admin/bots/{bot['id']}/analytics/summary", headers=h2)).status_code == 404


async def test_school_template_works_without_code_changes(api, client, uniq, scripted):  # noqa: F811
    _, h = await api.org_admin("p5sch", uniq)
    bot, key = await live_bot(api, client, h, template="school", slug="admissions")
    visit = (datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=3)).isoformat()

    def plan(text, system):
        t = text.lower()
        if "which classes" in t:
            return ("list_class", {})
        if "fees" in t:
            return ("list_fee_structure", {"class": "Class 1"})
        if "visit" in t:
            return ("book_school_visit", {"parent_name": "Anita Verma", "visit_date": visit, "visit_slot": "11:00 AM", "class": "Class 1"})
        if re.fullmatch(r"\d{10}", t):
            return ("book_school_visit", {"phone": t})
        if "admission" in t:
            return ("register_admission_enquiry", {"parent_name": "Anita Verma", "phone": "9811122233", "child_name": "Aarav Verma",
                                                   "child_age": 6, "class": "class 1"})
        if t.startswith("status"):
            return ("check_enquiry_status", {"ref_code": t.split()[1].upper(), "phone": "9811122233"})
        return "Okay."

    scripted(plan)
    v = Visitor(client, bot, key, "visitor-p5-sch-001")
    await v.start()
    assert "Nursery" in (await v.say("Which classes have admission open?"))["text"]
    assert (await v.say("What are the fees?"))["text"].startswith("We have:")
    full = (await client.get(f"/api/admin/conversations/{v.session['conversation_id']}", headers=h)).json()
    fees = next(x for x in full["messages"] if x["role"] == "tool" and x["tool_name"] == "list_fee_structure")["tool_result"]
    assert fees["count"] == 3 and {i["class"] for i in fees["items"]} == {"Class 1"}  # reference filter + label

    m = await v.say("I want to visit the school")
    assert "10-digit mobile number" in m["text"]
    m = await v.say("9811122233")
    assert [b["label"] for b in m["buttons"]] == ["Confirm", "Edit"] and "98xxxxxx33" in m["text"]
    m = await v.say("Confirm", m["buttons"][0]["payload"])
    assert m["record"]["ref_code"] == f"VIS-{visit.replace('-', '')}-001" and "11:00 AM" in m["text"]

    m = await v.say("I want to enquire about admission")
    m = await v.say("Confirm", m["buttons"][0]["payload"])
    year = datetime.now(ZoneInfo("Asia/Kolkata")).year
    ref = m["record"]["ref_code"]
    assert ref == f"ADM-{year}-00001" and "Class 1" in m["text"]
    m = await v.say(f"status {ref}")
    assert "New" in m["text"]

    async with session_scope(bypass=True) as s:
        rows = (await s.scalars(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.created_via == "bot"))).all()
        conv = await s.get(Conversation, UUID(v.session["conversation_id"]))
    assert {r.ref_code for r in rows} == {f"VIS-{visit.replace('-', '')}-001", ref} and conv.outcome == "booked"

    # "Without code changes": no domain word appears in the platform code, only in template JSON.
    app_dir = Path(__file__).resolve().parent.parent / "app"
    offenders = [str(p) for p in app_dir.rglob("*.py")
                 if re.search(r"\b(school|admission|grievance|patient|hospital)\b", p.read_text("utf-8"), re.I) and p.name != "cli.py"]
    assert offenders == []
