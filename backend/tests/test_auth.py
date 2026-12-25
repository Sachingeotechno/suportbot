from tests.conftest import SUPER_EMAIL, SUPER_PW


async def test_health(client):
    r = await client.get("/health")
    body = r.json()
    # No worker runs in the test process, so readiness is "degraded" until one reports.
    assert r.status_code == 200 and body["db"] == "ok" and body["status"] in ("ok", "degraded")
    assert r.headers["x-request-id"]


async def test_login_and_me(api, client):
    tokens = await api.login(SUPER_EMAIL, SUPER_PW)
    r = await client.get("/api/admin/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert r.status_code == 200
    assert r.json()["user"]["is_super_admin"] is True


async def test_login_is_case_insensitive_on_email(api):
    await api.login(SUPER_EMAIL.upper(), SUPER_PW)


async def test_bad_password_uses_error_envelope(client):
    r = await client.post("/api/admin/auth/login", json={"email": SUPER_EMAIL, "password": "wrong"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


async def test_validation_error_envelope(client):
    r = await client.post("/api/admin/auth/login", json={"email": "not-an-email", "password": "x"})
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "validation_error" and "email" in body["fields"]


async def test_missing_token_is_401(client):
    r = await client.get("/api/admin/auth/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"


async def test_refresh_rotation_and_reuse_detection(api, client):
    t1 = await api.login(SUPER_EMAIL, SUPER_PW)
    r = await client.post("/api/admin/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 200
    t2 = r.json()
    assert t2["refresh_token"] != t1["refresh_token"]
    # Re-using the rotated token is rejected and revokes the family, including t2.
    r = await client.post("/api/admin/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 401
    r = await client.post("/api/admin/auth/refresh", json={"refresh_token": t2["refresh_token"]})
    assert r.status_code == 401


async def test_logout_revokes_refresh_token(api, client):
    t = await api.login(SUPER_EMAIL, SUPER_PW)
    assert (await client.post("/api/admin/auth/logout", json={"refresh_token": t["refresh_token"]})).status_code == 204
    r = await client.post("/api/admin/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 401


async def test_login_rate_limit_5_per_minute(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "login_rate_limit_per_minute", 5)
    for _ in range(5):
        r = await client.post("/api/admin/auth/login", json={"email": "nobody@x.test", "password": "nope"})
        assert r.status_code == 401
    r = await client.post("/api/admin/auth/login", json={"email": "nobody@x.test", "password": "nope"})
    assert r.status_code == 429


async def test_change_password(api, client, uniq):
    org = await api.make_org(uniq("pwd"))
    email = f"{uniq('u')}@pwd.test"
    await api.add_member(org, email, "viewer", password="OldPassw0rd")
    h = await api.token(email, "OldPassw0rd")
    r = await client.post("/api/admin/auth/me/password", json={"current_password": "OldPassw0rd", "new_password": "NewPassw0rd"}, headers=h)
    assert r.status_code == 204
    await api.login(email, "NewPassw0rd")


async def test_edit_own_details_and_super_admin_edit_and_reset(client, api, uniq):
    """Decision 90: users edit their own name/email (email needs the password); super admins edit anyone and reset passwords."""
    email, pw = f"{uniq('me')}@profile.test", "Str0ngPass!"
    r = await client.post("/api/admin/auth/signup", json={"full_name": "Asha Rao", "email": email, "password": pw,
                                                          "org_name": f"Profile {uniq('o')}", "bot_name": "Desk", "template": None})
    assert r.status_code == 201, r.text
    uid = r.json()["user"]["id"]
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    other = f"{uniq('taken')}@profile.test"
    assert (await client.post("/api/admin/auth/signup", json={"full_name": "Other", "email": other, "password": pw,
                                                              "org_name": f"Profile {uniq('o')}", "bot_name": "Desk", "template": None})).status_code == 201

    # Name alone: no password needed.
    r = await client.patch("/api/admin/auth/me", json={"full_name": "Asha R. Rao"}, headers=h)
    assert r.status_code == 200 and r.json()["full_name"] == "Asha R. Rao"
    # Email: needs the right current password, and must be free.
    new = f"{uniq('new')}@profile.test"
    assert (await client.patch("/api/admin/auth/me", json={"email": new}, headers=h)).status_code == 400
    assert (await client.patch("/api/admin/auth/me", json={"email": new, "current_password": "nope"}, headers=h)).status_code == 400
    r = await client.patch("/api/admin/auth/me", json={"email": other.upper(), "current_password": pw}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["fields"]["email"]
    r = await client.patch("/api/admin/auth/me", json={"email": new.upper(), "current_password": pw}, headers=h)
    assert r.status_code == 200 and r.json()["email"] == new
    await api.login(new, pw)  # signs in with the new email

    # Super admin: edit name/email, reset the password; the old password stops working.
    sh = await api.super_headers()
    assert (await client.patch(f"/api/admin/users/{uid}", json={"full_name": "Asha Rao"}, headers=h)).status_code == 403
    r = await client.patch(f"/api/admin/users/{uid}", json={"full_name": "Asha Rao", "email": other}, headers=sh)
    assert r.status_code == 409
    r = await client.patch(f"/api/admin/users/{uid}", json={"full_name": "Asha Rao"}, headers=sh)
    assert r.status_code == 200 and r.json()["full_name"] == "Asha Rao" and r.json()["is_active"]
    r = await client.post(f"/api/admin/users/{uid}/reset-password", headers=sh)
    assert r.status_code == 200
    temp = r.json()["temp_password"]
    assert (await client.post("/api/admin/auth/login", json={"email": new, "password": pw})).status_code == 401
    await api.login(new, temp)
    assert (await client.post(f"/api/admin/users/{uid}/reset-password", headers=h)).status_code == 403
