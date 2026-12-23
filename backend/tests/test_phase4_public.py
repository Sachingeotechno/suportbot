"""Phase 4: public chat API (sessions, SSE, history resume, feedback), widget keys, origins."""

from uuid import UUID

from sqlalchemy import select

from app.db import session_scope
from app.models import Conversation, Record
from tests.conftest import parse_sse
from tests.test_phase3_acceptance import next_day, scripted  # noqa: F401 (fixture)

SITE = "https://hospital.example"


async def _live_bot(api, client, uniq, prefix, origins=(SITE,)):
    _, h = await api.org_admin(prefix, uniq)
    bot = await api.hospital(h)
    assert (await client.post(f"/api/admin/bots/{bot['id']}/publish", headers=h)).status_code == 201
    r = await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"kind": "public_widget", "allowed_origins": list(origins)})
    assert r.status_code == 201, r.text
    return h, bot, r.json()


def _pub(key, origin=SITE, **extra):
    return {"X-Bot-Key": key, **({"Origin": origin} if origin else {}), **extra}


async def test_config_and_origin_rules(api, client, uniq):
    h, bot, k = await _live_bot(api, client, uniq, "p4cfg")
    url = f"/api/v1/bots/{bot['slug']}/config"
    r = await client.get(url, headers=_pub(k["key"]))
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == SITE
    cfg = r.json()
    assert cfg["bot"]["slug"] == "help-desk" and cfg["greeting"]["hi"] and cfg["quick_replies"] and cfg["widget"]["primary_color"] == "#4f46e5"
    assert "llm" not in str(cfg) and "system_prompt" not in cfg  # only what the widget needs

    assert (await client.get(url, headers=_pub(k["key"], "https://evil.example"))).status_code == 403   # wrong origin
    assert (await client.get(url, headers=_pub(k["key"], None))).status_code == 403                   # no origin at all
    assert (await client.get(url, headers={"Origin": SITE})).status_code == 401                         # no key
    assert (await client.get(f"/api/v1/bots/other-slug/config", headers=_pub(k["key"]))).status_code == 401
    # the platform's own origin (full-page chat /c/{slug}) is always allowed; Referer works for same-origin GETs
    assert (await client.get(url, headers={"X-Bot-Key": k["key"], "Referer": "http://localhost:8080/c/help-desk"})).status_code == 200
    # preflight from any site is answered; the real check happens on the request
    r = await client.options(url, headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET",
                                           "Access-Control-Request-Headers": "x-bot-key"})
    assert r.status_code == 204 and "x-bot-key" in r.headers["access-control-allow-headers"]

    # revoked key -> 401; editing origins takes effect
    await client.patch(f"/api/admin/api-keys/{k['id']}", headers=h, json={"allowed_origins": ["https://new.example"]})
    assert (await client.get(url, headers=_pub(k["key"]))).status_code == 403
    assert (await client.get(url, headers=_pub(k["key"], "https://new.example"))).status_code == 200
    assert (await client.delete(f"/api/admin/api-keys/{k['id']}", headers=h)).status_code == 204
    assert (await client.get(url, headers=_pub(k["key"], "https://new.example"))).status_code == 401


async def test_unpublished_bot_is_unavailable(api, client, uniq):
    _, h = await api.org_admin("p4draft", uniq)
    bot = await api.hospital(h)
    k = (await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"allowed_origins": [SITE]})).json()
    r = await client.get(f"/api/v1/bots/{bot['slug']}/config", headers=_pub(k["key"]))
    assert r.status_code == 404 and r.json()["error"]["code"] == "bot_unavailable"


