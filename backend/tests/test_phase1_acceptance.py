"""Phase 1 'Done when': super admin creates org + users; an editor cannot see another org's data."""

import uuid

from sqlalchemy import select, text

from app.db import session_scope
from app.models import Secret
from app.security import decrypt_secret


async def _setup_two_orgs(api, client, uniq):
    a, b = await api.make_org(uniq("alpha")), await api.make_org(uniq("beta"))
    ea, eb = f"{uniq('ed')}@a.test", f"{uniq('ed')}@b.test"
    adm_a = f"{uniq('adm')}@a.test"
    await api.add_member(a, ea, "editor")
    await api.add_member(b, eb, "editor")
    await api.add_member(a, adm_a, "org_admin")
    await api.add_member(b, f"{uniq('adm')}@b.test", "org_admin")
    ha = await api.token(ea, "Passw0rd!x")
    hadm_a = await api.token(adm_a, "Passw0rd!x")
    # A secret in each org.
    sup = await api.super_headers()
    for org in (a, b):
        r = await client.post("/api/admin/secrets", json={"name": f"gemini-{org[:4]}", "kind": "llm_api_key", "value": f"key-for-{org}"}, headers={**sup, "X-Org-Id": org})
        assert r.status_code == 201, r.text
    return a, b, ha, hadm_a


async def test_super_admin_creates_org_and_users(api, client, uniq):
    org = await api.make_org(uniq("city-care"))
    created = await api.add_member(org, f"{uniq('admin')}@citycare.test", "org_admin")
    assert created["role"] == "org_admin"
    # Invite without password -> temp password shown once, and it works.
    sup = await api.super_headers()
    email = f"{uniq('ed')}@citycare.test"
    r = await client.post(f"/api/admin/orgs/{org}/members", json={"email": email, "role": "editor"}, headers=sup)
    assert r.status_code == 201 and r.json()["temp_password"]
    await api.login(email, r.json()["temp_password"])
    members = (await client.get(f"/api/admin/orgs/{org}/members", headers=sup)).json()
    assert {m["role"] for m in members} == {"org_admin", "editor"}


async def test_non_super_admin_cannot_create_org(api, client, uniq, monkeypatch):
    # With self-service sign-up closed, only the super admin creates organizations (DECISIONS 77).
    from app.config import get_settings

    a, b, ha, hadm_a = await _setup_two_orgs(api, client, uniq)
    monkeypatch.setattr(get_settings(), "signup_enabled", False)
    for h in (ha, hadm_a):
        r = await client.post("/api/admin/orgs", json={"name": "Evil", "slug": uniq("evil")}, headers=h)
        assert r.status_code == 403
    # With it open, a user may create their own org: they become its admin and gain nothing in other orgs.
    monkeypatch.setattr(get_settings(), "signup_enabled", True)
    r = await client.post("/api/admin/orgs", json={"name": "Own Branch", "slug": uniq("own")}, headers=ha)
    assert r.status_code == 201
    assert (await client.get(f"/api/admin/orgs/{r.json()['id']}/members", headers=ha)).json()[0]["role"] == "org_admin"
    assert (await client.get(f"/api/admin/orgs/{b}", headers=ha)).status_code == 403


async def test_editor_cannot_see_other_org(api, client, uniq):
    a, b, ha, _ = await _setup_two_orgs(api, client, uniq)

    orgs = (await client.get("/api/admin/orgs", headers=ha)).json()
    assert [o["id"] for o in orgs["items"]] == [a]

    assert (await client.get(f"/api/admin/orgs/{b}", headers=ha)).status_code == 403
    assert (await client.get(f"/api/admin/orgs/{b}/members", headers=ha)).status_code == 403
    assert (await client.get("/api/admin/secrets", headers={**ha, "X-Org-Id": b})).status_code == 403
    # Unknown org gives the same answer as someone else's org (no enumeration).
    assert (await client.get(f"/api/admin/orgs/{uuid.uuid4()}", headers=ha)).status_code == 403

    own = (await client.get("/api/admin/secrets", headers={**ha, "X-Org-Id": a})).json()
    assert len(own) == 1 and "value" not in own[0] and "ciphertext" not in own[0]


async def test_rls_blocks_cross_tenant_reads_and_writes_at_db_level(api, client, uniq):
    a, b, _, _ = await _setup_two_orgs(api, client, uniq)
    a_id, b_id = uuid.UUID(a), uuid.UUID(b)

    # No WHERE clause at all: RLS alone limits the rows to org A.
    async with session_scope(org_id=a_id) as s:
        rows = (await s.scalars(select(Secret))).all()
        assert rows and all(r.org_id == a_id for r in rows)
        orgs = (await s.execute(text("SELECT id FROM organizations"))).scalars().all()
        assert orgs == [a_id]

    # No context at all: nothing visible.
    async with session_scope() as s:
        assert (await s.scalars(select(Secret))).all() == []

    # Writing a row for org B while scoped to org A is rejected by the WITH CHECK policy.
    import pytest
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="row-level security"):
        async with session_scope(org_id=a_id) as s:
            s.add(Secret(org_id=b_id, name="smuggled", kind="llm_api_key", ciphertext=b"x"))
            await s.flush()


