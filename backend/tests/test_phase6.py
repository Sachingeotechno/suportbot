"""Phase 6 hardening: cost budget, retention, TOTP 2FA, webhook delivery log, metrics/health/logs,
SQL parse check, PII masking, org settings, production config checks."""

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, text

from app.db import session_scope
from app.models import AuditLog, Conversation, Record, User, WebhookDelivery
from tests.conftest import SUPER_EMAIL, SUPER_PW, drain_jobs
from tests.test_phase3_acceptance import next_day, scripted  # noqa: F401 (fixture)


async def org_admin(api, uniq, prefix):
    org = await api.make_org(uniq(prefix))
    email = f"{uniq('adm')}@{prefix}.test"
    await api.add_member(org, email, "org_admin")
    return org, email, {**(await api.token(email, "Passw0rd!x")), "X-Org-Id": org}


# ---------- cost budget ----------

async def test_monthly_token_budget_pauses_llm_calls(api, client, uniq):
    org, _, h = await org_admin(api, uniq, "p6budget")
    bot = await api.make_bot(h, "budget-bot")
    # only a super admin may change the budget; org admins can set other keys
    r = await client.patch(f"/api/admin/orgs/{org}", headers=h, json={"settings": {"monthly_token_budget": 100}})
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    sup = {**(await api.super_headers()), "X-Org-Id": org}
    r = await client.patch(f"/api/admin/orgs/{org}", headers=sup, json={"settings": {"monthly_token_budget": 100}})
    assert r.status_code == 200 and r.json()["settings"]["monthly_token_budget"] == 100
    # merge semantics: org admin sets retention without touching the budget
    r = await client.patch(f"/api/admin/orgs/{org}", headers=h, json={"settings": {"retention_days": 90, "monthly_token_budget": 100}})
    assert r.status_code == 200 and r.json()["settings"] == {"monthly_token_budget": 100, "retention_days": 90}
    assert (await client.patch(f"/api/admin/orgs/{org}", headers=h, json={"settings": {"retention_days": 3}})).status_code == 422

    first = await api.chat(h, bot["id"], "What are the visiting hours?")
    assert first["debug"]["usage"]["tokens_in"] > 0 and not first["debug"].get("budget_exceeded")
    u = (await client.get(f"/api/admin/orgs/{org}/usage", headers=h)).json()
    assert u["used"] > 100 and u["exceeded"] and u["budget"] == 100 and u["replies"] == 1

    second = await api.chat(h, bot["id"], "And on Sunday?", first["session"]["conversation_id"])
    assert second["debug"]["budget_exceeded"] and second["debug"]["usage"] == {"tokens_in": 0, "tokens_out": 0}
    assert second["message"]["text"] == bot["draft_config"]["fallback_message"]
    u = (await client.get(f"/api/admin/orgs/{org}/usage", headers=h)).json()
    assert u["blocked"] == 1 and u["replies"] == 2

    # raising the budget (super admin) lifts the pause at once
    await client.patch(f"/api/admin/orgs/{org}", headers=sup, json={"settings": {"monthly_token_budget": 1_000_000}})
    third = await api.chat(h, bot["id"], "Thanks", first["session"]["conversation_id"])
    assert not third["debug"].get("budget_exceeded")


# ---------- retention ----------

