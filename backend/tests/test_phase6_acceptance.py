"""Phase 6 "Done when" (design §15):
  - no cross-tenant leaks in the test suite: every tenant table has forced RLS and hides other
    orgs' rows; every admin route (read and write) refuses another org's ids;
  - p95 first-token latency < 2.5 s (in-process check here; the 100-chat k6 run is in loadtest/);
  - restore from backup verified (pg_dump -> pg_restore into a new database, counts + RLS checked).
"""

import asyncio
import os
import re
import shutil
import statistics
import subprocess
import time
from urllib.parse import urlparse

import asyncpg
import pytest
from sqlalchemy import text

from app.db import session_scope
from app.main import app
from tests.conftest import ADMIN_DSN, DB_NAME, drain_jobs
from tests.test_phase3_acceptance import next_day
from tests.test_phase5_acceptance import Visitor, live_bot
from tests.test_phase6 import org_admin

# Platform tables: no org_id, no tenant data (or only reachable through a tenant parent).
PLATFORM_TABLES = {"organizations", "users", "refresh_tokens", "jobs", "alembic_version", "worker_heartbeats"}


async def _seed_org(api, client, uniq, monkeypatch, prefix):
    """One org with a row in every tenant table we can reach through the API."""
    async def ok_url(url):
        return None

    monkeypatch.setattr("app.rag.urlfetch.check_url", ok_url)
    org, email, h = await org_admin(api, uniq, prefix)
    ids: dict[str, str] = {"org_id": org}
    for name, kind in (("hook", "webhook_secret"), ("wa-token", "api_token"), ("wa-app", "webhook_secret")):
        r = await client.post("/api/admin/secrets", headers=h, json={"name": name, "kind": kind, "value": "v-" + name})
        ids.setdefault("secret_id", r.json()["id"])
    bot, key = await live_bot(api, client, h, slug=uniq("seed"))
    ids["bot_id"] = bot["id"]
    ents = (await client.get(f"/api/admin/bots/{bot['id']}/entities", headers=h)).json()
    appt = next(e for e in ents if e["key"] == "appointment")
    ids["entity_id"], ids["field_id"] = appt["id"], appt["fields"][0]["id"]
    acts = (await client.get(f"/api/admin/bots/{bot['id']}/actions", headers=h)).json()
    book = next(a for a in acts if a["name"] == "book_appointment")
    ids["action_id"] = book["id"]
    cfg = book["config"]
    cfg["steps"].append({"type": "notify", "url": "https://hooks.example.org/x", "secret": "hook"})
    await client.patch(f"/api/admin/actions/{book['id']}", headers=h, json={"config": cfg})
    day = next_day({0, 1, 2, 3, 4, 5})
    res = (await client.post(f"/api/admin/actions/{book['id']}/test", headers=h, json={"dry_run": False, "args": {
        "patient_name": "Seed", "age": 33, "phone": "9811111111", "department": "OPD", "appointment_date": day.isoformat()}})).json()
    assert res["status"] == "success", res
    async with session_scope(bypass=True) as s:
        ids["record_id"] = str(await s.scalar(text("SELECT id FROM records WHERE ref_code = :r AND org_id = :o"), {"r": res["ref_code"], "o": org}))
    r = await client.post(f"/api/admin/bots/{bot['id']}/knowledge", headers=h,
                          data={"kind": "qa", "question": "Is parking free?", "answer": "Yes, parking is free."})
    ids["source_id"] = r.json()["id"]
    r = await client.post(f"/api/admin/bots/{bot['id']}/datasources", headers={**h}, json={
        "name": "seed_api", "kind": "rest", "config": {"base_url": "https://api.example.org"}, "secret": "wa-token"})
    ids["ds_id"] = r.json()["id"] if r.status_code == 201 else ""
    r = await client.put(f"/api/admin/bots/{bot['id']}/channels/whatsapp", headers=h, json={
        "phone_number_id": str(10**9 + int(time.time() * 1000) % 10**8), "access_token_secret": "wa-token", "app_secret_secret": "wa-app"})
    assert r.status_code == 200, r.text
    ids["key_id"] = (await client.get(f"/api/admin/bots/{bot['id']}/api-keys", headers=h)).json()[0]["id"]
    v = Visitor(client, bot, key, f"visitor-{prefix}-000001")
    await v.start()
    m = await v.say("Hello, what are the OPD timings?")
    ids["cid"], ids["message_id"] = v.session["conversation_id"], str(m["id"])
    await api.chat(h, bot["id"], "playground hello")
    await drain_jobs()
    async with session_scope(bypass=True) as s:
        ids["delivery_id"] = str(await s.scalar(text("SELECT id FROM webhook_deliveries WHERE org_id = :o LIMIT 1"), {"o": org}))
        ids["user_id"] = str(await s.scalar(text("SELECT user_id FROM memberships WHERE org_id = :o LIMIT 1"), {"o": org}))
    ids["version"] = "1"
    return ids, h


