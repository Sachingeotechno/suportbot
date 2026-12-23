"""The GeoTechnoSoft careers template works without code changes: open jobs, a job application with
experience and career history, duplicate check, status, withdraw, and a business enquiry."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import session_scope
from app.models import Record
from tests.test_phase3_acceptance import scripted  # noqa: F401 (fixture)
from tests.test_phase5_acceptance import Visitor, live_bot

PHONE = "9811122244"
APPLY = {"full_name": "Priya Sharma", "phone": PHONE, "email": "priya.sharma@gmail.com", "job": "odoo developer",
         "total_experience_years": 4, "relevant_experience_years": 3.5, "current_company": "Infotech Pvt Ltd",
         "current_designation": "Software Engineer", "qualification": "B.Tech / B.E.", "skills": "Python, Odoo 17, PostgreSQL, JavaScript",
         "career_history": "Infotech Pvt Ltd, Software Engineer, 2022-now\nWebSoft, Junior Developer, 2021-2022",
         "current_location": "Patna", "preferred_location": "Patna", "notice_period": "30 days",
         "expected_ctc_lpa": 9, "linkedin_or_resume": "https://www.linkedin.com/in/priya-sharma"}


async def test_careers_template(api, client, uniq, scripted):  # noqa: F811
    r = await client.get("/api/admin/bots/templates", headers=(await api.org_admin("gtsl", uniq))[1])
    assert "geotechnosoft_careers" in {t["key"] for t in r.json()}
    _, h = await api.org_admin("gts", uniq)
    bot, key = await live_bot(api, client, h, template="geotechnosoft_careers", slug="careers")
    year = datetime.now(ZoneInfo("Asia/Kolkata")).year

    def plan(text, system):
        t = text.lower()
        if "which jobs" in t:
            return ("list_job_opening", {})
        if "bad email" in t:
            return ("apply_for_job", {**APPLY, "email": "priya-at-gmail"})
        if "apply" in t:
            return ("apply_for_job", APPLY)
        if t.startswith("status"):
            return ("check_application_status", {"ref_code": t.split()[1].upper(), "phone": PHONE})
        if t.startswith("withdraw"):
            return ("withdraw_application", {"ref_code": t.split()[1].upper(), "phone": PHONE})
        if "business" in t:
            return ("register_business_enquiry", {"name": "Rahul Jain", "company": "Jain Traders", "phone": "9811122255",
                                                  "email": "rahul@jaintraders.in", "interest": "Odoo ERP", "message": "ERP for 3 warehouses"})
        return "Okay."

    scripted(plan)
    v = Visitor(client, bot, key, "visitor-gts-careers-01")
    await v.start()
    await v.say("Which jobs are open?")
    full = (await client.get(f"/api/admin/conversations/{v.session['conversation_id']}", headers=h)).json()
    jobs = next(x for x in full["messages"] if x["role"] == "tool" and x["tool_name"] == "list_job_opening")["tool_result"]
    assert "Odoo Developer" in {i["title"] for i in jobs["items"]} and jobs["count"] == 12

    m = await v.say("bad email: I want to apply")
    assert "email" in m["text"].lower() and not m.get("buttons")
    m = await v.say("I want to apply for a job")
    assert [b["label"] for b in m["buttons"]] == ["Confirm", "Edit"]
    m = await v.say("Confirm", m["buttons"][0]["payload"])
    ref = m["record"]["ref_code"]
    assert ref == f"APP-{year}-00001" and "Odoo Developer" in m["text"]

    m = await v.say("I want to apply again")  # same phone, same role, still open
    m = await v.say("Confirm", m["buttons"][0]["payload"]) if m.get("buttons") else m
    assert "already applied" in m["text"] and ref in m["text"]

    assert "New" in (await v.say(f"status {ref}"))["text"]
    m = await v.say(f"withdraw {ref}")
    m = await v.say("Confirm", m["buttons"][0]["payload"]) if m.get("buttons") else m
    assert "withdrawn" in m["text"].lower()

    m = await v.say("I have a business enquiry")
    m = await v.say("Confirm", m["buttons"][0]["payload"])
    assert m["record"]["ref_code"] == f"ENQ-{year}-00001"

    async with session_scope(bypass=True) as s:
        app = await s.scalar(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.ref_code == ref))
    d = app.data
    assert d["status"] == "Withdrawn" and d["email"] == APPLY["email"] and d["total_experience_years"] == 4
    assert "WebSoft" in d["career_history"] and d["qualification"] == "B.Tech / B.E."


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
