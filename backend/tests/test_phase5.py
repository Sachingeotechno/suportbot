"""Phase 5 features: SMS + OTP, unanswered -> Q&A, bot export/import, external data sources,
OCR, WhatsApp adapter, handoff tool generation."""

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.channels.sms import OUTBOX
from app.db import session_scope
from app.models import Conversation, Message
from tests.conftest import FAKE_CONFIG, drain_jobs
from tests.pdfgen import brochure_pdf
from tests.test_phase3_acceptance import scripted  # noqa: F401 (fixture)
from tests.test_phase5_acceptance import Visitor, live_bot


async def org_admin(api, uniq, prefix):
    org = await api.make_org(uniq(prefix))
    email = f"{uniq('adm')}@{prefix}.test"
    await api.add_member(org, email, "org_admin")
    return org, {**(await api.token(email, "Passw0rd!x")), "X-Org-Id": org}


async def add_secret(client, h, name, kind, value):
    r = await client.post("/api/admin/secrets", headers=h, json={"name": name, "kind": kind, "value": value})
    assert r.status_code == 201, r.text


@pytest.fixture
def allow_private(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "datasource_allow_private", True)


# ---------- SMS notify + OTP ----------

async def test_govt_template_grievance_sends_sms(api, client, uniq, scripted):  # noqa: F811
    _, h = await api.org_admin("p5gov", uniq)
    bot, key = await live_bot(api, client, h, template="govt_office", slug="sahayak")
    args = {"name": "Ramesh Yadav", "phone": "9123456780", "village": "Rampur", "category": "Pension",
            "description": "My old age pension has not come for three months."}
    scripted(lambda t, s: ("register_grievance", args) if "grievance" in t.lower() else "Okay.")
    v = Visitor(client, bot, key, "visitor-p5-gov-001")
    await v.start()
    m = await v.say("I want to register a grievance")
    m = await v.say("Confirm", m["buttons"][0]["payload"])
    ref = m["record"]["ref_code"]
    assert re.fullmatch(rf"GRV-{datetime.now(ZoneInfo('Asia/Kolkata')).year}-00001", ref)
    OUTBOX.clear()
    await drain_jobs()
    assert OUTBOX[-1]["to"] == "9123456780" and ref in OUTBOX[-1]["text"] and "Pension" in OUTBOX[-1]["text"]