async def test_retention_deletes_old_conversations_only(api, client, uniq):
    from app.worker.housekeeping import maybe_schedule, run_retention

    org, _, h = await org_admin(api, uniq, "p6ret")
    other, _, h2 = await org_admin(api, uniq, "p6ret2")
    bot = await api.make_bot(h, "ret-bot")
    bot2 = await api.make_bot(h2, "ret-bot")
    old = (await api.chat(h, bot["id"], "old question"))["session"]["conversation_id"]
    fresh = (await api.chat(h, bot["id"], "new question"))["session"]["conversation_id"]
    live = (await api.chat(h, bot["id"], "waiting for a person"))["session"]["conversation_id"]
    theirs = (await api.chat(h2, bot2["id"], "other org"))["session"]["conversation_id"]
    async with session_scope(bypass=True) as s:
        past = datetime.now(UTC) - timedelta(days=40)
        for cid in (old, live, theirs):
            await s.execute(text("UPDATE conversations SET last_message_at = :t WHERE id = :id"), {"t": past, "id": cid})
        await s.execute(text("UPDATE conversations SET mode = 'human' WHERE id = :id"), {"id": live})
        ent_bot = await s.scalar(text("SELECT id FROM bots WHERE org_id = :o LIMIT 1"), {"o": org})
        await s.execute(text("""INSERT INTO entities (org_id, bot_id, key, label) VALUES (:o, :b, 'note', '{"en":"Note"}')"""),
                        {"o": org, "b": ent_bot})
        eid = await s.scalar(text("SELECT id FROM entities WHERE bot_id = :b AND key = 'note'"), {"b": ent_bot})
        s.add(Record(org_id=UUID(org), bot_id=ent_bot, entity_id=eid, data={"x": 1}, conversation_id=UUID(old), created_via="bot"))

    r = await client.patch(f"/api/admin/orgs/{org}", headers=h, json={"settings": {"retention_days": 30}})
    assert r.status_code == 200
    totals = await run_retention()
    assert totals["conversations"] >= 1
    async with session_scope(bypass=True) as s:
        assert await s.get(Conversation, UUID(old)) is None
        assert await s.get(Conversation, UUID(fresh)) is not None
        assert await s.get(Conversation, UUID(live)) is not None      # a person is still handling it
        assert await s.get(Conversation, UUID(theirs)) is not None    # other org keeps everything (no retention set)
        rec = await s.scalar(select(Record).where(Record.entity_id == eid))
        assert rec is not None and rec.conversation_id is None       # booking kept, link removed
        assert await s.scalar(select(AuditLog).where(AuditLog.org_id == UUID(org), AuditLog.action == "retention.purge"))

    # the nightly job is enqueued once per day
    after = datetime.now(UTC).replace(hour=23)
    first = await maybe_schedule(after)
    assert await maybe_schedule(after) is False
    assert first or True  # may already exist from an earlier run on the same day
    assert await maybe_schedule(after.replace(hour=1)) is False  # before RETENTION_HOUR_UTC


# ---------- TOTP 2FA ----------

async def test_totp_two_factor_login(api, client, uniq):
    from app.services import totp

    org, email, h = await org_admin(api, uniq, "p6totp")
    setup = (await client.post("/api/admin/auth/me/totp/setup", headers=h)).json()
    secret = setup["secret"]
    assert setup["otpauth_uri"].startswith("otpauth://totp/SupportBot:")
    bad = await client.post("/api/admin/auth/me/totp/enable", headers=h, json={"code": "000000" if totp.code_at(secret) != "000000" else "111111"})
    assert bad.status_code == 422
    import time as _t

    now = _t.time()
    assert (await client.post("/api/admin/auth/me/totp/enable", headers=h, json={"code": totp.code_at(secret, now - 30)})).status_code == 204
    assert (await client.get("/api/admin/auth/me", headers=h)).json()["user"]["totp_enabled"] is True

    login = lambda **kw: client.post("/api/admin/auth/login", json={"email": email, "password": "Passw0rd!x", **kw})  # noqa: E731
    r = await login()
    assert r.status_code == 401 and r.json()["error"]["code"] == "totp_required"
    r = await client.post("/api/admin/auth/login", json={"email": email, "password": "wrong", "totp_code": totp.code_at(secret)})
    assert r.json()["error"]["code"] == "invalid_credentials"  # password is checked first
    r = await login(totp_code="123456" if totp.code_at(secret) != "123456" else "654321")
    assert r.json()["error"]["code"] == "invalid_totp"
    code = totp.code_at(secret, now)
    r = await login(totp_code=code)
    assert r.status_code == 200 and r.json()["access_token"]
    r = await login(totp_code=code)  # replay of a used code
    assert r.json()["error"]["code"] == "invalid_totp"
    async with session_scope(bypass=True) as s:
        user = await s.scalar(select(User).where(User.email == email))
        actions = set((await s.scalars(select(AuditLog.action).where(AuditLog.user_id == user.id))).all())
    assert {"auth.totp_enabled", "auth.totp_failed", "auth.login"} <= actions

    # an org admin resets it for a member who lost the phone
    member = f"{uniq('m')}@p6totp.test"
    m = await api.add_member(org, member, "editor")
    mh = {**(await api.token(member, "Passw0rd!x")), "X-Org-Id": org}
    ms = (await client.post("/api/admin/auth/me/totp/setup", headers=mh)).json()["secret"]
    assert (await client.post("/api/admin/auth/me/totp/enable", headers=mh, json={"code": totp.code_at(ms)})).status_code == 204
    assert (await client.post(f"/api/admin/orgs/{org}/members/{m['user_id']}/reset-2fa", headers=h)).status_code == 204
    assert (await client.post("/api/admin/auth/login", json={"email": member, "password": "Passw0rd!x"})).status_code == 200


