"""The inbox shows one row per person (same phone number on any channel or bot), and the thread
endpoint returns all of that person's conversations, oldest first, like a WhatsApp chat."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.db import session_scope
from app.models import Contact, Conversation, Message


async def _seed(org_id: UUID, bot_id: UUID):
    now = datetime.now(UTC)
    async with session_scope(bypass=True) as s:
        call = Contact(org_id=org_id, bot_id=bot_id, channel="phone", external_id="+917267860840", phone="+917267860840")
        wa = Contact(org_id=org_id, bot_id=bot_id, channel="whatsapp", external_id="917267860840", phone="917267860840")
        other = Contact(org_id=org_id, bot_id=bot_id, channel="phone", external_id="+919811122244", phone="+919811122244")
        web = Contact(org_id=org_id, bot_id=bot_id, channel="widget", external_id="visitor-1")
        s.add_all([call, wa, other, web])
        await s.flush()
        ids = {}
        for name, contact, channel, ago, text in [
            ("call1", call, "phone", 3, "first call"), ("call2", call, "phone", 2, "second call"), ("wa", wa, "whatsapp", 1, "on whatsapp"),
            ("other", other, "phone", 5, "someone else"), ("web1", web, "widget", 4, "visit one"), ("web2", web, "widget", 0, "visit two"),
        ]:
            conv = Conversation(org_id=org_id, bot_id=bot_id, contact_id=contact.id, channel=channel, outcome="resolved",
                                started_at=now - timedelta(hours=ago), last_message_at=now - timedelta(hours=ago))
            s.add(conv)
            await s.flush()
            s.add_all([Message(conversation_id=conv.id, role="user", content=text),
                       Message(conversation_id=conv.id, role="assistant", content=f"reply to {text}")])
            ids[name] = str(conv.id)
    return ids


async def test_inbox_groups_by_person_and_thread_has_full_history(api, client, uniq):
    org, h = await api.org_admin("inbox", uniq)
    bot = await api.hospital(h)
    ids = await _seed(UUID(org), UUID(bot["id"]))

    r = await client.get("/api/admin/conversations", headers=h)
    page = r.json()
    assert page["total"] == 3 and len(page["items"]) == 3  # +91 7267… (phone + WhatsApp), the other caller, the website visitor
    me = next(x for x in page["items"] if x["id"] == ids["wa"])  # the latest of the three, whatever its channel
    assert me["conversation_count"] == 3 and me["message_count"] == 6 and set(me["channels"]) == {"phone", "whatsapp"}
    assert next(x for x in page["items"] if x["id"] == ids["web2"])["conversation_count"] == 2
    assert page["items"][0]["id"] == ids["web2"]  # most recent person first

    t = (await client.get(f"/api/admin/conversations/{ids['wa']}/thread", headers=h)).json()
    assert [x["id"] for x in t["sessions"]] == [ids["call1"], ids["call2"], ids["wa"]]
    assert [m["text"] for m in t["sessions"][0]["messages"]] == ["first call", "reply to first call"]
    assert t["id"] == ids["wa"] and t["channel"] == "whatsapp"  # actions stay on the latest conversation

    # Filters pick the person by their matching conversation; the thread still has everything.
    r = await client.get("/api/admin/conversations?channel=phone", headers=h)
    assert {x["id"] for x in r.json()["items"]} == {ids["call2"], ids["other"]}
    t2 = (await client.get(f"/api/admin/conversations/{ids['call2']}/thread", headers=h)).json()
    assert len(t2["sessions"]) == 3

    # Another org sees none of it.
    _, h2 = await api.org_admin("inbox2", uniq)
    assert (await client.get(f"/api/admin/conversations/{ids['wa']}/thread", headers=h2)).status_code == 404