async def test_otp_verification_before_a_high_risk_write(api, client, uniq, scripted):  # noqa: F811
    _, h = await api.org_admin("p5otp", uniq)
    r = await client.post("/api/admin/bots/from-template/govt_office", headers=h, json={"slug": "otp", "config": FAKE_CONFIG})
    bot = r.json()
    actions = (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json()
    act = next(a for a in actions if a["name"] == "register_grievance")
    bad = await client.patch(f"/api/admin/actions/{act['id']}", headers=h, json={"config": {**act["config"], "verify_otp": {"field": "name"}}})
    assert bad.status_code == 422  # must be a phone field
    ok = await client.patch(f"/api/admin/actions/{act['id']}", headers=h, json={"config": {**act["config"], "verify_otp": {"field": "phone"}}})
    assert ok.status_code == 200, ok.text
    args = {"name": "Sunita", "phone": "9000000001", "village": "Rampur", "category": "Roads", "description": "The road to the school is broken."}
    scripted(lambda t, s: ("register_grievance", args) if "grievance" in t.lower() else "Please type the code.")

    async def otp_round():
        OUTBOX.clear()
        out = await api.chat(h, bot["id"], "register a grievance")
        cid = out["session"]["conversation_id"]
        out = await api.chat(h, bot["id"], "Confirm", cid, payload=out["message"]["buttons"][0]["payload"])
        assert out["debug"]["confirmation"] == "otp_sent" and out["message"]["buttons"] == [] and "record" not in out["message"]
        await drain_jobs()
        code = re.search(r"\b(\d{6})\b", OUTBOX[-1]["text"]).group(1)
        assert OUTBOX[-1]["to"] == "9000000001"
        return cid, code

    cid, code = await otp_round()
    wrong = "000000" if code != "000000" else "111111"
    out = await api.chat(h, bot["id"], wrong, cid)
    assert out["debug"]["confirmation"] == "otp_wrong" and "record" not in out["message"]
    out = await api.chat(h, bot["id"], f"code is {code}", cid)
    assert out["debug"]["confirmation"] == "executed" and out["message"]["record"]["ref_code"].startswith("GRV-")

    # three wrong codes cancel the request (a different category: the first grievance is a duplicate check hit)
    args.update(category="Water supply", phone="9000000001")
    cid, code = await otp_round()
    for _ in range(3):
        out = await api.chat(h, bot["id"], wrong, cid)
    assert out["debug"]["confirmation"] == "otp_locked"
    async with session_scope(bypass=True) as s:
        assert "pending_action" not in (await s.get(Conversation, UUID(cid))).state


# ---------- unanswered -> Q&A ----------

async def test_unanswered_questions_become_qa_pairs(api, client, uniq):
    _, h = await api.org_admin("p5qa", uniq)
    bot, key = await live_bot(api, client, h)  # fake LLM: answers only from documents
    await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")
    await drain_jobs()
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201  # snapshot now has knowledge
    v = Visitor(client, bot, key, "visitor-p5-qa-0001")
    await v.start()
    m = await v.say("do you sell motorcycle insurance policies")
    assert "don't know" in m["text"]
    good = await v.say("What are the OPD timings?")
    assert (await client.post(f"/api/v1/messages/{good['id']}/feedback",
                              json={"session_token": v.session["session_token"], "value": -1})).status_code == 204

    items = (await client.get(f"/api/admin/bots/{bot['id']}/analytics/unanswered", headers=h)).json()["items"]
    by_reason = {i["reason"]: i for i in items}
    assert by_reason["no_answer"]["question"] == "do you sell motorcycle insurance policies"
    assert by_reason["thumbs_down"]["question"] == "What are the OPD timings?"

    mid = by_reason["no_answer"]["message_id"]
    r = await client.post(f"/api/admin/bots/{bot['id']}/analytics/unanswered/{mid}/answer", headers=h,
                          json={"question": "Do you sell motorcycle insurance?", "answer": "No, the hospital does not sell motorcycle insurance policies."})
    assert r.status_code == 201
    assert (await client.post(f"/api/admin/bots/{bot['id']}/analytics/unanswered/{by_reason['thumbs_down']['message_id']}/dismiss",
                              headers=h)).status_code == 204
    assert (await client.get(f"/api/admin/bots/{bot['id']}/analytics/unanswered", headers=h)).json()["total"] == 0
    await drain_jobs()
    m = await v.say("do you sell motorcycle insurance policies")
    assert "motorcycle insurance" in m["text"] and "don't know" not in m["text"]
    async with session_scope(bypass=True) as s:
        last = await s.scalar(select(Message).where(Message.id == m["id"]))
    assert last.unanswered is False


# ---------- export / import ----------

async def test_bot_export_import_roundtrip(api, client, uniq):
    org, adm = await org_admin(api, uniq, "p5exp")
    ed_email = f"{uniq('ed')}@p5exp.test"
    await api.add_member(org, ed_email, "editor")
    ed = {**(await api.token(ed_email, "Passw0rd!x")), "X-Org-Id": org}
    bot = await api.hospital(adm, slug="src-bot")
    await client.post(f"/api/admin/bots/{bot['id']}/knowledge", headers=adm, data={"kind": "qa", "question": "Parking?", "answer": "Free parking at gate 2."})
    await client.patch(f"/api/admin/bots/{bot['id']}", headers=adm, json={"config": {"llm": {"api_key_secret": "my-key"}}})

    assert (await client.get(f"/api/admin/bots/{bot['id']}/export?records=true", headers=ed)).status_code == 403
    data = (await client.get(f"/api/admin/bots/{bot['id']}/export?records=true", headers=adm)).json()
    assert data["format"] == "supportbot.bot/v1" and "api_key_secret" not in json.dumps(data)
    assert {e["key"] for e in data["entities"]} == {"department", "doctor", "appointment", "enquiry"}
    assert set(data["records"]) == {"department", "doctor"}  # entities with a token field are not exported
    assert "General Medicine" in {d["department"] for d in data["records"]["doctor"]}  # references as display values
    assert data["knowledge"] == [{"kind": "qa", "title": "Parking?", "question": "Parking?", "answer": "Free parking at gate 2."}]

    r = await client.post("/api/admin/bots/import", headers=ed, json={"data": data, "slug": "copy-bot", "name": "Copy Bot"})
    assert r.status_code == 201, r.text
    copy = r.json()["bot"]
    assert copy["slug"] == "copy-bot" and r.json()["notes"] == []
    again = (await client.get(f"/api/admin/bots/{copy['id']}/export?records=true", headers=adm)).json()
    for k in ("entities", "actions", "knowledge"):
        assert again[k] == data[k], k
    canon = lambda recs: {e: sorted(json.dumps(r, sort_keys=True) for r in rows) for e, rows in recs.items()}  # noqa: E731
    assert canon(again["records"]) == canon(data["records"])  # row order is not part of the format
    assert (await client.post("/api/admin/bots/import", headers=ed, json={"data": {"bot": {}}})).status_code == 422
    assert (await client.post("/api/admin/bots/import", headers=ed, json={"data": data, "slug": "copy-bot"})).status_code == 409


# ---------- external data sources ----------

def _db_conf() -> dict:
    u = urlparse(os.environ["DATABASE_URL"].replace("postgresql+asyncpg", "postgresql"))
    return {"host": u.hostname, "port": u.port or 5432, "database": u.path.lstrip("/"), "user": u.username, "sslmode": "disable"}, u.password


async def test_external_postgres_query_action(api, client, uniq, scripted, allow_private):  # noqa: F811
    org, h = await org_admin(api, uniq, "p5ds")
    bot = await api.hospital(h, slug="ds-bot")
    conf, pw = _db_conf()
    await add_secret(client, h, "hmis-db", "db_password", pw)
    await add_secret(client, h, "wrong-kind", "api_token", "x")
    bad = await client.post(f"/api/admin/bots/{bot['id']}/datasources", headers=h, json={"name": "hmis", "kind": "postgres", "config": conf, "secret": "wrong-kind"})
    assert bad.status_code == 422
    ds = (await client.post(f"/api/admin/bots/{bot['id']}/datasources", headers=h,
                            json={"name": "hmis", "kind": "postgres", "config": conf, "secret": "hmis-db"})).json()
    assert ds["secret"] == "hmis-db" and "password" not in json.dumps(ds)
    t = (await client.post(f"/api/admin/datasources/{ds['id']}/test", headers=h)).json()
    assert t["ok"] is True and "PostgreSQL" in t["message"]

    base = {"name": "get_bed_availability", "type": "external_query", "data_source_id": ds["id"],
            "description": "Free beds in a hospital ward. Use when the user asks about bed availability."}
    for q in ("DELETE FROM records", "SELECT 1; DROP TABLE records", "SELECT * FROM t WHERE ward = :ward"):
        r = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={**base, "config": {"query": q}})
        assert r.status_code == 422, q  # write / two statements / undeclared param
    sql = "SELECT g AS bed_no, 'Ward ' || :ward AS ward FROM generate_series(1, :beds) AS g WHERE :ward <> 'closed'"
    act = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={**base, "config": {
        "query": sql, "max_rows": 3, "params": [{"name": "ward", "description": "Ward name"}, {"name": "beds", "type": "integer", "required": False}]}})
    assert act.status_code == 201, act.text
    a = act.json()
    assert a["requires_confirmation"] is False and a["entity_id"] is None
    r = (await client.post(f"/api/admin/actions/{a['id']}/test", headers=h, json={"args": {"ward": "ICU", "beds": 10}})).json()
    assert r["status"] == "ok" and r["count"] == 3 and r["rows"][0] == {"bed_no": 1, "ward": "Ward ICU"}
    r = (await client.post(f"/api/admin/actions/{a['id']}/test", headers=h, json={"args": {"beds": "x"}})).json()
    assert r["status"] == "incomplete" and {m["key"] for m in r["missing"]} == {"ward", "beds"}

    # The LLM gets it as a tool on the published bot; the result reaches the conversation.
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    scripted(lambda text, s: ("get_bed_availability", {"ward": "General", "beds": 2}) if "bed" in text else "Okay.")
    out = await api.chat(h, bot["id"], "any bed free in general ward?")
    call = next(c for c in out["debug"]["tool_calls"] if c["name"] == "get_bed_availability")
    assert call["result"]["rows"] == [{"bed_no": 1, "ward": "Ward General"}, {"bed_no": 2, "ward": "Ward General"}]

    # data sources in use cannot be deleted; private hosts are refused when not allowed
    assert (await client.delete(f"/api/admin/datasources/{ds['id']}", headers=h)).status_code == 409
    from app.config import get_settings

    get_settings().datasource_allow_private = False
    t = (await client.post(f"/api/admin/datasources/{ds['id']}/test", headers=h)).json()
    assert t["ok"] is False and "private" in t["message"]
    # other orgs see nothing
    _, h2 = await org_admin(api, uniq, "p5ds2")
    assert (await client.post(f"/api/admin/datasources/{ds['id']}/test", headers=h2)).status_code == 404


