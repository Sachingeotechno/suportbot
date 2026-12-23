import uuid

from sqlalchemy import text

from app.db import session_scope


async def test_bot_crud_and_defaults(api, client, uniq):
    _, h = await api.org_admin("crud", uniq)
    bot = await api.make_bot(h, "asha")
    cfg = bot["draft_config"]
    assert cfg["llm"]["provider"] == "fake" and cfg["rag"]["top_k"] == 5 and cfg["timezone"] == "Asia/Kolkata"
    assert bot["status"] == "draft" and bot["published_version"] is None and bot["has_unpublished_changes"]

    # Partial config update deep-merges.
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"name": "Asha", "config": {"llm": {"temperature": 0.5}, "greeting": {"en": "Hi!"}}}, headers=h)
    assert r.status_code == 200, r.text
    c = r.json()["draft_config"]
    assert c["llm"]["temperature"] == 0.5 and c["llm"]["provider"] == "fake" and c["greeting"] == {"en": "Hi!"}

    lst = (await client.get("/api/admin/bots", headers=h)).json()
    assert lst["total"] == 1 and lst["items"][0]["name"] == "Asha"

    assert (await client.post("/api/admin/bots", json={"name": "Dup", "slug": "asha"}, headers=h)).status_code == 409
    assert (await client.delete(f"/api/admin/bots/{bot['id']}", headers=h)).status_code == 204
    assert (await client.get(f"/api/admin/bots/{bot['id']}", headers=h)).status_code == 404


async def test_invalid_config_uses_error_envelope(api, client, uniq):
    _, h = await api.org_admin("cfg", uniq)
    bot = await api.make_bot(h, "asha")
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"config": {"rag": {"top_k": 99}, "timezone": "Mars/Base"}}, headers=h)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error" and "config.rag.top_k" in err["fields"]
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"config": {"llm": {"provider": "not-a-provider"}}}, headers=h)
    assert r.status_code == 422


async def test_publish_versions_and_rollback(api, client, uniq):
    _, h = await api.org_admin("pub", uniq)
    bot = await api.make_bot(h, "asha")
    bid = bot["id"]
    v1 = (await client.post(f"/api/admin/bots/{bid}/publish", headers=h)).json()
    assert v1["version"] == 1
    b = (await client.get(f"/api/admin/bots/{bid}", headers=h)).json()
    assert b["status"] == "live" and b["published_version"] == 1 and not b["has_unpublished_changes"]

    await client.patch(f"/api/admin/bots/{bid}", json={"config": {"system_prompt": "v2 prompt"}}, headers=h)
    assert (await client.get(f"/api/admin/bots/{bid}", headers=h)).json()["has_unpublished_changes"]
    assert (await client.post(f"/api/admin/bots/{bid}/publish", headers=h)).json()["version"] == 2

    # Rollback to v1 publishes v3 with v1's config and resets the draft.
    v3 = (await client.post(f"/api/admin/bots/{bid}/versions/1/rollback", headers=h)).json()
    assert v3["version"] == 3
    b = (await client.get(f"/api/admin/bots/{bid}", headers=h)).json()
    assert b["draft_config"]["system_prompt"] == "" and b["published_version"] == 3
    versions = (await client.get(f"/api/admin/bots/{bid}/versions", headers=h)).json()
    assert [v["version"] for v in versions] == [3, 2, 1] and [v["is_live"] for v in versions] == [True, False, False]
    assert (await client.post(f"/api/admin/bots/{bid}/versions/9/rollback", headers=h)).status_code == 404


async def test_cannot_set_live_before_publish(api, client, uniq):
    _, h = await api.org_admin("live", uniq)
    bot = await api.make_bot(h, "asha")
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"status": "live"}, headers=h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_published"


async def test_bot_rbac(api, client, uniq):
    org = await api.make_org(uniq("rbacbot"))
    email = f"{uniq('v')}@rbacbot.test"
    await api.add_member(org, email, "viewer")
    hv = {**(await api.token(email, "Passw0rd!x")), "X-Org-Id": org}
    assert (await client.get("/api/admin/bots", headers=hv)).status_code == 200
    assert (await client.post("/api/admin/bots", json={"name": "x", "slug": "xx"}, headers=hv)).status_code == 403


async def test_bots_and_knowledge_are_tenant_isolated(api, client, uniq):
    from tests.conftest import drain_jobs
    from tests.pdfgen import brochure_pdf

    org_a, ha = await api.org_admin("isoa", uniq)
    org_b, hb = await api.org_admin("isob", uniq)
    bot_a = await api.make_bot(ha, "asha")
    src = (await api.upload(ha, bot_a["id"], "b.pdf", brochure_pdf())).json()
    await drain_jobs()

    # Org B's editor, with org B selected, cannot reach org A's bot or source by id.
    assert (await client.get(f"/api/admin/bots/{bot_a['id']}", headers=hb)).status_code == 404
    assert (await client.get(f"/api/admin/bots/{bot_a['id']}/knowledge", headers=hb)).status_code == 404
    assert (await client.get(f"/api/admin/knowledge/{src['id']}", headers=hb)).status_code == 404
    assert (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=hb)).status_code == 404
    r = await client.post(f"/api/admin/bots/{bot_a['id']}/playground/messages", json={"text": "hi"}, headers=hb)
    assert r.status_code == 404
    assert (await client.get("/api/admin/bots", headers=hb)).json()["total"] == 0
    # Selecting org A without membership is refused outright.
    assert (await client.get("/api/admin/bots", headers={**hb, "X-Org-Id": org_a})).status_code == 403

    # Database level: org B's context sees none of org A's chunks even without a WHERE.
    async with session_scope(org_id=uuid.UUID(org_b)) as s:
        assert (await s.execute(text("SELECT count(*) FROM chunks"))).scalar() == 0
        assert (await s.execute(text("SELECT count(*) FROM knowledge_sources"))).scalar() == 0
    async with session_scope(org_id=uuid.UUID(org_a)) as s:
        assert (await s.execute(text("SELECT count(*) FROM chunks"))).scalar() > 0

