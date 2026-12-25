"""Super admin platform console: overview, organizations (suspend/delete), bots (pause), activity log;
and self-service organization creation for signed-in users."""

from uuid import UUID

from sqlalchemy import func, select

from app.db import session_scope

URL = "/api/admin/auth/signup"


async def signup(client, uniq, org="Platform Test Org"):
    b = {"full_name": "Kiran Das", "email": f"{uniq('p')}@platform.test", "password": "Str0ngPass!", "org_name": org,
         "bot_name": "Front Desk", "template": None}
    out = (await client.post(URL, json=b)).json()
    return b, out, {"Authorization": f"Bearer {out['access_token']}"}


async def test_platform_endpoints_are_super_admin_only(client, uniq):
    _, out, h = await signup(client, uniq)
    for path in ("/platform/stats", "/platform/orgs", "/platform/bots", "/platform/activity"):
        assert (await client.get(f"/api/admin{path}", headers=h)).status_code == 403, path
    assert (await client.patch(f"/api/admin/platform/orgs/{out['org_id']}", json={"status": "suspended"}, headers=h)).status_code == 403


async def test_overview_orgs_and_bots_lists(client, api, uniq):
    b, out, _ = await signup(client, uniq, org="Lotus Eye Care")
    sh = await api.super_headers()
    st = (await client.get("/api/admin/platform/stats", headers=sh)).json()
    assert st["users"] >= 2 and st["orgs"] >= 1 and st["bots"] >= 1 and st["signups_7d"] >= 1

    [org] = (await client.get("/api/admin/platform/orgs", params={"q": "Lotus Eye"}, headers=sh)).json()["items"]
    assert org["id"] == out["org_id"] and org["status"] == "active" and org["members"] == 1 and org["bots"] == 1
    assert org["owners"] == [b["email"]]
    # Searching by the owner's email finds the org too.
    assert (await client.get("/api/admin/platform/orgs", params={"q": b["email"]}, headers=sh)).json()["total"] == 1

    bots = (await client.get("/api/admin/platform/bots", params={"org_id": out["org_id"]}, headers=sh)).json()["items"]
    assert [(x["id"], x["org_name"], x["status"], x["published"]) for x in bots] == [(out["bot_id"], "Lotus Eye Care", "draft", False)]
    # A never-published bot cannot be set live from here.
    r = await client.patch(f"/api/admin/platform/bots/{out['bot_id']}", json={"status": "live"}, headers=sh)
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_published"
    r = await client.patch(f"/api/admin/platform/bots/{out['bot_id']}", json={"status": "paused"}, headers=sh)
    assert r.status_code == 200 and r.json()["status"] == "paused"


async def test_suspend_blocks_members_and_resume_restores(client, api, uniq):
    _, out, h = await signup(client, uniq)
    sh = await api.super_headers()
    oh = h | {"X-Org-Id": out["org_id"]}
    assert (await client.get("/api/admin/bots", headers=oh)).status_code == 200

    r = await client.patch(f"/api/admin/platform/orgs/{out['org_id']}", json={"status": "suspended"}, headers=sh)
    assert r.status_code == 200 and r.json()["status"] == "suspended"
    r = await client.get("/api/admin/bots", headers=oh)
    assert r.status_code == 403 and r.json()["error"]["code"] == "org_suspended"
    me = (await client.get("/api/admin/auth/me", headers=h)).json()
    assert me["memberships"][0]["org_status"] == "suspended"
    # The super admin can still look inside.
    assert (await client.get("/api/admin/bots", headers=sh | {"X-Org-Id": out["org_id"]})).status_code == 200

    await client.patch(f"/api/admin/platform/orgs/{out['org_id']}", json={"status": "active"}, headers=sh)
    assert (await client.get("/api/admin/bots", headers=oh)).status_code == 200


async def test_suspended_org_bot_stops_answering(client, api, uniq):
    org_id, h = await api.org_admin("susp", uniq)
    bot = await api.hospital(h)
    await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)
    from tests.test_phase4_public import SITE

    key = (await client.post(f"/api/admin/bots/{bot['id']}/api-keys", json={"kind": "public_widget", "allowed_origins": [SITE]}, headers=h)).json()
    kh = {"X-Bot-Key": key["key"], "Origin": SITE}
    assert (await client.get(f"/api/v1/bots/{bot['slug']}/config", headers=kh)).status_code == 200
    sh = await api.super_headers()
    await client.patch(f"/api/admin/platform/orgs/{org_id}", json={"status": "suspended"}, headers=sh)
    r = await client.get(f"/api/v1/bots/{bot['slug']}/config", headers=kh)
    assert r.status_code == 404 and r.json()["error"]["code"] == "bot_unavailable"


