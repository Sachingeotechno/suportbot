"""Schema builder, dynamic validation, records API, import/export, actions config, tools."""

import io
from datetime import date, timedelta

from tests.conftest import FAKE_CONFIG


async def _entity(client, h, bot_id, body):
    r = await client.post(f"/api/admin/bots/{bot_id}/entities", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def test_schema_builder_and_field_rules(api, client, uniq):
    _, h = await api.org_admin("ent", uniq)
    bot = await api.make_bot(h, "b1")
    dept = await _entity(client, h, bot["id"], {"key": "department", "label": {"en": "Department"}, "fields": [
        {"key": "name", "label": {"en": "Name"}, "type": "text", "required": True},
        {"key": "code", "label": {"en": "Code"}, "type": "text"}]})
    assert dept["display_field"] == "name" and [f["key"] for f in dept["fields"]] == ["name", "code"]

    # enum without options, reserved key, bad regex
    for bad in ({"key": "x", "label": {"en": "X"}, "type": "enum"}, {"key": "id", "label": {"en": "X"}, "type": "text"},
                {"key": "y", "label": {"en": "Y"}, "type": "text", "validation": {"regex": "("}}):
        r = await client.post(f"/api/admin/entities/{dept['id']}/fields", headers=h, json=bad)
        assert r.status_code == 422, r.text
    # duplicate key -> 409
    r = await client.post(f"/api/admin/entities/{dept['id']}/fields", headers=h, json={"key": "code", "label": {"en": "C"}, "type": "text"})
    assert r.status_code == 409

    # reference to an entity of another bot is rejected
    other = await api.make_bot(h, "b2")
    o = await _entity(client, h, other["id"], {"key": "thing", "label": {"en": "Thing"}})
    r = await client.post(f"/api/admin/entities/{dept['id']}/fields", headers=h,
                          json={"key": "ref", "label": {"en": "R"}, "type": "reference", "ref_entity_id": o["id"]})
    assert r.status_code == 422

    # reorder + patch + delete
    ids = [f["id"] for f in dept["fields"]]
    r = await client.post(f"/api/admin/entities/{dept['id']}/fields/reorder", headers=h, json={"field_ids": ids[::-1]})
    assert [f["key"] for f in r.json()["fields"]] == ["code", "name"]
    r = await client.patch(f"/api/admin/fields/{ids[1]}", headers=h, json={"required": True, "label": {"en": "Dept code"}})
    assert r.status_code == 200 and r.json()["required"] is True
    assert (await client.delete(f"/api/admin/fields/{ids[1]}", headers=h)).status_code == 204

    # cannot delete an entity another entity references
    await client.post(f"/api/admin/entities/{dept['id']}/fields", headers=h, json={"key": "code", "label": {"en": "C"}, "type": "text"})
    doc = await _entity(client, h, bot["id"], {"key": "doctor", "label": {"en": "Doctor"}, "fields": [
        {"key": "name", "label": {"en": "Name"}, "type": "text"},
        {"key": "department", "label": {"en": "Dept"}, "type": "reference", "ref_entity_id": dept["id"]}]})
    assert (await client.delete(f"/api/admin/entities/{dept['id']}", headers=h)).status_code == 409
    assert (await client.delete(f"/api/admin/entities/{doc['id']}", headers=h)).status_code == 204


async def test_records_validation_filters_and_references(api, client, uniq):
    _, h = await api.org_admin("rec", uniq)
    bot = await api.hospital(h)
    ents = {e["key"]: e for e in (await client.get(f"/api/admin/bots/{bot['id']}/entities", headers=h)).json()}
    assert {k: e["record_count"] for k, e in ents.items()} == {"department": 6, "doctor": 5, "appointment": 0, "enquiry": 0}
    appt = ents["appointment"]["id"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    bad = {"patient_name": "R", "age": 150, "phone": "12345", "department": "Nope", "appointment_date": "2001-01-01", "gender": "x"}
    r = await client.post(f"/api/admin/entities/{appt}/records", headers=h, json={"data": bad})
    assert r.status_code == 422
    errs = r.json()["error"]["fields"]
    assert set(errs) == {"data.patient_name", "data.age", "data.phone", "data.department", "data.appointment_date", "data.gender"}

    good = {"patient_name": "Ravi Kumar", "age": "34", "phone": "98765 43221", "department": "card", "doctor": "Dr. Arjun Rao",
            "appointment_date": tomorrow, "gender": "male", "status": "Booked", "token_no": "MANUAL-1"}
    r = await client.post(f"/api/admin/entities/{appt}/records", headers=h, json={"data": good})
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["data"]["age"] == 34 and rec["data"]["phone"] == "9876543221" and rec["data"]["gender"] == "Male"
    assert rec["display"]["department"] == "Cardiology" and rec["ref_code"] == "MANUAL-1" and rec["status"] == "Booked"

    # filters: field (reference by id), status, q
    dept_id = rec["data"]["department"]
    page = (await client.get(f"/api/admin/entities/{appt}/records", headers=h, params={"f.department": dept_id, "status": "Booked"})).json()
    assert page["total"] == 1
    page = (await client.get(f"/api/admin/entities/{ents['department']['id']}/records", headers=h, params={"q": "ortho"})).json()
    assert page["total"] == 1 and page["items"][0]["data"]["code"] == "ORTHO"
    r = await client.get(f"/api/admin/entities/{appt}/records", headers=h, params={"f.nope": "x"})
    assert r.status_code == 422

    # patch: merged then validated; duplicate token -> 409
    r = await client.patch(f"/api/admin/records/{rec['id']}", headers=h, json={"data": {"status": "Visited"}})
    assert r.status_code == 200 and r.json()["status"] == "Visited"
    r = await client.post(f"/api/admin/entities/{appt}/records", headers=h, json={"data": {**good, "patient_name": "Other"}})
    assert r.status_code == 409


async def test_import_and_export_with_pii_rules(api, client, uniq):
    org_id, h = await api.org_admin("imp", uniq)
    bot = await api.hospital(h, sample_data=False)
    ents = {e["key"]: e for e in (await client.get(f"/api/admin/bots/{bot['id']}/entities", headers=h)).json()}
    enq = ents["enquiry"]["id"]
    csv_body = "Name,Phone,Question\nAsha,9876543210,Visiting hours?\nBad,123,Q\n,9876500000,Missing name\n"
    files = {"file": ("e.csv", io.BytesIO(csv_body.encode()), "text/csv")}
    r = await client.post(f"/api/admin/entities/{enq}/import", headers=h, files=files, data={"dry_run": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1 and [e["row"] for e in r.json()["errors"]] == [3, 4]
    assert (await client.get(f"/api/admin/entities/{enq}", headers=h)).json()["record_count"] == 0
    files = {"file": ("e.csv", io.BytesIO(csv_body.encode()), "text/csv")}
    r = await client.post(f"/api/admin/entities/{enq}/import", headers=h, files=files,
                          data={"mapping": '{"Name": "name", "Phone": "phone", "Question": "question"}'})
    assert r.json()["created"] == 1

    r = await client.get(f"/api/admin/entities/{enq}/export", headers=h, params={"format": "csv"})
    assert r.status_code == 200 and "98xxxxxx10" in r.text and "9876543210" not in r.text
    r = await client.get(f"/api/admin/entities/{enq}/export", headers=h, params={"format": "xlsx"})
    assert r.status_code == 200 and r.content[:2] == b"PK"

    # PII export: org_admin only (h is an editor), and audited
    assert (await client.get(f"/api/admin/entities/{enq}/export", headers=h, params={"include_pii": "true"})).status_code == 403
    email = f"{uniq('adm')}@x.test"
    await api.add_member(org_id, email, "org_admin")
    ah = await api.token(email, "Passw0rd!x") | {"X-Org-Id": org_id}
    r = await client.get(f"/api/admin/entities/{enq}/export", headers=ah, params={"include_pii": "true"})
    assert "9876543210" in r.text
    logs = (await client.get("/api/admin/audit-logs", headers=ah, params={"action": "record.export"})).json()["items"]
    assert any(l["diff"]["include_pii"] for l in logs)


async def test_cross_tenant_entities_and_records(api, client, uniq):
    _, h1 = await api.org_admin("t1", uniq)
    _, h2 = await api.org_admin("t2", uniq)
    bot = await api.hospital(h1)
    ent = next(e for e in (await client.get(f"/api/admin/bots/{bot['id']}/entities", headers=h1)).json() if e["key"] == "department")
    rec = (await client.get(f"/api/admin/entities/{ent['id']}/records", headers=h1)).json()["items"][0]
    assert (await client.get(f"/api/admin/entities/{ent['id']}", headers=h2)).status_code == 404
    assert (await client.get(f"/api/admin/entities/{ent['id']}/records", headers=h2)).status_code == 404
    assert (await client.get(f"/api/admin/records/{rec['id']}", headers=h2)).status_code == 404
    assert (await client.patch(f"/api/admin/records/{rec['id']}", headers=h2, json={"data": {"name": "x"}})).status_code == 404
    assert (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h2)).status_code == 404


async def test_action_config_checks_and_dry_run(api, client, uniq):
    _, h = await api.org_admin("act", uniq)
    bot = await api.hospital(h)
    ents = {e["key"]: e for e in (await client.get(f"/api/admin/bots/{bot['id']}/entities", headers=h)).json()}
    base = {"name": "bad_action", "type": "composite", "description": "A test action for config checks", "entity_id": ents["appointment"]["id"]}
    r = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h,
                          json={**base, "config": {"steps": [{"type": "check_duplicate", "where": {"nope": "$nope"}}]}})
    assert r.status_code == 422 and "config.steps.0.where.nope" in r.json()["error"]["fields"]
    r = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={**base, "config": {"steps": [{"type": "explode"}]}})
    assert r.status_code == 422
    r = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h,
                          json={**base, "type": "lookup_record", "entity_id": ents["department"]["id"]})
    assert r.status_code == 422  # no token field / verifier

    actions = {a["name"]: a for a in (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json()}
    assert actions["book_appointment"]["requires_confirmation"] and not actions["check_appointment_status"]["requires_confirmation"]
    from tests.test_phase3_acceptance import next_day

    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Test", "age": 30, "phone": "9999999999", "department": "OPD", "appointment_date": day.isoformat()}
    url = f"/api/admin/actions/{actions['book_appointment']['id']}/test"
    r = (await client.post(url, headers=h, json={"args": args})).json()
    assert r["dry_run"] and r["status"] == "success" and r["ref_code"] == f"OPD-{day:%Y%m%d}-001"
    r = (await client.post(url, headers=h, json={"args": args})).json()
    assert r["ref_code"] == f"OPD-{day:%Y%m%d}-001"  # dry run rolled back the sequence too
    closed = next_day({6})
    r = (await client.post(url, headers=h, json={"args": {**args, "appointment_date": closed.isoformat()}})).json()
    if (closed - date.today()).days <= 15:
        assert r["status"] == "failed" and "closed" in r["message"]
    # rate limit: 3 per phone per day
    for i in range(3):
        assert (await client.post(url, headers=h, json={"args": {**args, "patient_name": f"P{i}", "department": ["OPD", "PAED", "SURG"][i]} | ({"appointment_date": next_day({0, 1, 2, 3, 4}).isoformat()} if i == 2 else {}), "dry_run": False})).json()["status"] == "success"
    r = (await client.post(url, headers=h, json={"args": {**args, "department": "CARD", "appointment_date": next_day({0, 2, 4}).isoformat()}, "dry_run": False})).json()
    assert r["status"] == "failed" and r["code"] == "rate_limited"


async def test_tool_generation_from_snapshot(api, client, uniq):
    _, h = await api.org_admin("tools", uniq)
    bot = await api.hospital(h)
    from uuid import UUID

    from app.db import session_scope
    from app.engine.tool_factory import build_toolset
    from app.models import Bot
    from app.services.bots import build_snapshot

    async with session_scope(bypass=True) as s:
        snap = await build_snapshot(s, await s.get(Bot, UUID(bot["id"])))
    tools, bindings = build_toolset(snap)
    names = [t.name for t in tools]
    # appointments are never listable; named actions replace the auto create/lookup tools
    assert set(names) == {"list_department", "list_doctor", "book_appointment", "check_appointment_status", "cancel_appointment", "request_callback"}
    book = next(t for t in tools if t.name == "book_appointment")
    assert book.parameters["properties"]["gender"]["enum"] == ["Male", "Female", "Other"]
    assert "required" not in book.parameters  # partial calls allowed: the server does slot filling
    lst = next(t for t in tools if t.name == "list_doctor")
    assert "department" in lst.parameters["properties"]
    # the published snapshot carries entities and actions; editing an action marks the bot changed
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    assert (await client.get(f"/api/admin/bots/{bot['id']}", headers=h)).json()["has_unpublished_changes"] is False
    aid = next(a["id"] for a in (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json() if a["name"] == "request_callback")
    await client.patch(f"/api/admin/actions/{aid}", headers=h, json={"enabled": False})
    assert (await client.get(f"/api/admin/bots/{bot['id']}", headers=h)).json()["has_unpublished_changes"] is True


async def test_template_listing_and_unknown(api, client, uniq):
    _, h = await api.org_admin("tpl", uniq)
    r = await client.get("/api/admin/bots/templates", headers=h)
    assert r.status_code == 200 and {t["key"] for t in r.json()} >= {"hospital", "school", "govt_office"}
    r = await client.post("/api/admin/bots/from-template/nope", headers=h, json={"config": FAKE_CONFIG})
    assert r.status_code == 404


async def test_wizard_form_and_fixed_open_days(api, client, uniq):
    """What the guided admin screens send: a form entity with starter fields and a booking action with fixed open days."""
    _, h = await api.org_admin("wiz", uniq)
    bot = await api.make_bot(h, "wiz")
    ent = await _entity(client, h, bot["id"], {
        "key": "appointment", "label": {"en": "Appointment"}, "description": None,
        "bot_can_read": False, "bot_can_create": True, "bot_can_update_own": True, "display_field": "full_name",
        "fields": [
            {"key": "reference_number", "label": {"en": "Reference number"}, "type": "token", "ask_prompt": None},
            {"key": "full_name", "label": {"en": "Full name"}, "type": "text", "required": True, "validation": {"min_length": 2, "max_length": 100}, "ask_prompt": {"en": "Full name?"}},
            {"key": "mobile_number", "label": {"en": "Mobile number"}, "type": "phone", "required": True, "pii": True, "validation": {"regex": "^[6-9]\\d{9}$"}, "ask_prompt": {"en": "Your 10-digit mobile number?"}},
            {"key": "date", "label": {"en": "Date"}, "type": "date", "required": True, "validation": {"min_date": "today", "max_date": "today+30"}, "ask_prompt": {"en": "Which date?"}},
            {"key": "status", "label": {"en": "Status"}, "type": "enum", "options": ["Booked", "Cancelled", "Done"], "ask_prompt": None},
        ]})
    cfg = {"input_fields": ["full_name", "mobile_number", "date"], "steps": [
        {"type": "validate"},
        {"type": "check_rule", "rule": "weekday_allowed", "field": "date", "days": ["Mon", "Tue", "Wed", "Thu", "Fri"], "message": "Closed on {{date:DD MMM YYYY}}."},
        {"type": "check_duplicate", "where": {"mobile_number": "$mobile_number", "date": "$date", "status": ["Booked"]}},
        {"type": "generate_token", "format": "APP-{date:YYYYMMDD}-{seq:03}", "target_field": "reference_number", "scope": "{date}"},
        {"type": "insert_record", "set": {"status": "Booked"}}],
        "success_template": {"en": "Done. Your reference number is {{reference_number}}."},
        "rate_limit": {"per": "mobile_number", "max": 3, "window": "1d"}}
    body = {"name": "book_appointment", "type": "composite", "entity_id": ent["id"], "description": "Book an appointment for the user.", "config": cfg}
    # neither days nor source -> rejected; a bad weekday name -> rejected
    bad = {**cfg, "steps": [cfg["steps"][0], {k: v for k, v in cfg["steps"][1].items() if k != "days"}, *cfg["steps"][2:]]}
    assert (await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={**body, "config": bad})).status_code == 422
    bad2 = {**cfg, "steps": [cfg["steps"][0], {**cfg["steps"][1], "days": ["Funday"]}, *cfg["steps"][2:]]}
    assert (await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json={**body, "config": bad2})).status_code == 422
    r = await client.post(f"/api/admin/bots/{bot['id']}/actions", headers=h, json=body)
    assert r.status_code == 201, r.text
    url = f"/api/admin/actions/{r.json()['id']}/test"

    def next_wd(days: set[int]) -> date:
        d = date.today() + timedelta(days=1)
        while d.weekday() not in days:
            d += timedelta(days=1)
        return d
    args = {"full_name": "Asha Devi", "mobile_number": "9876543210"}
    sun = next_wd({6})
    r = (await client.post(url, headers=h, json={"args": {**args, "date": sun.isoformat()}, "dry_run": True})).json()
    assert r["status"] != "success" and r["message"] == f"Closed on {sun:%d %b %Y}."
    mon = next_wd({0})
    r = (await client.post(url, headers=h, json={"args": {**args, "date": mon.isoformat()}, "dry_run": True})).json()
    assert r["status"] == "success" and r["ref_code"] == f"APP-{mon:%Y%m%d}-001", r