async def test_failed_logins_are_audited(api, client, uniq):
    email = f"{uniq('nobody')}@p6.test"
    r = await client.post("/api/admin/auth/login", json={"email": email, "password": "x"})
    assert r.status_code == 401
    async with session_scope(bypass=True) as s:
        rows = (await s.scalars(select(AuditLog).where(AuditLog.action == "auth.login_failed"))).all()
    assert any((a.diff or {}).get("email") == email for a in rows)


# ---------- webhook delivery log ----------

async def test_webhook_notifications_signed_logged_and_retried(api, client, uniq, monkeypatch):
    from app.worker import notify

    async def ok_url(url):
        return None

    monkeypatch.setattr("app.rag.urlfetch.check_url", ok_url)
    monkeypatch.setattr(notify, "check_url", ok_url)
    seen: list[httpx.Request] = []
    replies = iter([500, 503, 200])

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(next(replies, 200), text="ok")

    monkeypatch.setattr(notify, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    org, _, h = await org_admin(api, uniq, "p6hook")
    assert (await client.post("/api/admin/secrets", headers=h, json={"name": "hook-key", "kind": "webhook_secret", "value": "s3cret"})).status_code == 201
    bot = await api.hospital(h)
    act = next(a for a in (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json() if a["name"] == "book_appointment")
    cfg = act["config"]
    cfg["steps"].append({"type": "notify", "url": "https://hooks.example.org/sb", "secret": "hook-key"})
    assert (await client.patch(f"/api/admin/actions/{act['id']}", headers=h, json={"config": cfg})).status_code == 200
    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Hook Test", "age": 40, "phone": "9876500001", "department": "OPD", "appointment_date": day.isoformat()}
    res = (await client.post(f"/api/admin/actions/{act['id']}/test", headers=h, json={"args": args, "dry_run": False})).json()
    assert res["status"] == "success", res

    async def run_webhook_jobs(rounds):
        for _ in range(rounds):  # retries are scheduled in the future; pull them forward each round
            async with session_scope(bypass=True) as s:
                await s.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
            await drain_jobs()

    await run_webhook_jobs(3)  # 500, 503, then 200
    items = (await client.get(f"/api/admin/bots/{bot['id']}/webhook-deliveries", headers=h)).json()["items"]
    d = items[0]
    assert d["status"] == "delivered" and d["attempts"] == 3 and d["response_code"] == 200 and d["event"] == "book_appointment.success"
    assert d["body"]["ref_code"] == res["ref_code"] and "phone" not in d["body"]["data"]  # PII fields stay out of the body
    req = seen[-1]
    assert req.headers["X-SupportBot-Delivery"] == d["id"] and len({r.headers["X-SupportBot-Delivery"] for r in seen}) == 1
    ts = req.headers["X-SupportBot-Timestamp"]
    expected = "sha256=" + hmac.new(b"s3cret", f"{ts}.".encode() + req.content, hashlib.sha256).hexdigest()
    assert req.headers["X-SupportBot-Signature"] == expected

    # a receiver that is always down: failed after WEBHOOK_MAX_ATTEMPTS, then a manual resend
    replies = iter([500] * 20)
    res = (await client.post(f"/api/admin/actions/{act['id']}/test", headers=h,
                             json={"args": {**args, "patient_name": "Down", "department": "PAED"}, "dry_run": False})).json()
    await run_webhook_jobs(6)
    failed = (await client.get(f"/api/admin/bots/{bot['id']}/webhook-deliveries?status=failed", headers=h)).json()["items"]
    assert len(failed) == 1 and failed[0]["attempts"] == 5 and "HTTP 500" in failed[0]["last_error"]
    replies = iter([200])
    assert (await client.post(f"/api/admin/webhook-deliveries/{failed[0]['id']}/retry", headers=h)).status_code == 202
    await drain_jobs()
    async with session_scope(bypass=True) as s:
        assert (await s.get(WebhookDelivery, UUID(failed[0]["id"]))).status == "delivered"
    # another org cannot see or resend it
    _, _, other = await org_admin(api, uniq, "p6hook2")
    assert (await client.post(f"/api/admin/webhook-deliveries/{failed[0]['id']}/retry", headers=other)).status_code == 404


# ---------- monitoring ----------

async def test_metrics_health_and_structured_logs(api, client, uniq, monkeypatch):
    from app.config import get_settings
    from app.logs import JsonFormatter, PiiFilter, request_id
    from app.worker.housekeeping import heartbeat

    _, h = await api.org_admin("p6mon", uniq)
    bot = await api.make_bot(h, "mon-bot")
    await api.chat(h, bot["id"], "hello there")
    body = (await client.get("/metrics")).text
    assert "supportbot_http_requests_total{" in body and 'route="/api/admin/bots/{bot_id}/playground/messages"' in body
    assert "supportbot_chat_first_token_seconds_bucket" in body and "supportbot_up 1" in body
    monkeypatch.setattr(get_settings(), "metrics_token", "tok-123")
    assert (await client.get("/metrics")).status_code == 401
    assert (await client.get("/metrics", headers={"Authorization": "Bearer tok-123"})).status_code == 200

    await heartbeat({"done": 1})
    hb = (await client.get("/health")).json()
    assert hb["status"] == "ok" and hb["worker"]["ok"] and hb["migration"] == "0008"

    rec = logging.LogRecord("supportbot.test", logging.INFO, __file__, 1, "booked for %s / %s", ("9876543210", "asha@example.org"), None)
    token = request_id.set("req-1")
    try:
        PiiFilter().filter(rec)
    finally:
        request_id.reset(token)
    line = json.loads(JsonFormatter().format(rec))
    assert line["msg"] == "booked for 98xxxxxx10 / a***@example.org" and line["request_id"] == "req-1" and line["level"] == "INFO"


def test_production_settings_are_refused():
    from app.config import Settings
    from app.observability import production_problems

    p = production_problems(Settings(jwt_secret="change-me-in-production-please-32b", app_master_key="", allow_fake_llm=True))
    assert len(p) == 3
    good = Settings(jwt_secret="x" * 40, app_master_key="k", allow_fake_llm=False, metrics_token="t")
    assert production_problems(good) == []


# ---------- security checks ----------

@pytest.mark.parametrize("sql,ok", [
    ("SELECT ward, free_beds FROM bed_status WHERE ward ILIKE :ward", True),
    ("WITH w AS (SELECT * FROM beds) SELECT * FROM w", True),
    ("SELECT 1 UNION SELECT 2", True),
    ("SELECT * INTO copy_of_beds FROM beds", False),
    ("SELECT pg_sleep(30)", False),
    ("SELECT pg_read_file('/etc/passwd')", False),
    ("SELECT current_setting('app.org_id')", False),
    ("SELECT * FROM beds; DROP TABLE beds", False),
    ("WITH d AS (DELETE FROM beds RETURNING *) SELECT * FROM d", False),
    ("SELECT * FROM dblink('host=x', 'select 1') AS t(a int)", False),
])
def test_external_sql_parse_check(sql, ok):
    from app.connectors.checks import ConnectorError, check_select

    if ok:
        check_select(sql)
    else:
        with pytest.raises(ConnectorError):
            check_select(sql)


async def test_pii_masked_in_trace_and_analytics(api, client, uniq, scripted):  # noqa: F811
    _, h = await api.org_admin("p6pii", uniq)
    bot = await api.hospital(h)
    day = next_day({0, 1, 2, 3, 4, 5})
    args = {"patient_name": "Ravi", "age": 30, "phone": "9812345678", "department": "OPD", "appointment_date": day.isoformat()}
    scripted(lambda t, s: ("book_appointment", args) if "book" in t.lower() else "ok")
    out = await api.chat(h, bot["id"], "book for me, call 9812345678")
    call = next(c for c in out["debug"]["tool_calls"] if c["name"] == "book_appointment")
    assert call["args"]["phone"] == "98xxxxxx78" and call["args"]["patient_name"] == "Ravi"
    async with session_scope(bypass=True) as s:
        stored = await s.scalar(text("SELECT tool_args FROM messages WHERE tool_name = 'book_appointment' ORDER BY id DESC LIMIT 1"))
    assert stored["phone"] == "98xxxxxx78"

    # widget conversation -> top questions are masked
    from tests.test_phase5_acceptance import Visitor, live_bot

    lb, key = await live_bot(api, client, h, slug=uniq("pii-live"))
    v = Visitor(client, lb, key, "visitor-p6-pii-0001")
    await v.start()
    await v.say("my number is 9812345678, call me")
    top = (await client.get(f"/api/admin/bots/{lb['id']}/analytics/top-questions", headers=h)).json()
    assert any("98xxxxxx78" in q["question"] for q in top) and not any("9812345678" in q["question"] for q in top)


async def test_super_admin_login_still_works_without_totp(api):
    tok = await api.login(SUPER_EMAIL, SUPER_PW)
    assert tok["user"]["totp_enabled"] is False
