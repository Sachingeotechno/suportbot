"""The GeoTechnoSoft template works without code changes: the three-way desk. An existing customer leaves a
query, a new-project lead picks a service, and a job seeker leaves only their mobile number (no jobs table)."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import session_scope
from app.models import Entity, Record
from tests.test_phase3_acceptance import scripted  # noqa: F401 (fixture)
from tests.test_phase5_acceptance import Visitor, live_bot

PHONE = "9811122244"


async def test_careers_template(api, client, uniq, scripted):  # noqa: F811
    r = await client.get("/api/admin/bots/templates", headers=(await api.org_admin("gtsl", uniq))[1])
    t = next(t for t in r.json() if t["key"] == "geotechnosoft_careers")
    assert t["entities"] == ["customer_query", "business_enquiry", "job_application"]
    assert t["actions"] == ["register_customer_query", "register_business_enquiry", "register_job_seeker"]
    _, h = await api.org_admin("gts", uniq)
    bot, key = await live_bot(api, client, h, template="geotechnosoft_careers", slug="careers")
    year = datetime.now(ZoneInfo("Asia/Kolkata")).year

    def plan(text, system):
        t = text.lower()
        if "bad email" in t:
            return ("register_customer_query", {"name": "Priya Sharma", "phone": PHONE, "email": "priya-at-gmail", "query": "Invoice issue"})
        if "customer" in t:
            return ("register_customer_query", {"name": "Priya Sharma", "phone": PHONE, "email": "priya.sharma@gmail.com",
                                                "query": "Our Odoo invoices do not print the GST number."})
        if "project" in t:
            return ("register_business_enquiry", {"name": "Rahul Jain", "phone": "9811122255", "email": "rahul@jaintraders.in",
                                                  "interest": "Odoo ERP"})
        if "job" in t:
            return ("register_job_seeker", {"phone": PHONE})
        return "Okay."

    scripted(plan)
    v = Visitor(client, bot, key, "visitor-gts-careers-01")
    await v.start()

    m = await v.say("bad email: I am an existing customer")
    assert "email" in m["text"].lower() and not m.get("buttons")
    m = await v.say("I am an existing customer")  # saved at once, no read-back: the call can end straight away
    assert m["record"]["ref_code"] == f"QRY-{year}-00001" and f"QRY-{year}-00001" in m["text"] and not m.get("buttons")

    m = await v.say("I am interested in a new project")
    assert m["record"]["ref_code"] == f"ENQ-{year}-00001" and not m.get("buttons")

    m = await v.say("I am looking for a job")  # no confirmation step: only the number is saved
    ref = m["record"]["ref_code"]
    assert ref == f"APP-{year}-00001" and "careers page" in m["text"] and "HR@geotechnosoft.com" in m["text"]
    m = await v.say("I am looking for a job")  # same number again: not saved twice
    assert ref in m["text"] and not m.get("record")

    async with session_scope(bypass=True) as s:
        keys = set((await s.scalars(select(Entity.key).where(Entity.bot_id == UUID(bot["id"])))).all())
        app = await s.scalar(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.ref_code == ref))
    assert keys == {"customer_query", "business_enquiry", "job_application"}
    assert set(app.data) == {"application_no", "phone", "status"} and app.data["status"] == "New"


def test_careers_prompt_ends_the_call():
    """Each path ends right after the server saves it: closing line, goodbye, end_call; no "anything else?"."""
    import json
    from pathlib import Path

    d = json.loads((Path(__file__).parents[1] / "app/templates/geotechnosoft_careers.json").read_text())
    cfg = d["bot"]["config"]
    assert cfg["voice"]["end_call"] is True
    assert all(a.get("requires_confirmation") is False for a in d["actions"])
    p = cfg["system_prompt"]
    assert "query number" in p and "end_call immediately" in p and "anything else" in p and "HR@geotechnosoft.com" in p
    assert "at most twice" in p and cfg["voice"]["silence_seconds"] == 8


async def test_knowledge_added_after_publish_is_used(api, client, uniq):
    """A version published before its knowledge was ready still searches it (decision 80)."""
    from tests.conftest import drain_jobs
    from tests.pdfgen import brochure_pdf

    _, h = await api.org_admin("kap", uniq)
    bot, key = await live_bot(api, client, h, template="hospital", slug="late-docs")
    async with session_scope(bypass=True) as s:
        from app.models import BotVersion
        v = await s.scalar(select(BotVersion).where(BotVersion.bot_id == UUID(bot["id"])))
    assert v.snapshot["has_knowledge"] is False
    r = await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")
    assert r.status_code == 201
    await drain_jobs()

    v = Visitor(client, bot, key, "visitor-late-docs-01")
    await v.start()
    m = await v.say("OPD timings?")
    assert "9:00 AM to 2:00 PM" in m["text"] and m["citations"] and m["citations"][0]["title"] == "Brochure"
