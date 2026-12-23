"""WhatsApp Cloud API adapter (design §11 'Later channels').

Inbound:  POST /api/v1/webhooks/whatsapp (signature-checked) -> one `whatsapp_inbound` job per
          message -> the same inbound()/orchestrator path as the widget.
Outbound: replies as text; Confirm/Edit buttons as interactive reply buttons (max 3, title <= 20
          chars); the token card is already in the reply text. Operator replies: `whatsapp_send`.
Channel config: {phone_number_id, verify_token, access_token_secret, app_secret_secret}; the two
secrets are org secrets referenced by NAME.
"""

import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.models import Bot, BotVersion, Channel, Contact, Conversation, Secret
from app.security import decrypt_secret

log = logging.getLogger("supportbot.whatsapp")
UNSUPPORTED = "Sorry, I can only read text messages here. Please type your question."


class WhatsAppError(Exception):
    pass


def graph_client() -> httpx.AsyncClient:
    """Factory (tests replace it with a MockTransport client)."""
    return httpx.AsyncClient(timeout=15)


def signature_ok(app_secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def to_whatsapp_text(md: str) -> str:
    """Our replies are light markdown; WhatsApp uses *bold* and _italic_."""
    t = re.sub(r"\[(\d{1,2})\]", "", md)               # citation markers
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", t)            # bold
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.M)        # headings
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", t)  # links
    return re.sub(r"[ \t]+\n", "\n", t).strip()


def parse_inbound(value: dict) -> list[dict]:
    """Messages from one webhook `change.value`: [{wamid, from, name, text, payload}]."""
    names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
    out = []
    for m in value.get("messages") or []:
        item = {"wamid": m.get("id"), "from": m.get("from"), "name": names.get(m.get("from")), "text": None, "payload": None}
        t = m.get("type")
        if t == "text":
            item["text"] = (m.get("text") or {}).get("body") or ""
        elif t == "interactive":
            reply = (m.get("interactive") or {}).get("button_reply") or (m.get("interactive") or {}).get("list_reply") or {}
            item["text"], item["payload"] = reply.get("title") or "", reply.get("id")
        elif t == "button":
            b = m.get("button") or {}
            item["text"], item["payload"] = b.get("text") or "", b.get("payload")
        if item["wamid"] and item["from"]:
            out.append(item)
    return out


async def _secret(org_id: UUID, name: str | None) -> str | None:
    if not name:
        return None
    async with session_scope(org_id=org_id) as s:
        sec = await s.scalar(select(Secret).where(Secret.org_id == org_id, Secret.name == name))
        return decrypt_secret(sec.ciphertext) if sec else None


async def channel_secrets(ch: Channel) -> tuple[str | None, str | None]:
    """(access token, app secret)"""
    return await _secret(ch.org_id, ch.config.get("access_token_secret")), await _secret(ch.org_id, ch.config.get("app_secret_secret"))


async def send(ch: Channel, to: str, text: str, buttons: list[dict] | None = None) -> None:
    token, _ = await channel_secrets(ch)
    if not token:
        raise WhatsAppError("the WhatsApp access token secret is missing")
    body_text = to_whatsapp_text(text) or "…"
    if buttons:
        msg = {"type": "interactive", "interactive": {
            "type": "button", "body": {"text": body_text[:1024]},
            "action": {"buttons": [{"type": "reply", "reply": {"id": b["payload"][:256], "title": b["label"][:20]}} for b in buttons[:3]]}}}
    else:
        msg = {"type": "text", "text": {"body": body_text[:4096], "preview_url": False}}
    url = f"{get_settings().whatsapp_graph_url}/{ch.config['phone_number_id']}/messages"
    async with graph_client() as c:
        try:
            r = await c.post(url, json={"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, **msg},
                             headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            raise WhatsAppError(f"send failed: {type(e).__name__}") from e
    if r.status_code >= 300:
        raise WhatsAppError(f"send failed: HTTP {r.status_code} {r.text[:200]}")


async def whatsapp_inbound(payload: dict, attempt: int) -> None:
    from app.services.conversations import inbound

    org_id, channel_id = UUID(payload["org_id"]), UUID(payload["channel_id"])
    hours = get_settings().chat_session_hours
    async with session_scope(org_id=org_id) as s:
        ch = await s.get(Channel, channel_id)
        bot = await s.get(Bot, ch.bot_id) if ch else None
        if ch is None or not ch.enabled or bot is None:
            return
        s.expunge(ch)
        live = bot.status == "live" and bot.published_version_id is not None
        version = await s.get(BotVersion, bot.published_version_id) if live else None
        snapshot = version.snapshot if version else None
        contact = await s.scalar(select(Contact).where(Contact.bot_id == bot.id, Contact.channel == "whatsapp", Contact.external_id == payload["from"]))
        if contact is None:
            contact = Contact(org_id=org_id, bot_id=bot.id, channel="whatsapp", external_id=payload["from"], phone=payload["from"],
                              name=payload.get("name"))
            s.add(contact)
            await s.flush()
        elif payload.get("name") and contact.name != payload["name"]:
            contact.name = payload["name"]
        conv = None
        if live:
            conv = await s.scalar(select(Conversation).where(
                Conversation.contact_id == contact.id, Conversation.channel == "whatsapp", Conversation.mode != "closed",
                Conversation.last_message_at >= datetime.now(UTC) - timedelta(hours=hours)).order_by(Conversation.last_message_at.desc()).limit(1))
            if conv is None:
                conv = Conversation(org_id=org_id, bot_id=bot.id, bot_version_id=version.id, contact_id=contact.id, channel="whatsapp", state={})
                s.add(conv)
                await s.flush()
            else:
                conv.bot_version_id = version.id
        conv_id = conv.id if conv else None
    if not live:
        log.info("whatsapp message for bot %s ignored: bot not live", ch.bot_id)
        return
    if payload.get("text") is None:
        await send(ch, payload["from"], UNSUPPORTED)
        return
    message: dict | None = None
    async for ev, data in inbound(org_id=org_id, conversation_id=conv_id, snapshot=snapshot, text=(payload["text"] or "")[:2000],
                                  payload=payload.get("payload"), external_id=payload["wamid"]):
        if ev == "message":
            message = data
    if message and message.get("text"):
        await send(ch, payload["from"], message["text"], message.get("buttons") or None)


async def whatsapp_send(payload: dict, attempt: int) -> None:
    """An operator's reply in a WhatsApp conversation."""
    org_id = UUID(payload["org_id"])
    async with session_scope(org_id=org_id) as s:
        conv = await s.get(Conversation, UUID(payload["conversation_id"]))
        contact = await s.get(Contact, conv.contact_id) if conv and conv.contact_id else None
        ch = await s.scalar(select(Channel).where(Channel.bot_id == conv.bot_id, Channel.kind == "whatsapp")) if conv else None
        if ch is None or contact is None:
            return
        s.expunge(ch)
    await send(ch, contact.external_id, payload["text"])