async def test_widget_booking_flow_resume_and_feedback(api, client, uniq, scripted):  # noqa: F811
    h, bot, k = await _live_bot(api, client, uniq, "p4flow")
    day = next_day({0, 1, 2, 3, 4, 5})

    def plan(text, system):
        if "book" in text.lower():
            return ("book_appointment", {"department": "OPD", "appointment_date": day.isoformat(), "patient_name": "Sita Devi", "age": 41})
        if text.isdigit():
            return ("book_appointment", {"phone": text})
        return "Okay."

    scripted(plan)
    base = f"/api/v1/bots/{bot['slug']}"
    s1 = (await client.post(f"{base}/sessions", headers=_pub(k["key"]), json={"visitor_id": "visitor-aaaa-1111", "lang": "en"})).json()
    assert s1["resumed"] is False and s1["session_token"].startswith("st_")
    tok = s1["session_token"]

    async def say(text, payload=None, **kw):
        r = await client.post(f"{base}/messages", headers=_pub(k["key"], Accept="text/event-stream"),
                              json={"session_token": tok, "text": text, **({"payload": payload} if payload else {}), **kw})
        assert r.status_code == 200, r.text
        out = parse_sse(r.text)
        assert "debug" not in out and out["events"][-1][0] == "done"
        return out

    r = await say("book an OPD appointment")
    assert "10-digit mobile number" in r["message"]["text"]
    r = await say("9876500011")
    buttons = r["message"]["buttons"]
    assert [b["label"] for b in buttons] == ["Confirm", "Edit"]

    # reload before confirming: same visitor resumes the conversation, buttons still live
    s2 = (await client.post(f"{base}/sessions", headers=_pub(k["key"]), json={"visitor_id": "visitor-aaaa-1111"})).json()
    assert s2["resumed"] is True and s2["conversation_id"] == s1["conversation_id"]
    hist = (await client.get(f"{base}/sessions/{s2['conversation_id']}/messages", headers=_pub(k["key"], **{"X-Session-Token": s2["session_token"]}))).json()
    assert [m["role"] for m in hist["messages"]] == ["user", "assistant", "user", "assistant"]
    assert hist["messages"][-1]["buttons"] == buttons and hist["lang"] == "en"

    r = await say("Confirm", buttons[0]["payload"])
    rec = r["message"]["record"]
    assert rec["ref_code"] == f"OPD-{day:%Y%m%d}-001" and rec["ref_code"] in r["message"]["text"]
    labels = [k for k, _ in rec["lines"]]
    assert labels and labels[0] == "Patient name" and all("_" not in k for k in labels)  # labelled, in field order
    async with session_scope(bypass=True) as s:
        row = await s.scalar(select(Record).where(Record.bot_id == UUID(bot["id"]), Record.ref_code == rec["ref_code"]))
        conv = await s.get(Conversation, UUID(s1["conversation_id"]))
    assert row.created_via == "bot" and row.conversation_id == conv.id and conv.contact_id is not None and conv.bot_version_id is not None

    hist = (await client.get(f"{base}/sessions/{s1['conversation_id']}/messages", headers=_pub(k["key"], **{"X-Session-Token": tok}))).json()
    last = hist["messages"][-1]
    assert last["record"]["ref_code"] == rec["ref_code"] and all(m["buttons"] == [] for m in hist["messages"])  # used buttons are gone

    # feedback on own message only
    assert (await client.post(f"/api/v1/messages/{last['id']}/feedback", json={"session_token": tok, "value": 1})).status_code == 204
    other = (await client.post(f"{base}/sessions", headers=_pub(k["key"]), json={"visitor_id": "visitor-bbbb-2222"})).json()
    assert other["conversation_id"] != s1["conversation_id"]
    assert (await client.post(f"/api/v1/messages/{last['id']}/feedback", json={"session_token": other["session_token"], "value": -1})).status_code == 404
    hist = (await client.get(f"{base}/sessions/{s1['conversation_id']}/messages", headers=_pub(k["key"], **{"X-Session-Token": tok}))).json()
    assert hist["messages"][-1]["feedback"] == 1
    # someone else's session cannot read this history
    r = await client.get(f"{base}/sessions/{s1['conversation_id']}/messages", headers=_pub(k["key"], **{"X-Session-Token": other["session_token"]}))
    assert r.status_code == 401


async def test_session_token_is_bound_to_its_bot(api, client, uniq, scripted):  # noqa: F811
    scripted(lambda t, s: "hi")
    _, bot1, k1 = await _live_bot(api, client, uniq, "p4b1")
    _, bot2, k2 = await _live_bot(api, client, uniq, "p4b2")
    s1 = (await client.post(f"/api/v1/bots/{bot1['slug']}/sessions", headers=_pub(k1["key"]), json={"visitor_id": "visitor-xxxx-0001"})).json()
    r = await client.post(f"/api/v1/bots/{bot2['slug']}/messages", headers=_pub(k2["key"]), json={"session_token": s1["session_token"], "text": "hello"})
    assert r.status_code == 401
    # JSON (non-streaming) mode for server integrations
    r = await client.post(f"/api/v1/bots/{bot1['slug']}/messages", headers=_pub(k1["key"]), json={"session_token": s1["session_token"], "text": "hello"})
    assert r.status_code == 200 and r.json()["message"]["text"] == "hi"


async def test_rate_limit_and_language_toggle(api, client, uniq, scripted, monkeypatch):  # noqa: F811
    scripted(lambda t, s: "ok")
    _, bot, k = await _live_bot(api, client, uniq, "p4rl")
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "chat_messages_per_minute", 3)
    s = (await client.post(f"/api/v1/bots/{bot['slug']}/sessions", headers=_pub(k["key"]), json={"visitor_id": "visitor-rate-0001"})).json()
    url = f"/api/v1/bots/{bot['slug']}/messages"
    codes = [(await client.post(url, headers=_pub(k["key"]), json={"session_token": s["session_token"], "text": "hello", "lang": "hi"})).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    async with session_scope(bypass=True) as ss:
        conv = await ss.get(Conversation, UUID(s["conversation_id"]))
    assert conv.state["lang"] == "hi" and conv.state["lang_pref"] == "hi"


async def test_admin_keys_and_widget_settings(api, client, uniq):
    org_id, h = await api.org_admin("p4adm", uniq)
    bot = await api.make_bot(h, "w1")
    r = await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"allowed_origins": ["not a url"]})
    assert r.status_code == 422
    r = await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"kind": "server"})
    assert r.status_code == 403  # server keys: org_admin only
    created = (await client.post(f"/api/admin/bots/{bot['id']}/api-keys", headers=h, json={"allowed_origins": ["https://A.example/"]})).json()
    assert created["key"].startswith("pk_live_") and created["allowed_origins"] == ["https://a.example"]
    listed = (await client.get(f"/api/admin/bots/{bot['id']}/api-keys", headers=h)).json()
    assert "key" not in listed[0] and listed[0]["prefix"] == created["key"][:12]
    assert (await client.patch(f"/api/admin/bots/{bot['id']}/widget", headers=h, json={"primary_color": "red"})).status_code == 422
    w = (await client.patch(f"/api/admin/bots/{bot['id']}/widget", headers=h, json={"primary_color": "#0f766e", "position": "left"})).json()
    assert w["primary_color"] == "#0f766e" and w["position"] == "left" and w["launcher_text"] == "Chat with us"
    # other orgs cannot see keys
    _, h2 = await api.org_admin("p4adm2", uniq)
    assert (await client.get(f"/api/admin/bots/{bot['id']}/api-keys", headers=h2)).status_code == 404
    assert (await client.delete(f"/api/admin/api-keys/{created['id']}", headers=h2)).status_code == 404
