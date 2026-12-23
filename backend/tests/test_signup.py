"""Self-service sign-up and the super-admin user directory."""

from tests.conftest import SUPER_EMAIL

URL = "/api/admin/auth/signup"


def body(uniq, **kw):
    email = f"{uniq('owner')}@signup.test"
    return {"full_name": "Meera Rao", "email": email, "password": "Str0ngPass!", "org_name": "Rao Dental Clinic",
            "bot_name": "Rao Front Desk", "template": None} | kw


async def test_signup_creates_user_org_and_bot(client, uniq):
    opts = (await client.get(URL)).json()
    assert opts["enabled"] is True and {"hospital", "school"} <= {t["key"] for t in opts["templates"]}

    b = body(uniq)
    r = await client.post(URL, json=b)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["user"]["email"] == b["email"] and out["user"]["is_super_admin"] is False
    h = {"Authorization": f"Bearer {out['access_token']}"}

    me = (await client.get("/api/admin/auth/me", headers=h)).json()
    assert me["memberships"] == [{"org_id": out["org_id"], "org_name": "Rao Dental Clinic", "org_slug": me["memberships"][0]["org_slug"],
                                  "role": "org_admin", "org_status": "active"}]
    assert me["memberships"][0]["org_slug"].startswith("rao-dental-clinic")
    bots = (await client.get("/api/admin/bots", headers=h | {"X-Org-Id": out["org_id"]})).json()["items"]
    assert [(x["id"], x["name"]) for x in bots] == [(out["bot_id"], "Rao Front Desk")]

    # The same password logs in afterwards.
    r = await client.post("/api/admin/auth/login", json={"email": b["email"], "password": b["password"]})
    assert r.status_code == 200


async def test_signup_from_template_and_same_org_name_twice(client, uniq):
    r1 = await client.post(URL, json=body(uniq, org_name="Green Valley School", template="school"))
    r2 = await client.post(URL, json=body(uniq, org_name="Green Valley School"))
    assert r1.status_code == r2.status_code == 201, (r1.text, r2.text)
    h = {"Authorization": f"Bearer {r1.json()['access_token']}", "X-Org-Id": r1.json()["org_id"]}
    assert (await client.get(f"/api/admin/bots/{r1.json()['bot_id']}/entities", headers=h)).json(), "school template entities copied"
    assert r1.json()["org_id"] != r2.json()["org_id"]


async def test_signup_rejects_duplicate_email_bad_input_and_unknown_template(client, uniq):
    b = body(uniq)
    assert (await client.post(URL, json=b)).status_code == 201
    r = await client.post(URL, json=b | {"email": b["email"].upper()})
    assert r.status_code == 409 and r.json()["error"]["fields"] == {"email": "This email is already registered."}
    r = await client.post(URL, json=body(uniq, password="short"))
    assert r.status_code == 422 and "password" in r.json()["error"]["fields"]
    r = await client.post(URL, json=body(uniq, template="nope"))
    assert r.status_code == 404


async def test_signup_user_cannot_see_other_orgs(client, api, uniq):
    other = await api.make_org(uniq("other"))
    out = (await client.post(URL, json=body(uniq))).json()
    h = {"Authorization": f"Bearer {out['access_token']}"}
    assert (await client.get(f"/api/admin/orgs/{other}", headers=h)).status_code == 403
    assert [o["id"] for o in (await client.get("/api/admin/orgs", headers=h)).json()["items"]] == [out["org_id"]]
    assert (await client.get("/api/admin/users", headers=h)).status_code == 403


async def test_signup_closed_and_rate_limited(client, uniq, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "signup_rate_limit_per_hour", 1)
    assert (await client.post(URL, json=body(uniq))).status_code == 201
    r = await client.post(URL, json=body(uniq))
    assert r.status_code == 429
    monkeypatch.setattr(get_settings(), "signup_enabled", False)
    assert (await client.get(URL)).json() == {"enabled": False, "templates": []}
    assert (await client.post(URL, json=body(uniq))).json()["error"]["code"] == "signup_closed"


async def test_super_admin_sees_all_users_and_can_block(client, api, uniq):
    b = body(uniq)
    out = (await client.post(URL, json=b)).json()
    sh = await api.super_headers()

    r = await client.get("/api/admin/users", params={"q": b["email"]}, headers=sh)
    assert r.status_code == 200
    [row] = r.json()["items"]
    assert row["signed_up_self"] is True and row["last_login_at"] and row["is_active"]
    assert row["orgs"] == [{"org_id": out["org_id"], "org_name": "Rao Dental Clinic", "org_slug": row["orgs"][0]["org_slug"],
                            "role": "org_admin", "bots": 1}]
    assert "password_hash" not in row and "totp_secret" not in row
    # Search by organization name works too; the list pages.
    assert (await client.get("/api/admin/users", params={"q": "Rao Dental", "size": 1}, headers=sh)).json()["size"] == 1

    detail = (await client.get(f"/api/admin/users/{out['user']['id']}", headers=sh)).json()
    assert {"auth.signup", "auth.login", "bot.create"} <= {a["action"] for a in detail["activity"]}

    r = await client.patch(f"/api/admin/users/{out['user']['id']}", json={"is_active": False}, headers=sh)
    assert r.status_code == 200 and r.json()["is_active"] is False
    r = await client.post("/api/admin/auth/login", json={"email": b["email"], "password": b["password"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "account_blocked"
    # A wrong password still gets the generic answer, so blocking doesn't reveal accounts.
    r = await client.post("/api/admin/auth/login", json={"email": b["email"], "password": "Wrong-pass1"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"
    assert (await client.post("/api/admin/auth/refresh", json={"refresh_token": out["refresh_token"]})).status_code == 401
    assert (await client.patch(f"/api/admin/users/{out['user']['id']}", json={"is_active": True}, headers=sh)).json()["is_active"]

    root = (await client.get("/api/admin/users", params={"q": SUPER_EMAIL}, headers=sh)).json()["items"][0]
    assert (await client.patch(f"/api/admin/users/{root['id']}", json={"is_active": False}, headers=sh)).status_code == 403
