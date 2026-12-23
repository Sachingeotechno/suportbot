"""Monthly token usage and the per-org cost guard (design §12 'Cost guard').

Budget = organizations.settings.monthly_token_budget (tokens in + out per calendar month, UTC),
else the platform default DEFAULT_MONTHLY_TOKEN_BUDGET; None/0 means unlimited. When the month's
usage reaches it the bot stops calling the LLM and answers with its fallback message (server-side
steps such as confirmations still run).
"""

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Organization, UsageMonthly


def month_start(now: datetime | None = None) -> date:
    n = now or datetime.now(UTC)
    return date(n.year, n.month, 1)


def budget_of(org: Organization | None) -> int | None:
    b = (org.settings or {}).get("monthly_token_budget") if org else None
    if b is None:
        b = get_settings().default_monthly_token_budget
    return int(b) if b else None


async def status(s: AsyncSession, org_id: UUID) -> dict:
    org = await s.get(Organization, org_id)
    row = await s.get(UsageMonthly, (org_id, month_start()))
    used = (row.tokens_in + row.tokens_out) if row else 0
    budget = budget_of(org)
    return {"month": month_start().isoformat(), "tokens_in": row.tokens_in if row else 0, "tokens_out": row.tokens_out if row else 0,
            "used": used, "replies": row.replies if row else 0, "blocked": row.blocked if row else 0, "budget": budget,
            "remaining": max(0, budget - used) if budget else None, "exceeded": bool(budget and used >= budget)}


async def exceeded(s: AsyncSession, org_id: UUID) -> bool:
    org = await s.get(Organization, org_id)
    budget = budget_of(org)
    if not budget:
        return False
    used = await s.scalar(text("SELECT tokens_in + tokens_out FROM usage_monthly WHERE org_id = :o AND month = :m"),
                          {"o": org_id, "m": month_start()})
    return (used or 0) >= budget


async def record(s: AsyncSession, org_id: UUID, tokens_in: int, tokens_out: int, *, blocked: bool = False) -> None:
    await s.execute(text("""
        INSERT INTO usage_monthly (org_id, month, tokens_in, tokens_out, replies, blocked)
        VALUES (:o, :m, :ti, :to, 1, :b)
        ON CONFLICT (org_id, month) DO UPDATE SET tokens_in = usage_monthly.tokens_in + EXCLUDED.tokens_in,
          tokens_out = usage_monthly.tokens_out + EXCLUDED.tokens_out, replies = usage_monthly.replies + 1,
          blocked = usage_monthly.blocked + EXCLUDED.blocked, updated_at = now()"""),
        {"o": org_id, "m": month_start(), "ti": tokens_in, "to": tokens_out, "b": 1 if blocked else 0})
