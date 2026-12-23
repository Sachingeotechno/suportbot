"""Background worker: polls the jobs table with FOR UPDATE SKIP LOCKED.

Handlers register by job kind: `ingest_source` (phase 2), `notify_webhook` (phase 3),
`notify_sms`, `whatsapp_inbound`, `whatsapp_send` (phase 5), `retention` (phase 6), `noop`.
Every 30 s the loop writes a heartbeat (for /health) and enqueues the nightly retention job.
Run:  python -m app.worker.run
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger("supportbot.worker")
MAX_ATTEMPTS = 3
POLL_SECONDS = 2.0
TICK_SECONDS = 30.0
STATS = {"done": 0, "failed": 0, "retried": 0}


def max_attempts(kind: str) -> int:
    if kind == "notify_webhook":
        from app.config import get_settings

        return get_settings().webhook_max_attempts
    return MAX_ATTEMPTS

Handler = Callable[[dict, int], Awaitable[None]]  # (payload, attempt number starting at 1)
HANDLERS: dict[str, Handler] = {}


def handler(kind: str):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


@handler("noop")
async def _noop(payload: dict, attempt: int) -> None:
    log.info("noop job %s", payload)


def _register_builtin() -> None:
    from app.rag.ingest import MAX_ATTEMPTS as _ingest_max, ingest_source

    assert _ingest_max == MAX_ATTEMPTS
    HANDLERS["ingest_source"] = ingest_source
    from app.worker.notify import notify_webhook

    HANDLERS["notify_webhook"] = notify_webhook
    from app.worker.sms import notify_sms

    HANDLERS["notify_sms"] = notify_sms
    from app.channels.whatsapp import whatsapp_inbound, whatsapp_send

    HANDLERS["whatsapp_inbound"] = whatsapp_inbound
    HANDLERS["whatsapp_send"] = whatsapp_send
    from app.worker.housekeeping import run_retention

    async def _retention(payload: dict, attempt: int) -> None:
        await run_retention(payload, attempt)

    HANDLERS["retention"] = _retention


_register_builtin()


async def run_once() -> bool:
    """Claim and run one job. Returns False when the queue is empty."""
    async with session_scope(bypass=True) as s:
        row = (
            await s.execute(
                text(
                    "SELECT id, kind, payload, attempts FROM jobs"
                    " WHERE status = 'queued' AND run_after <= now()"
                    " ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1"
                )
            )
        ).first()
        if row is None:
            return False
        await s.execute(text("UPDATE jobs SET status='processing', attempts=attempts+1 WHERE id=:id"), {"id": row.id})
    try:
        fn = HANDLERS.get(row.kind)
        if fn is None:
            raise RuntimeError(f"no handler for job kind {row.kind!r}")
        await fn(row.payload, row.attempts + 1)
    except Exception as e:  # noqa: BLE001 — record any failure on the job
        attempts = row.attempts + 1
        status = "failed" if attempts >= max_attempts(row.kind) else "queued"
        STATS["failed" if status == "failed" else "retried"] += 1
        async with session_scope(bypass=True) as s:
            await s.execute(
                text("UPDATE jobs SET status=:st, last_error=:err, run_after=now() + make_interval(secs => :delay) WHERE id=:id"),
                {"st": status, "err": str(e)[:2000], "delay": 10 * attempts, "id": row.id},
            )
        log.exception("job %s (%s) failed", row.id, row.kind)
        if status == "failed":
            await _on_final_failure(row.kind, row.payload, str(e))
    else:
        STATS["done"] += 1
        async with session_scope(bypass=True) as s:
            await s.execute(text("UPDATE jobs SET status='done' WHERE id=:id"), {"id": row.id})
    return True


async def _on_final_failure(kind: str, payload: dict, error: str) -> None:
    if kind == "notify_webhook" and payload.get("delivery_id"):
        from app.worker.notify import mark_failed

        await mark_failed(payload, error)


async def tick() -> None:
    from app.worker.housekeeping import heartbeat, maybe_schedule

    await heartbeat(dict(STATS))
    await maybe_schedule()


async def main() -> None:
    from app.config import get_settings
    from app.logs import setup

    setup(get_settings().log_format, get_settings().log_level)
    log.info("worker started")
    next_tick = 0.0
    while True:
        try:
            if time.monotonic() >= next_tick:
                next_tick = time.monotonic() + TICK_SECONDS
                await tick()
            if not await run_once():
                await asyncio.sleep(POLL_SECONDS)
        except Exception:  # noqa: BLE001 — keep the loop alive across DB blips
            log.exception("worker loop error")
            await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
