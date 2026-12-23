"""Conversations inbox and live handoff (design §5 module 11, §7 'If mode = human').

Every channel (widget, WhatsApp, server API) enters through `inbound()`: in bot mode the
orchestrator answers; in human mode the message is stored and operators are notified.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Text, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_scope
from app.errors import AppError, conflict, not_found
from app.models import Bot, Contact, Conversation, Entity, Job, Message, Record, User
from app.services import audit
from app.services.live import publish

VISIBLE_ROLES = ("user", "assistant", "operator", "system")


# ---------- inbound (all channels) ----------

async def inbound(*, org_id: UUID, conversation_id: UUID, snapshot: dict, text: str, payload: str | None = None,
                  lang: str | None = None, external_id: str | None = None) -> AsyncIterator[tuple[str, dict]]:
    from app.engine.orchestrator import handle_message

    async with session_scope(org_id=org_id) as s:
        if external_id and await s.scalar(select(Message.id).where(Message.external_id == external_id)):
            return  # channel retry of a message we already have
        conv = await s.get(Conversation, conversation_id)
        human = conv.mode != "bot"
        if human:
            m = Message(conversation_id=conv.id, role="user", content=text, external_id=external_id)
            s.add(m)
            conv.last_message_at = datetime.now(UTC)
            await s.flush()
            await publish(s, "message", org_id, conv.id, message_id=m.id, role="user", bot_id=str(conv.bot_id))
    if human:
        yield "message", {"id": None, "text": "", "buttons": [], "citations": [], "mode": "human"}
        return
    async for ev in handle_message(org_id=org_id, conversation_id=conversation_id, snapshot=snapshot, text=text,
                                   payload=payload, lang=lang, external_id=external_id):
        yield ev


# ---------- inbox ----------

def _preview(text: str | None) -> str:
    t = " ".join((text or "").split())
    return t[:120] + ("…" if len(t) > 120 else "")


async def list_conversations(s: AsyncSession, org_id: UUID, *, bot_id: UUID | None, mode: str | None, channel: str | None,
                             outcome: str | None, q: str | None, date_from: datetime | None, date_to: datetime | None,
                             page: int, size: int) -> tuple[list[dict], int]:
    conds = [Conversation.org_id == org_id, Conversation.channel != "playground"]
    if bot_id:
        conds.append(Conversation.bot_id == bot_id)
    if mode:
        conds.append(Conversation.mode == mode)
    if channel:
        conds.append(Conversation.channel == channel)
    if outcome:
        conds.append(Conversation.outcome == outcome)
    if date_from:
        conds.append(Conversation.last_message_at >= date_from)
    if date_to:
        conds.append(Conversation.last_message_at < date_to)
    if q:
        like = f"%{q.strip()}%"
        conds.append(or_(
            Conversation.id.in_(select(Message.conversation_id).where(Message.content.ilike(like))),
            Conversation.contact_id.in_(select(Contact.id).where(or_(Contact.name.ilike(like), Contact.phone.ilike(like)))),
            cast(Conversation.id, Text).ilike(like),
        ))
    total = await s.scalar(select(func.count()).select_from(Conversation).where(*conds)) or 0
    rows = (await s.execute(
        select(Conversation, Contact, Bot.name)
        .outerjoin(Contact, Contact.id == Conversation.contact_id)
        .join(Bot, Bot.id == Conversation.bot_id)
        .where(*conds)
        # Waiting handoffs first, then most recent.
        .order_by((Conversation.mode == "human").desc(), Conversation.last_message_at.desc())
        .offset((page - 1) * size).limit(size)
    )).all()
    ids = [c.id for c, _, _ in rows]
    last: dict[UUID, Message] = {}
    counts: dict[UUID, int] = {}
    if ids:
        sub = (select(Message.conversation_id, func.max(Message.id).label("mid"), func.count().label("n"))
               .where(Message.conversation_id.in_(ids), Message.role.in_(VISIBLE_ROLES)).group_by(Message.conversation_id).subquery())
        for m, n in (await s.execute(select(Message, sub.c.n).join(sub, Message.id == sub.c.mid))).all():
            last[m.conversation_id], counts[m.conversation_id] = m, n
    out = []
    for c, contact, bot_name in rows:
        lm = last.get(c.id)
        out.append({
            "id": str(c.id), "bot_id": str(c.bot_id), "bot_name": bot_name, "channel": c.channel, "mode": c.mode,
            "outcome": c.outcome, "assigned_to": str(c.assigned_to) if c.assigned_to else None,
            "handoff_reason": c.handoff_reason, "handoff_at": c.handoff_at,
            "contact": _contact(contact), "started_at": c.started_at, "last_message_at": c.last_message_at,
            "last_message": {"role": lm.role, "text": _preview(lm.content)} if lm else None, "message_count": counts.get(c.id, 0),
            "waiting": c.mode == "human" and lm is not None and lm.role == "user",
        })
    return out, total


def _contact(c: Contact | None) -> dict | None:
    if c is None:
        return None
    return {"id": str(c.id), "channel": c.channel, "name": c.name, "phone": c.phone, "external_id": c.external_id if c.channel != "widget" else None}


async def get_conversation(s: AsyncSession, org_id: UUID, conversation_id: UUID) -> Conversation:
    c = await s.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.org_id == org_id))
    if c is None:
        raise not_found("conversation")
    return c


async def message_out(s: AsyncSession, rows: list[Message]) -> list[dict]:
    authors = {m.author_id for m in rows if m.author_id}
    names = {u.id: (u.full_name or u.email) for u in (await s.scalars(select(User).where(User.id.in_(authors)))).all()} if authors else {}
    out = []
    for m in rows:
        meta = m.meta or {}
        item = {"id": m.id, "role": m.role, "text": m.content or "", "created_at": m.created_at, "citations": m.citations or [],
                "record": meta.get("record"), "buttons": meta.get("buttons") or [], "feedback": m.feedback, "unanswered": m.unanswered,
                "author": names.get(m.author_id) if m.author_id else None}
        if m.role == "tool":
            item.update(tool_name=m.tool_name, tool_args=m.tool_args, tool_result=m.tool_result, latency_ms=m.latency_ms)
        if m.role == "assistant":
            item.update(tokens_in=m.tokens_in, tokens_out=m.tokens_out, latency_ms=m.latency_ms)
        out.append(item)
    return out


async def conversation_detail(s: AsyncSession, c: Conversation) -> dict:
    rows = (await s.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.id).limit(500))).all()
    contact = await s.get(Contact, c.contact_id) if c.contact_id else None
    bot = await s.get(Bot, c.bot_id)
    recs = (await s.execute(select(Record, Entity.key, Entity.label).join(Entity, Entity.id == Record.entity_id)
                            .where(Record.conversation_id == c.id).order_by(Record.created_at))).all()
    assignee = await s.get(User, c.assigned_to) if c.assigned_to else None
    return {
        "id": str(c.id), "bot_id": str(c.bot_id), "bot_name": bot.name if bot else None, "channel": c.channel, "mode": c.mode,
        "outcome": c.outcome, "handoff_reason": c.handoff_reason, "handoff_at": c.handoff_at,
        "assigned_to": str(c.assigned_to) if c.assigned_to else None,
        "assigned_name": (assignee.full_name or assignee.email) if assignee else None,
        "lang": (c.state or {}).get("lang"), "contact": _contact(contact), "started_at": c.started_at, "last_message_at": c.last_message_at,
        "messages": await message_out(s, list(rows)),
        "records": [{"id": str(r.id), "entity": key, "entity_label": (label or {}).get("en") or key, "ref_code": r.ref_code, "status": r.status,
                     "created_at": r.created_at} for r, key, label in recs],
    }


# ---------- handoff / takeover ----------

def _who(user: User) -> str:
    return user.full_name or user.email.split("@")[0]


async def _system(s: AsyncSession, c: Conversation, text: str) -> Message:
    m = Message(conversation_id=c.id, role="system", content=text)
    s.add(m)
    await s.flush()
    return m


async def takeover(s: AsyncSession, c: Conversation, user: User, *, ip: str | None) -> Conversation:
    if c.channel == "playground":
        raise AppError(422, "validation_error", "playground sessions cannot be taken over")
    if c.mode == "closed":
        raise conflict("this conversation is closed")
    if c.mode == "human" and c.assigned_to == user.id:
        return c
    previous = c.assigned_to
    c.mode, c.assigned_to = "human", user.id
    if c.handoff_at is None:
        c.handoff_at, c.handoff_reason = datetime.now(UTC), c.handoff_reason or "operator takeover"
    c.outcome = "handoff"
    state = dict(c.state or {})
    state.pop("pending_action", None)  # the operator is in charge now
    c.state = state
    m = await _system(s, c, f"{_who(user)} joined the chat")
    await publish(s, "mode", c.org_id, c.id, mode="human", message_id=m.id, assigned_to=str(user.id), bot_id=str(c.bot_id))
    await audit.log(s, action="conversation.takeover", org_id=c.org_id, user_id=user.id, target_type="conversation", target_id=c.id,
                    diff={"from": str(previous) if previous else None}, ip=ip)
    return c


async def operator_reply(s: AsyncSession, c: Conversation, user: User, text: str, *, is_admin: bool) -> Message:
    if c.mode != "human":
        raise conflict("take over the conversation before replying")
    if c.assigned_to != user.id and not is_admin:
        raise conflict("another operator is handling this conversation; take it over first")
    m = Message(conversation_id=c.id, role="operator", content=text, author_id=user.id)
    s.add(m)
    c.last_message_at = datetime.now(UTC)
    await s.flush()
    await publish(s, "message", c.org_id, c.id, message_id=m.id, role="operator", bot_id=str(c.bot_id))
    if c.channel == "whatsapp":
        s.add(Job(kind="whatsapp_send", payload={"org_id": str(c.org_id), "conversation_id": str(c.id), "text": text}))
    return m


async def release(s: AsyncSession, c: Conversation, user: User, *, ip: str | None) -> Conversation:
    if c.mode != "human":
        raise conflict("the bot already handles this conversation")
    c.mode, c.assigned_to = "bot", None
    m = await _system(s, c, f"{_who(user)} left the chat; the assistant will continue")
    await publish(s, "mode", c.org_id, c.id, mode="bot", message_id=m.id, bot_id=str(c.bot_id))
    await audit.log(s, action="conversation.release", org_id=c.org_id, user_id=user.id, target_type="conversation", target_id=c.id, diff={}, ip=ip)
    return c


async def bot_handoff(s: AsyncSession, c: Conversation, reason: str) -> None:
    """The bot hands the chat to people (handoff_to_human tool)."""
    if c.mode != "bot" or c.channel == "playground":
        return
    c.mode, c.outcome = "human", "handoff"
    c.handoff_at, c.handoff_reason = datetime.now(UTC), reason[:300] or "user asked for a person"
    await publish(s, "handoff", c.org_id, c.id, reason=c.handoff_reason, bot_id=str(c.bot_id))


async def waiting_count(s: AsyncSession, org_id: UUID) -> int:
    """Handoffs whose last visible message is from the user (someone is waiting)."""
    last = (select(Message.conversation_id, func.max(Message.id).label("mid"))
            .where(Message.role.in_(VISIBLE_ROLES)).group_by(Message.conversation_id).subquery())
    return await s.scalar(
        select(func.count()).select_from(Conversation)
        .join(last, last.c.conversation_id == Conversation.id)
        .join(Message, and_(Message.id == last.c.mid, Message.role == "user"))
        .where(Conversation.org_id == org_id, Conversation.mode == "human")
    ) or 0