async def test_external_rest_query_action(api, client, uniq, monkeypatch, allow_private):
    _, h = await org_admin(api, uniq, "p5rest")
    bot = await api.hospital(h, slug="rest-bot")
    await add_secret(client, h, "hmis-token", "api_token", "tok-123")
    seen = {}

    def handler(request: httpx.Request):
        seen["url"], seen["auth"] = str(request.url), request.headers.get("authorization")
        return httpx.Response(200, json={"data": {"beds": [{"no": 1}, {"no": 2}, {"no": 3}]}})

    monkeypatch.setattr("app.connectors.run.rest_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ds = (await client.post(f"/api/admin/bots/{bot['id']}/datasources", headers=h, json={
        "name": "hmis_api", "kind": "rest", "config": {"base_url": "https://hmis.example/api/v2"}, "secret": "hmis-token"})).json()
    act = (await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={
        "name": "ward_beds", "type": "external_query", "data_source_id": ds["id"], "description": "Free beds in a ward, from the HMIS.",
        "config": {"path": "/beds?ward={ward}", "result_path": "data.beds", "max_rows": 2, "params": [{"name": "ward"}]}})).json()
    r = (await client.post(f"/api/admin/actions/{act['id']}/test", headers=h, json={"args": {"ward": "ICU & HDU"}})).json()
    assert r["rows"] == [{"no": 1}, {"no": 2}]
    assert seen["url"] == "https://hmis.example/api/v2/beds?ward=ICU%20%26%20HDU" and seen["auth"] == "Bearer tok-123"