async def test_activity_log_names_actor_org_and_target(client, api, uniq):
    b, out, h = await signup(client, uniq, org="Activity Org")
    sh = await api.super_headers()
    await client.post("/api/admin/auth/login", json={"email": b["email"], "password": "wrong-Pass1"})

    rows = (await client.get("/api/admin/platform/activity", params={"q": b["email"]}, headers=sh)).json()["items"]
    acts = {r["action"]: r for r in rows}
    assert {"auth.signup", "org.create", "bot.create", "auth.login", "auth.login_failed"} <= set(acts)
    assert acts["bot.create"]["actor_email"] == b["email"] and acts["bot.create"]["org_name"] == "Activity Org"
    assert acts["bot.create"]["target_label"] == "Front Desk"
    assert acts["auth.login_failed"]["diff"]["reason"] == "wrong password"

    failed = (await client.get("/api/admin/platform/activity", params={"failed": True, "q": b["email"]}, headers=sh)).json()["items"]
    assert failed and all("failed" in r["action"] for r in failed)
    only_bots = (await client.get("/api/admin/platform/activity", params={"category": "bot", "org_id": out["org_id"]}, headers=sh)).json()
    assert only_bots["total"] >= 1 and all(r["action"].startswith("bot.") for r in only_bots["items"])

    # Org admins see their own org's log with names, and the super admin appears as "Platform admin".
    await client.patch(f"/api/admin/platform/bots/{out['bot_id']}", json={"status": "paused"}, headers=sh)
    org_log = (await client.get("/api/admin/audit-logs", headers=h | {"X-Org-Id": out["org_id"]})).json()["items"]
    pause = next(r for r in org_log if r["action"] == "bot.pause")
    assert pause["actor_email"] is None and pause["actor_name"] == "Platform admin"
    assert next(r for r in org_log if r["action"] == "bot.create")["actor_email"] == b["email"]


async def test_delete_org_needs_slug_and_keeps_log(client, api, uniq):
    _, out, h = await signup(client, uniq, org="Delete Me Org")
    sh = await api.super_headers()
    slug = (await client.get("/api/admin/auth/me", headers=h)).json()["memberships"][0]["org_slug"]
    r = await client.delete(f"/api/admin/platform/orgs/{out['org_id']}", params={"confirm": "wrong"}, headers=sh)
    assert r.status_code == 400
    assert (await client.delete(f"/api/admin/platform/orgs/{out['org_id']}", params={"confirm": slug}, headers=sh)).status_code == 204
    assert (await client.get("/api/admin/platform/orgs", params={"q": "Delete Me Org"}, headers=sh)).json()["total"] == 0
    log = (await client.get("/api/admin/platform/activity", params={"org_id": out["org_id"], "category": "org"}, headers=sh)).json()["items"]
    assert log[0]["action"] == "org.delete" and log[0]["diff"]["bots"] == ["Front Desk"] and log[0]["org_name"] == "Delete Me Org"


async def test_signed_in_user_can_create_another_org(client, uniq, monkeypatch):
    _, out, h = await signup(client, uniq)
    r = await client.post("/api/admin/orgs", json={"name": "Second Branch", "slug": uniq("second")}, headers=h)
    assert r.status_code == 201, r.text
    me = (await client.get("/api/admin/auth/me", headers=h)).json()
    assert {m["org_name"]: m["role"] for m in me["memberships"]}["Second Branch"] == "org_admin"

    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "signup_enabled", False)
    assert (await client.post("/api/admin/orgs", json={"name": "Third", "slug": uniq("third")}, headers=h)).status_code == 403


async def test_delete_bot_with_reference_fields(api, client, uniq):
    """A hospital bot has reference fields (doctor -> department); deleting it must cascade cleanly (decision 88)."""
    from app.models import Bot, Entity, EntityField

    org, h = await api.org_admin("delbot", uniq)
    bot = await api.hospital(h)
    async with session_scope(bypass=True) as s:
        refs = await s.scalar(select(func.count()).select_from(EntityField).join(Entity, Entity.id == EntityField.entity_id)
                              .where(Entity.bot_id == UUID(bot["id"]), EntityField.ref_entity_id.is_not(None)))
    assert refs, "the hospital template should have reference fields"
    r = await client.delete(f"/api/admin/bots/{bot['id']}", headers=h)
    assert r.status_code == 204, r.text
    async with session_scope(bypass=True) as s:
        assert await s.get(Bot, UUID(bot["id"])) is None
        assert not await s.scalar(select(func.count()).select_from(Entity).where(Entity.bot_id == UUID(bot["id"])))