def test_reference_format_hints_and_guard():
    """The status tool tells the model what a reference looks like; a phone number in its place is caught."""
    from app.engine.actions import ActionCtx, ref_example, ref_regex, reference_problem
    import re

    assert ref_example("ADM-{YYYY}-{seq:05}").endswith("-00001") and ref_example("ADM-{YYYY}-{seq:05}").startswith("ADM-20")
    assert re.fullmatch(ref_regex("VIS-{visit_date:YYYYMMDD}-{seq:03}"), "vis-20261215-001", re.I)
    ent = {"id": "e1", "key": "enquiry", "label": {"en": "Enquiry"}, "fields": [
        {"key": "enquiry_no", "type": "token", "label": {"en": "Enquiry number"}},
        {"key": "phone", "type": "phone", "label": {"en": "Phone"}}]}
    act = {"name": "check", "type": "lookup_record", "entity_id": "e1", "config": {"verify_field": "phone"}, "_ref_format": "ADM-{YYYY}-{seq:05}"}
    ac = ActionCtx(s=None, org_id=None, bot_id=None, action=act, entities_by_id={"e1": ent})
    for bad in ({"ref_code": "7267860870", "phone": "7267860870"}, {"ref_code": "", "phone": "7267860870"}, {"ref_code": "12345", "phone": "1"}):
        p = reference_problem(ac, bad)
        assert p and p["status"] == "need_reference" and "Enquiry number" in p["message"] and "ADM-" in p["message"], bad
    assert reference_problem(ac, {"ref_code": "adm-2026-00002", "phone": "7267860870"}) is None