# ---------- OCR ----------

async def test_ocr_for_images_and_scanned_pdfs(api, client, uniq):
    _, h = await api.org_admin("p5ocr", uniq)
    bot = await api.make_bot(h, "ocr-bot")
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16 + "FAKE-OCR:--- page 1 ---\nVisiting hours are 4 PM to 7 PM.\n--- page 2 ---\nICU: one visitor at a time, मरीज़ से मिलने का समय शाम 5 बजे।\x00".encode()
    src = (await api.upload(h, bot["id"], "notice.png", png, title="Notice board")).json()
    assert src["mime"] == "image/png"
    await drain_jobs()
    s = (await client.get(f"/api/admin/knowledge/{src['id']}", headers=h)).json()
    assert s["status"] == "ready", s
    chunks = (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=h)).json()
    assert {c["metadata"]["page"] for c in chunks} == {1, 2} and any("Visiting hours" in c["content"] for c in chunks)
    fake = (await api.upload(h, bot["id"], "fake.png", b"not a png at all")).json()
    assert fake["error"]["code"] == "unsupported_file"


# ---------- WhatsApp ----------

def _wa_body(pid, wamid, text=None, button=None, sender="919876543210"):
    msg = {"from": sender, "id": wamid, "timestamp": "1765000000"}
    if button:
        msg.update(type="interactive", interactive={"type": "button_reply", "button_reply": {"id": button[0], "title": button[1]}})
    else:
        msg.update(type="text", text={"body": text})
    return {"object": "whatsapp_business_account", "entry": [{"id": "x", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550001111", "phone_number_id": pid},
        "contacts": [{"profile": {"name": "Kavita"}, "wa_id": sender}], "messages": [msg]}}]}]}


