from tests.conftest import drain_jobs
from tests.pdfgen import brochure_pdf


async def test_missing_llm_key_falls_back_gracefully(api, client, uniq):
    _, h = await api.org_admin("nokey", uniq)
    bot = await api.make_bot(h, "asha", config={"llm": {"provider": "gemini", "model": "gemini-2.5-flash"}, "embedding": {"provider": "fake", "model": "f"},
                                                "fallback_message": "Help desk: 0612-000000"})
    out = await api.chat(h, bot["id"], "OPD timings?")
    assert out["message"]["text"] == "Help desk: 0612-000000"
    assert any("no API key configured for gemini" in e for e in out["debug"]["errors"])


async def test_conversation_continues_and_history_is_persisted(api, client, uniq):
    _, h = await api.org_admin("hist", uniq)
    bot = await api.make_bot(h, "asha")
    await api.upload(h, bot["id"], "b.pdf", brochure_pdf(), title="Brochure")
    await drain_jobs()
    first = await api.chat(h, bot["id"], "What are the visiting hours?")
    cid = first["session"]["conversation_id"]
    assert "4:00 PM to 7:00 PM" in first["message"]["text"]
    second = await api.chat(h, bot["id"], "Which number do I call for an ambulance?", conversation_id=cid)
    assert second["session"]["conversation_id"] == cid and "108" in second["message"]["text"]
    # A new session (Reset) starts a different conversation.
    third = await api.chat(h, bot["id"], "hello")
    assert third["session"]["conversation_id"] != cid

    from uuid import UUID

    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Message

    async with session_scope(bypass=True) as s:
        roles = (await s.scalars(select(Message.role).where(Message.conversation_id == UUID(cid)).order_by(Message.id))).all()
    assert roles == ["user", "assistant", "user", "assistant"]


async def test_message_length_limit(api, client, uniq):
    _, h = await api.org_admin("len", uniq)
    bot = await api.make_bot(h, "asha")
    r = await client.post(f"/api/admin/bots/{bot['id']}/playground/messages", json={"text": "x" * 2001}, headers=h)
    assert r.status_code == 422


async def test_hindi_question_sets_language(api, client, uniq):
    _, h = await api.org_admin("hindi", uniq)
    bot = await api.make_bot(h, "asha")
    out = await api.chat(h, bot["id"], "ओपीडी का समय क्या है?")
    assert out["debug"]["lang"] == "hi"