async def test_rbac_matrix(api, client, uniq):
    org = await api.make_org(uniq("rbac"))
    users = {}
    for role in ("org_admin", "editor", "operator", "viewer"):
        email = f"{uniq(role)}@rbac.test"
        m = await api.add_member(org, email, role)
        users[role] = (m["user_id"], await api.token(email, "Passw0rd!x"))

    def h(role):
        return {**users[role][1], "X-Org-Id": org}

    # secrets: list needs editor, create needs org_admin
    assert (await client.get("/api/admin/secrets", headers=h("viewer"))).status_code == 403
    assert (await client.get("/api/admin/secrets", headers=h("operator"))).status_code == 403
    assert (await client.get("/api/admin/secrets", headers=h("editor"))).status_code == 200
    body = {"name": "k", "kind": "llm_api_key", "value": "v"}
    assert (await client.post("/api/admin/secrets", json=body, headers=h("editor"))).status_code == 403
    assert (await client.post("/api/admin/secrets", json=body, headers=h("org_admin"))).status_code == 201

    # members: everyone can list, only org_admin can add
    assert (await client.get(f"/api/admin/orgs/{org}/members", headers=users["viewer"][1])).status_code == 200
    r = await client.post(f"/api/admin/orgs/{org}/members", json={"email": f"{uniq('x')}@rbac.test", "role": "viewer"}, headers=users["editor"][1])
    assert r.status_code == 403

    # audit log: org_admin only
    assert (await client.get("/api/admin/audit-logs", headers=h("editor"))).status_code == 403
    assert (await client.get("/api/admin/audit-logs", headers=h("org_admin"))).status_code == 200

    # last org_admin cannot be demoted or removed
    admin_id = users["org_admin"][0]
    r = await client.patch(f"/api/admin/orgs/{org}/members/{admin_id}", json={"role": "viewer"}, headers=users["org_admin"][1])
    assert r.status_code == 400 and r.json()["error"]["code"] == "last_admin"
    assert (await client.delete(f"/api/admin/orgs/{org}/members/{admin_id}", headers=users["org_admin"][1])).status_code == 400

    # org_admin can change roles and reset passwords
    viewer_id = users["viewer"][0]
    r = await client.patch(f"/api/admin/orgs/{org}/members/{viewer_id}", json={"role": "operator"}, headers=users["org_admin"][1])
    assert r.status_code == 200 and r.json()["role"] == "operator"
    r = await client.post(f"/api/admin/orgs/{org}/members/{viewer_id}/reset-password", headers=users["org_admin"][1])
    assert r.status_code == 200 and len(r.json()["temp_password"]) >= 12


async def test_secrets_are_encrypted_and_write_only(api, client, uniq):
    org = await api.make_org(uniq("sec"))
    h = {**(await api.super_headers()), "X-Org-Id": org}
    r = await client.post("/api/admin/secrets", json={"name": "openai", "kind": "llm_api_key", "value": "sk-very-secret"}, headers=h)
    assert r.status_code == 201 and "value" not in r.json()
    async with session_scope(org_id=uuid.UUID(org)) as s:
        sec = await s.scalar(select(Secret).where(Secret.name == "openai"))
        assert b"sk-very-secret" not in bytes(sec.ciphertext)
        assert decrypt_secret(sec.ciphertext) == "sk-very-secret"
    # duplicate name -> 409; delete -> 204
    assert (await client.post("/api/admin/secrets", json={"name": "openai", "kind": "llm_api_key", "value": "x"}, headers=h)).status_code == 409
    assert (await client.delete(f"/api/admin/secrets/{r.json()['id']}", headers=h)).status_code == 204


async def test_admin_writes_are_audited_without_secret_values(api, client, uniq):
    org = await api.make_org(uniq("aud"))
    h = {**(await api.super_headers()), "X-Org-Id": org}
    await client.post("/api/admin/secrets", json={"name": "k1", "kind": "llm_api_key", "value": "top-secret-value"}, headers=h)
    await api.add_member(org, f"{uniq('m')}@aud.test", "viewer")
    logs = (await client.get("/api/admin/audit-logs", headers=h)).json()["items"]
    actions = [l["action"] for l in logs]
    assert {"org.create", "secret.create", "member.add"} <= set(actions)
    assert "top-secret-value" not in str(logs)