def _sign(secret: str, raw: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


async def test_whatsapp_adapter(api, client, uniq, scripted, monkeypatch):  # noqa: F811
    org, h = await org_admin(api, uniq, "p5wa")
    bot, _ = await live_bot(api, client, h, slug="wa-bot")
    pid = str(1000000 + int(uniq("n").split("-")[1]))
    await add_secret(client, h, "wa-token", "api_token", "EAAG-token")
    await add_secret(client, h, "wa-app", "webhook_secret", "app-secret-1")
    assert (await client.put(f"/api/admin/bots/{bot['id']}/channels/whatsapp", headers=h,
                             json={"phone_number_id": pid, "access_token_secret": "wa-app", "app_secret_secret": "wa-app"})).status_code == 422
    ch = (await client.put(f"/api/admin/bots/{bot['id']}/channels/whatsapp", headers=h,
                           json={"phone_number_id": pid, "access_token_secret": "wa-token", "app_secret_secret": "wa-app"})).json()
    assert ch["configured"] and len(ch["verify_token"]) > 20

    # Meta's subscription check
    r = await client.get(f"/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token={ch['verify_token']}&hub.challenge=12345")
    assert r.status_code == 200 and r.text == "12345"
    assert (await client.get("/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=nope&hub.challenge=1")).status_code == 403

    sent = []

    def graph(request: httpx.Request):
        sent.append({"url": str(request.url), "auth": request.headers["authorization"], "body": json.loads(request.content)})
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    monkeypatch.setattr("app.channels.whatsapp.graph_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(graph)))
    day = (datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1))
    while day.weekday() == 6:
        day += timedelta(days=1)

    def plan(text, system):
        if "book" in text.lower():
            return ("book_appointment", {"department": "OPD", "appointment_date": day.isoformat(), "patient_name": "Kavita Devi", "age": 35,
                                         "phone": "9876543210"})
        return "**Namaste!** How can I help? [1]"

    scripted(plan)

    async def post(body, secret="app-secret-1"):
        raw = json.dumps(body).encode()
        return await client.post("/api/v1/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": _sign(secret, raw), "Content-Type": "application/json"})

    assert (await post(_wa_body(pid, "wamid.1", "hi"), secret="wrong")).status_code == 401
    r = await post(_wa_body(pid, "wamid.1", "hi"))
    assert r.json() == {"ok": True, "queued": 1}
    await drain_jobs()
    assert sent[-1]["url"].endswith(f"/{pid}/messages") and sent[-1]["auth"] == "Bearer EAAG-token"
    assert sent[-1]["body"]["to"] == "919876543210" and sent[-1]["body"]["text"]["body"] == "*Namaste!* How can I help?"

    # Meta retries the same message: no second reply
    n = len(sent)
    await post(_wa_body(pid, "wamid.1", "hi"))
    await drain_jobs()
    assert len(sent) == n

    # Buttons become interactive reply buttons; the tapped button id is the payload
    await post(_wa_body(pid, "wamid.2", "book OPD tomorrow"))
    await drain_jobs()
    inter = sent[-1]["body"]["interactive"]
    buttons = inter["action"]["buttons"]
    assert [b["reply"]["title"] for b in buttons] == ["Confirm", "Edit"] and buttons[0]["reply"]["id"].startswith("confirm:pa_")
    await post(_wa_body(pid, "wamid.3", button=(buttons[0]["reply"]["id"], "Confirm")))
    await drain_jobs()
    assert re.search(rf"OPD-{day:%Y%m%d}-\d{{3}}", sent[-1]["body"]["text"]["body"])

    # Non-text messages get a polite note
    raw = _wa_body(pid, "wamid.4", "x")
    raw["entry"][0]["changes"][0]["value"]["messages"][0] = {"from": "919876543210", "id": "wamid.4", "type": "image", "image": {"id": "m1"}}
    await post(raw)
    await drain_jobs()
    assert "only read text" in sent[-1]["body"]["text"]["body"]

    # Operator replies in a WhatsApp chat go out through the adapter
    convs = (await client.get(f"/api/admin/conversations?channel=whatsapp&bot_id={bot['id']}", headers=h)).json()["items"]
    assert len(convs) == 1 and convs[0]["contact"]["name"] == "Kavita"
    cid = convs[0]["id"]
    await client.post(f"/api/admin/conversations/{cid}/takeover", headers=h)
    await client.post(f"/api/admin/conversations/{cid}/messages", headers=h, json={"text": "This is Neha from the help desk."})
    await drain_jobs()
    assert sent[-1]["body"]["text"]["body"] == "This is Neha from the help desk."

    # the same number cannot be connected to another bot
    other = await api.make_bot(h, "wa-other")
    r = await client.put(f"/api/admin/bots/{other['id']}/channels/whatsapp", headers=h,
                         json={"phone_number_id": pid, "access_token_secret": "wa-token", "app_secret_secret": "wa-app"})
    assert r.status_code == 409


# ---------- handoff tool ----------

def test_handoff_tool_only_when_enabled():
    from app.engine.tool_factory import build_toolset

    snap = {"config": {"handoff": {"enabled": False}}, "entities": [], "actions": []}
    assert "handoff_to_human" not in build_toolset(snap)[1]
    snap["config"]["handoff"]["enabled"] = True
    assert build_toolset(snap)[1]["handoff_to_human"].kind == "handoff"
