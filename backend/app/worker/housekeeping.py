"""Nightly retention + housekeeping (design §12 'Data retention', §15 phase 6).

- Conversations whose last message is older than the org's `retention_days` (or
  RETENTION_DEFAULT_DAYS) are deleted with their messages; records keep their data but lose the
  link (conversation_id/contact_id set to NULL). Contacts left without conversations go too.
- Finished jobs > 30 days, expired refresh tokens > 1 day, webhook deliveries > 90 days.
The worker enqueues one `retention` job per UTC day after RETENTION_HOUR_UTC (`maybe_schedule`).
"""

import logging
import os
import socket
from datetime import UTC, datetime

from sqlalchemy import text

from app.config import get_settings
from app.db import session_scope

log = logging.getLogger("supportbot.housekeeping")
WORKER_NAME = f"{socket.gethostname()}:{os.getpid()}"


async def heartbeat(info: dict | None = None) -> None:
    async with session_scope(bypass=True) as s:
        await s.execute(text("""INSERT INTO worker_heartbeats (name, seen_at, info) VALUES (:n, now(), CAST(:i AS jsonb))
                                ON CONFLICT (name) DO UPDATE SET seen_at = now(), info = EXCLUDED.info"""),
                        {"n": WORKER_NAME, "i": __import__("json").dumps(info or {})})
        await s.execute(text("DELETE FROM worker_heartbeats WHERE seen_at < now() - interval '1 day'"))


async def maybe_schedule(now: datetime | None = None) -> bool:
    """Enqueue today's retention job once (safe with several workers: advisory lock + existence check)."""
    now = now or datetime.now(UTC)
    if now.hour < get_settings().retention_hour_utc:
        return False
    day = now.date().isoformat()
    async with session_scope(bypass=True) as s:
        await s.execute(text("SELECT pg_advisory_xact_lock(hashtext('supportbot.retention'))"))
        exists = await s.scalar(text("SELECT 1 FROM jobs WHERE kind = 'retention' AND payload->>'day' = :d LIMIT 1"), {"d": day})
        if exists:
            return False
        await s.execute(text("INSERT INTO jobs (kind, payload) VALUES ('retention', CAST(:p AS jsonb))"), {"p": f'{{"day": "{day}"}}'})
    return True


async def run_retention(payload: dict | None = None, attempt: int = 1) -> dict:
    default = get_settings().retention_default_days
    totals = {"conversations": 0, "contacts": 0, "jobs": 0, "refresh_tokens": 0, "webhook_deliveries": 0}
    async with session_scope(bypass=True) as s:
        orgs = (await s.execute(text("SELECT id, settings FROM organizations"))).all()
    for org in orgs:
        days = (org.settings or {}).get("retention_days") or default
        if not days:
            continue
        async with session_scope(org_id=org.id) as s:
            cutoff = text("now() - make_interval(days => :days)")
            ids = [r[0] for r in (await s.execute(text(
                f"SELECT id FROM conversations WHERE org_id = :o AND last_message_at < {cutoff.text} AND mode <> 'human' LIMIT 50000"),
                {"o": org.id, "days": int(days)})).all()]
            if ids:
                await s.execute(text("UPDATE records SET conversation_id = NULL WHERE org_id = :o AND conversation_id = ANY(:ids)"),
                                {"o": org.id, "ids": ids})
                n = (await s.execute(text("DELETE FROM conversations WHERE org_id = :o AND id = ANY(:ids)"), {"o": org.id, "ids": ids})).rowcount
                totals["conversations"] += n
            orphans = [r[0] for r in (await s.execute(text(
                f"""SELECT c.id FROM contacts c WHERE c.org_id = :o AND c.created_at < {cutoff.text}
                    AND NOT EXISTS (SELECT 1 FROM conversations v WHERE v.contact_id = c.id) LIMIT 50000"""),
                {"o": org.id, "days": int(days)})).all()]
            if orphans:
                await s.execute(text("UPDATE records SET contact_id = NULL WHERE org_id = :o AND contact_id = ANY(:ids)"), {"o": org.id, "ids": orphans})
                totals["contacts"] += (await s.execute(text("DELETE FROM contacts WHERE org_id = :o AND id = ANY(:ids)"),
                                                       {"o": org.id, "ids": orphans})).rowcount
            if ids or orphans:
                await s.execute(text("""INSERT INTO audit_logs (org_id, action, target_type, diff)
                                        VALUES (:o, 'retention.purge', 'organization', CAST(:d AS jsonb))"""),
                                {"o": org.id, "d": __import__("json").dumps({"days": int(days), "conversations": len(ids), "contacts": len(orphans)})})
    async with session_scope(bypass=True) as s:
        totals["jobs"] = (await s.execute(text(
            "DELETE FROM jobs WHERE status IN ('done', 'failed') AND created_at < now() - interval '30 days'"))).rowcount
        totals["refresh_tokens"] = (await s.execute(text("DELETE FROM refresh_tokens WHERE expires_at < now() - interval '1 day'"))).rowcount
        totals["webhook_deliveries"] = (await s.execute(text(
            "DELETE FROM webhook_deliveries WHERE created_at < now() - interval '90 days'"))).rowcount
    log.info("retention done", extra={"purged": totals})
    return totals