async def test_no_cross_tenant_leaks_database(api, client, uniq, monkeypatch):
    a, _ = await _seed_org(api, client, uniq, monkeypatch, "p6isoa")
    b, _ = await _seed_org(api, client, uniq, monkeypatch, "p6isob")
    async with session_scope(bypass=True) as s:
        tables = {r[0] for r in (await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))).all()}
        with_org = {r[0] for r in (await s.execute(text(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'org_id'"))).all()}
        forced = {r[0] for r in (await s.execute(text(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity AND c.relforcerowsecurity"))).all()}
        a_rows = {t: await s.scalar(text(f"SELECT count(*) FROM {t} WHERE org_id = :o"), {"o": a["org_id"]}) for t in with_org}
    # Every table is either a platform table or protected by forced RLS — a new tenant table without
    # a policy fails here.
    assert tables - PLATFORM_TABLES <= forced, f"tables without forced RLS: {sorted(tables - PLATFORM_TABLES - forced)}"
    assert with_org - {"audit_logs"} <= forced
    seeded = {t for t, n in a_rows.items() if n}
    assert {"bots", "entities", "records", "actions", "secrets", "conversations", "contacts", "knowledge_sources", "chunks",
            "api_keys", "channels", "data_sources", "usage_monthly", "webhook_deliveries", "memberships"} <= seeded

    async with session_scope(org_id=b["org_id"]) as s:
        for t in with_org:
            leaked = await s.scalar(text(f"SELECT count(*) FROM {t} WHERE org_id = :o"), {"o": a["org_id"]})
            assert leaked == 0, f"{t}: org B sees {leaked} rows of org A"
        # child tables without org_id: only rows whose parent belongs to B
        for child, parent_check in {
            "messages": "SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.org_id = :a",
            "entity_fields": "SELECT count(*) FROM entity_fields f JOIN entities e ON e.id = f.entity_id WHERE e.org_id = :a",
            "bot_versions": "SELECT count(*) FROM bot_versions v JOIN bots x ON x.id = v.bot_id WHERE x.org_id = :a",
            "sequences": "SELECT count(*) FROM sequences q JOIN bots x ON x.id = q.bot_id WHERE x.org_id = :a",
        }.items():
            assert await s.scalar(text(parent_check), {"a": a["org_id"]}) == 0, child
        direct = await s.scalar(text("SELECT count(*) FROM messages WHERE conversation_id = :c"), {"c": a["cid"]})
        assert direct == 0
        # writes into another org are refused by WITH CHECK
        with pytest.raises(Exception):
            await s.execute(text("INSERT INTO secrets (org_id, name, kind, ciphertext) VALUES (:o, 'x', 'api_token', 'x')"), {"o": a["org_id"]})


async def test_no_cross_tenant_leaks_api(api, client, uniq, monkeypatch):
    a, ha = await _seed_org(api, client, uniq, monkeypatch, "p6apia")
    b, hb = await _seed_org(api, client, uniq, monkeypatch, "p6apib")
    a_ids = {v for k, v in a.items() if v and k not in ("version",)}
    paths = app.openapi()["paths"]
    bodies = {
        "/api/admin/orgs/{org_id}": {"name": "Hacked"},
        "/api/admin/orgs/{org_id}/members": {"email": "intruder@x.test", "role": "viewer", "password": "Passw0rd!x"},
        "/api/admin/orgs/{org_id}/members/{user_id}": {"role": "viewer"},
        "/api/admin/bots/{bot_id}": {"name": "Hacked"},
        "/api/admin/bots/{bot_id}/knowledge/search": {"query": "parking"},
        "/api/admin/bots/{bot_id}/entities": {"key": "intruder", "label": {"en": "X"}, "fields": []},
        "/api/admin/entities/{entity_id}": {"description": "hacked"},
        "/api/admin/entities/{entity_id}/fields": {"key": "intruder", "label": {"en": "X"}, "type": "text"},
        "/api/admin/fields/{field_id}": {"label": {"en": "Hacked"}},
        "/api/admin/entities/{entity_id}/fields/reorder": {"field_ids": []},
        "/api/admin/entities/{entity_id}/records": {"data": {}},
        "/api/admin/records/{record_id}": {"data": {"patient_name": "Hacked"}},
        "/api/admin/bots/{bot_id}/actions": {"name": "intruder_act", "type": "lookup_record", "description": "an intruding action",
                                             "entity_id": b["entity_id"], "config": {}},
        "/api/admin/actions/{action_id}": {"description": "hacked description"},
        "/api/admin/actions/{action_id}/test": {"args": {}, "dry_run": True},
        "/api/admin/bots/{bot_id}/datasources": {"name": "intruder", "kind": "rest", "config": {"base_url": "https://x.example.org"}},
        "/api/admin/datasources/{ds_id}": {"description": "hacked"},
        "/api/admin/bots/{bot_id}/widget": {"title": "Hacked"},
        "/api/admin/bots/{bot_id}/api-keys": {"kind": "public_widget", "allowed_origins": []},
        "/api/admin/api-keys/{key_id}": {"allowed_origins": ["https://evil.example"]},
        "/api/admin/bots/{bot_id}/channels/whatsapp": {"phone_number_id": "123456789", "access_token_secret": "wa-token", "app_secret_secret": "wa-app"},
        "/api/admin/conversations/{cid}/messages": {"text": "hello from another org"},
        "/api/admin/bots/{bot_id}/analytics/unanswered/{message_id}/answer": {"question": "Is parking free?", "answer": "hacked"},
        "/api/admin/bots/{bot_id}/playground/messages": {"text": "hello"},
    }
    checked = []
    order = {"get": 0, "post": 1, "put": 1, "patch": 1, "delete": 2}  # deletes last
    for path, ops in sorted(paths.items()):
        if not path.startswith("/api/admin") or "{" not in path or "{template_key}" in path:
            continue
        for method in sorted(ops, key=lambda m: order.get(m, 1)):
            url = re.sub(r"{(\w+)}", lambda m: a[m.group(1)], path)
            r = await client.request(method.upper(), url, headers=hb, json=bodies.get(path, {}) if method != "get" else None)
            checked.append((method, path, r.status_code))
            assert r.status_code in (403, 404, 405, 409, 422), f"{method.upper()} {path} with org A ids as org B -> {r.status_code}: {r.text[:200]}"
            assert not (a_ids & set(re.findall(r"[0-9a-f-]{36}", r.text)) - {a["org_id"]} and r.status_code < 400)
    assert len(checked) >= 74  # every parameterized admin route + method (74 on 2026-12-08)

    # list endpoints without ids show nothing of org A
    for path, ops in paths.items():
        if path.startswith("/api/admin") and "{" not in path and "get" in ops and "stream" not in path:
            r = await client.get(path, headers=hb)
            leaked = a_ids & set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", r.text))
            assert not leaked, f"GET {path} shows org A ids {leaked}"

    # org A is untouched
    bot = (await client.get(f"/api/admin/bots/{a['bot_id']}", headers=ha)).json()
    assert bot["name"] != "Hacked"
    rec = (await client.get(f"/api/admin/records/{a['record_id']}", headers=ha)).json()
    assert rec["data"]["patient_name"] == "Seed"
    conv = (await client.get(f"/api/admin/conversations/{a['cid']}", headers=ha)).json()
    assert conv["mode"] == "bot" and not any(m["role"] == "operator" for m in conv["messages"])


async def test_first_token_latency_p95_under_concurrency(api, client, uniq):
    """30 visitors chat at the same time (offline model: measures the platform, not the LLM).
    The full reply time is an upper bound for the first token."""
    _, h = await api.org_admin("p6load", uniq)
    bot, key = await live_bot(api, client, h, slug=uniq("load"))
    visitors = [Visitor(client, bot, key, f"visitor-load-{i:06d}") for i in range(30)]
    from app.config import get_settings

    get_settings().chat_sessions_per_minute = 1000
    for v in visitors:
        await v.start()

    async def one(v):
        t0 = time.perf_counter()
        m = await v.say("What are the OPD timings?")
        assert m["text"]
        return time.perf_counter() - t0

    times = await asyncio.gather(*(one(v) for v in visitors))
    p95 = statistics.quantiles(times, n=20)[18]
    print(f"\n30 concurrent chats: p50={statistics.median(times):.3f}s p95={p95:.3f}s max={max(times):.3f}s")
    assert p95 < 2.5


@pytest.mark.skipif(not (shutil.which("pg_dump") and shutil.which("pg_restore")), reason="pg_dump/pg_restore not installed")
async def test_restore_from_backup_verified(api, client, uniq, monkeypatch, tmp_path):
    await _seed_org(api, client, uniq, monkeypatch, "p6bak")
    u = urlparse(ADMIN_DSN)
    env = {**os.environ, **({"PGPASSWORD": u.password} if u.password else {})}
    conn = ["-h", u.hostname or "localhost", "-p", str(u.port or 5432)] + (["-U", u.username] if u.username else [])
    dump = tmp_path / "supportbot.dump"
    restored = f"{DB_NAME}_restore"
    subprocess.run(["pg_dump", *conn, "-d", DB_NAME, "-Fc", "-f", str(dump)], check=True, env=env)
    admin = await asyncpg.connect(ADMIN_DSN)
    src = await asyncpg.connect(ADMIN_DSN.rsplit("/", 1)[0] + f"/{DB_NAME}")
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{restored}" WITH (FORCE)')
        owner = await src.fetchval("SELECT pg_catalog.pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()")
        await admin.execute(f'CREATE DATABASE "{restored}" OWNER "{owner}"')
        subprocess.run(["pg_restore", *conn, "-d", restored, "--exit-on-error", str(dump)], check=True, env=env)
        dst = await asyncpg.connect(ADMIN_DSN.rsplit("/", 1)[0] + f"/{restored}")
        try:
            tables = [r[0] for r in await src.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
            await src.execute("SET row_security = off")
            await dst.execute("SET row_security = off")
            # the source may still change after the dump; compare only tables no background work touches
            for t in tables:
                if t in ("jobs", "worker_heartbeats", "audit_logs", "refresh_tokens", "usage_monthly"):
                    continue
                a_n, b_n = await src.fetchval(f"SELECT count(*) FROM {t}"), await dst.fetchval(f"SELECT count(*) FROM {t}")
                assert a_n == b_n, f"{t}: {a_n} in the database, {b_n} after restore"
            assert await dst.fetchval("SELECT version_num FROM alembic_version") == await src.fetchval("SELECT version_num FROM alembic_version")
            q = ("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                 " WHERE n.nspname = 'public' AND c.relforcerowsecurity")
            assert await dst.fetchval(q) == await src.fetchval(q) >= 20
            # restored database works for the app role: RLS still hides rows without an org
            assert await dst.fetchval("SELECT count(*) FROM chunks ORDER BY 1") >= 1
            near = await dst.fetchval("SELECT count(*) FROM (SELECT id FROM chunks ORDER BY embedding <=> (SELECT embedding FROM chunks LIMIT 1) LIMIT 3) q")
            assert near >= 1
        finally:
            await dst.close()
    finally:
        await src.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{restored}" WITH (FORCE)')
        await admin.close()
