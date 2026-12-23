"""Analytics (design §5 module 12, §8 'Quality loop'): computed live from conversations,
messages and records. Playground sessions are excluded. Days are bucketed in the bot's timezone."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from app.logs import mask_pii
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, not_found
from app.models import Bot, Conversation, Message
from app.services import knowledge

# USD per 1M tokens (input, output), matched by model-name prefix; unknown models show no cost.
PRICES = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o": (2.50, 10.00),
    "claude-haiku": (1.00, 5.00),
    "fake": (0.0, 0.0),
}
MAX_DAYS = 366


def price_for(model: str) -> tuple[float, float] | None:
    for prefix in sorted(PRICES, key=len, reverse=True):
        if model.startswith(prefix):
            return PRICES[prefix]
    return None


def period(bot: Bot, date_from: date | None, date_to: date | None) -> tuple[datetime, datetime, str, date, date]:
    """Inclusive local dates -> [start, end) UTC instants. Default: the last 30 days."""
    tz = (bot.draft_config or {}).get("timezone") or "Asia/Kolkata"
    today = datetime.now(ZoneInfo(tz)).date()
    d_to = date_to or today
    d_from = date_from or d_to - timedelta(days=29)
    if d_from > d_to:
        raise AppError(422, "validation_error", "from must not be after to", {"from": "after to"})
    if (d_to - d_from).days >= MAX_DAYS:
        raise AppError(422, "validation_error", "period is too long", {"from": f"at most {MAX_DAYS} days"})
    z = ZoneInfo(tz)
    start = datetime.combine(d_from, datetime.min.time(), z).astimezone(UTC)
    end = datetime.combine(d_to + timedelta(days=1), datetime.min.time(), z).astimezone(UTC)
    return start, end, tz, d_from, d_to


_CONV = "c.bot_id = :bot AND c.org_id = :org AND c.channel <> 'playground'"


async def summary(s: AsyncSession, bot: Bot, date_from: date | None, date_to: date | None) -> dict:
    start, end, tz, d_from, d_to = period(bot, date_from, date_to)
    p = {"bot": bot.id, "org": bot.org_id, "start": start, "end": end}
    conv = (await s.execute(text(f"""
        SELECT count(*) AS conversations,
               count(*) FILTER (WHERE c.handoff_at IS NOT NULL) AS handoffs,
               count(*) FILTER (WHERE c.outcome = 'booked') AS booked_conversations,
               count(*) FILTER (WHERE c.handoff_at IS NULL AND NOT EXISTS (
                   SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND (m.unanswered OR m.feedback = -1))) AS resolved
        FROM conversations c WHERE {_CONV} AND c.started_at >= :start AND c.started_at < :end"""), p)).one()
    msg = (await s.execute(text(f"""
        SELECT count(*) FILTER (WHERE m.role = 'user') AS user_messages,
               count(*) FILTER (WHERE m.role = 'assistant') AS bot_replies,
               count(*) FILTER (WHERE m.role = 'operator') AS operator_replies,
               count(*) FILTER (WHERE m.feedback = 1) AS thumbs_up,
               count(*) FILTER (WHERE m.feedback = -1) AS thumbs_down,
               count(*) FILTER (WHERE m.unanswered) AS unanswered,
               coalesce(sum(m.tokens_in), 0) AS tokens_in, coalesce(sum(m.tokens_out), 0) AS tokens_out,
               avg(m.latency_ms) FILTER (WHERE m.role = 'assistant') AS avg_latency_ms
        FROM messages m JOIN conversations c ON c.id = m.conversation_id
        WHERE {_CONV} AND m.created_at >= :start AND m.created_at < :end"""), p)).one()
    bookings = await s.scalar(text(
        "SELECT count(*) FROM records WHERE bot_id = :bot AND org_id = :org AND created_via = 'bot' AND created_at >= :start AND created_at < :end"), p)
    model = ((bot.draft_config or {}).get("llm") or {}).get("model") or ""
    price = price_for(model)
    cost = round((msg.tokens_in * price[0] + msg.tokens_out * price[1]) / 1_000_000, 4) if price else None
    n = conv.conversations
    return {
        "from": d_from, "to": d_to, "timezone": tz,
        "conversations": n, "handoffs": conv.handoffs, "bookings": bookings or 0,
        "resolution_rate": round(conv.resolved / n, 3) if n else None,
        "handoff_rate": round(conv.handoffs / n, 3) if n else None,
        "user_messages": msg.user_messages, "bot_replies": msg.bot_replies, "operator_replies": msg.operator_replies,
        "thumbs_up": msg.thumbs_up, "thumbs_down": msg.thumbs_down, "unanswered": msg.unanswered,
        "tokens_in": msg.tokens_in, "tokens_out": msg.tokens_out,
        "avg_latency_ms": int(msg.avg_latency_ms) if msg.avg_latency_ms is not None else None,
        "llm_model": model, "llm_cost_usd": cost,
    }


async def timeseries(s: AsyncSession, bot: Bot, date_from: date | None, date_to: date | None) -> dict:
    start, end, tz, d_from, d_to = period(bot, date_from, date_to)
    p = {"bot": bot.id, "org": bot.org_id, "start": start, "end": end, "tz": tz, "d_from": d_from, "d_to": d_to}
    rows = (await s.execute(text(f"""
        WITH days AS (SELECT generate_series(CAST(:d_from AS date), CAST(:d_to AS date), interval '1 day')::date AS day),
        conv AS (SELECT (c.started_at AT TIME ZONE :tz)::date AS day, count(*) AS n FROM conversations c
                 WHERE {_CONV} AND c.started_at >= :start AND c.started_at < :end GROUP BY 1),
        hand AS (SELECT (c.handoff_at AT TIME ZONE :tz)::date AS day, count(*) AS n FROM conversations c
                 WHERE {_CONV} AND c.handoff_at >= :start AND c.handoff_at < :end GROUP BY 1),
        book AS (SELECT (r.created_at AT TIME ZONE :tz)::date AS day, count(*) AS n FROM records r
                 WHERE r.bot_id = :bot AND r.org_id = :org AND r.created_via = 'bot' AND r.created_at >= :start AND r.created_at < :end GROUP BY 1),
        msgs AS (SELECT (m.created_at AT TIME ZONE :tz)::date AS day, count(*) AS n FROM messages m JOIN conversations c ON c.id = m.conversation_id
                 WHERE {_CONV} AND m.role = 'user' AND m.created_at >= :start AND m.created_at < :end GROUP BY 1)
        SELECT d.day, coalesce(conv.n, 0) AS conversations, coalesce(book.n, 0) AS bookings,
               coalesce(hand.n, 0) AS handoffs, coalesce(msgs.n, 0) AS messages
        FROM days d LEFT JOIN conv USING (day) LEFT JOIN book USING (day) LEFT JOIN hand USING (day) LEFT JOIN msgs USING (day)
        ORDER BY d.day"""), p)).all()
    return {"from": d_from, "to": d_to, "timezone": tz,
            "days": [{"day": r.day, "conversations": r.conversations, "bookings": r.bookings, "handoffs": r.handoffs, "messages": r.messages}
                     for r in rows]}


async def top_questions(s: AsyncSession, bot: Bot, date_from: date | None, date_to: date | None, limit: int = 10) -> list[dict]:
    """The first message of each conversation, normalised and grouped."""
    start, end, *_ = period(bot, date_from, date_to)
    rows = (await s.execute(text(f"""
        WITH firsts AS (
            SELECT DISTINCT ON (m.conversation_id) lower(btrim(regexp_replace(m.content, '\\s+', ' ', 'g'))) AS q
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE {_CONV} AND m.role = 'user' AND c.started_at >= :start AND c.started_at < :end
            ORDER BY m.conversation_id, m.id)
        SELECT q, count(*) AS n FROM firsts WHERE length(q) >= 4 GROUP BY q ORDER BY n DESC, q LIMIT :limit"""),
        {"bot": bot.id, "org": bot.org_id, "start": start, "end": end, "limit": limit})).all()
    return [{"question": mask_pii(r.q), "count": r.n} for r in rows]


async def unanswered(s: AsyncSession, bot: Bot, *, page: int, size: int) -> tuple[list[dict], int]:
    base = f"""FROM messages m JOIN conversations c ON c.id = m.conversation_id
               WHERE {_CONV} AND m.role = 'assistant' AND (m.unanswered OR m.feedback = -1) AND m.reviewed_at IS NULL"""
    p = {"bot": bot.id, "org": bot.org_id}
    total = await s.scalar(text(f"SELECT count(*) {base}"), p) or 0
    rows = (await s.execute(text(f"""
        SELECT m.id, m.conversation_id, m.content AS reply, m.unanswered, m.feedback, m.created_at,
               (SELECT u.content FROM messages u WHERE u.conversation_id = m.conversation_id AND u.role = 'user' AND u.id < m.id
                ORDER BY u.id DESC LIMIT 1) AS question
        {base} ORDER BY m.id DESC OFFSET :off LIMIT :lim"""), {**p, "off": (page - 1) * size, "lim": size})).all()
    return [{"message_id": r.id, "conversation_id": str(r.conversation_id), "question": mask_pii(r.question or ""), "reply": mask_pii(r.reply or ""),
             "reason": "thumbs_down" if r.feedback == -1 else "no_answer", "created_at": r.created_at} for r in rows], total


async def _review_target(s: AsyncSession, bot: Bot, message_id: int) -> Message:
    m = await s.get(Message, message_id)
    conv = await s.get(Conversation, m.conversation_id) if m else None
    if m is None or conv is None or conv.bot_id != bot.id or m.role != "assistant":
        raise not_found("message")
    return m


async def answer_unanswered(s: AsyncSession, bot: Bot, message_id: int, *, question: str, answer: str, actor: UUID, ip: str | None):
    """One click turns a question into a Q&A knowledge pair (design §8)."""
    m = await _review_target(s, bot, message_id)
    src = await knowledge.create_source(s, org_id=bot.org_id, bot_id=bot.id, kind="qa", title=None, upload=None, url=None,
                                        question=question, answer=answer, actor=actor, ip=ip)
    m.reviewed_at = datetime.now(UTC)
    return src


async def dismiss_unanswered(s: AsyncSession, bot: Bot, message_id: int) -> None:
    m = await _review_target(s, bot, message_id)
    m.reviewed_at = datetime.now(UTC)
