"""Live updates for operators and visitors (design §10 'GET /handoff/stream') over Postgres
LISTEN/NOTIFY, so it works across API processes with no Redis.

publish() runs `pg_notify` inside the caller's transaction: the event is delivered only if the
write commits. Payloads carry ids only; streams re-read the database (with RLS) for content.
Each API process keeps one listening connection and fans events out to in-process queues.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from uuid import UUID

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings

log = logging.getLogger("supportbot.live")
CHANNEL = "supportbot_live"


async def publish(s: AsyncSession, kind: str, org_id: UUID, conversation_id: UUID | None = None, **extra) -> None:
    payload = {"kind": kind, "org_id": str(org_id), "conversation_id": str(conversation_id) if conversation_id else None, **extra}
    await s.execute(text("SELECT pg_notify(:ch, :p)"), {"ch": CHANNEL, "p": json.dumps(payload, default=str)[:7000]})


class Hub:
    def __init__(self) -> None:
        self._conn: asyncpg.Connection | None = None
        self._subs: set[tuple[asyncio.Queue, Callable[[dict], bool]]] = set()
        self._lock = asyncio.Lock()

    def _dsn(self) -> str:
        return get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    def _on_notify(self, _conn, _pid, _channel, raw: str) -> None:
        try:
            ev = json.loads(raw)
        except ValueError:
            return
        for q, match in list(self._subs):
            if match(ev) and q.qsize() < 100:
                q.put_nowait(ev)

    def _on_lost(self, _conn) -> None:
        log.warning("live listener connection lost; will reconnect on next subscribe")
        self._conn = None

    async def _ensure(self) -> None:
        async with self._lock:
            if self._conn is not None and not self._conn.is_closed():
                return
            conn = await asyncpg.connect(self._dsn())
            await conn.add_listener(CHANNEL, self._on_notify)
            conn.add_termination_listener(self._on_lost)
            self._conn = conn

    @contextlib.asynccontextmanager
    async def subscribe(self, match: Callable[[dict], bool]) -> AsyncIterator[asyncio.Queue]:
        """Queue of matching events. If the listener cannot connect, the queue stays empty and
        callers fall back to their periodic re-read."""
        q: asyncio.Queue = asyncio.Queue()
        entry = (q, match)
        try:
            await self._ensure()
        except (OSError, asyncpg.PostgresError) as e:
            log.warning("live listener unavailable: %s", e)
        self._subs.add(entry)
        try:
            yield q
        finally:
            self._subs.discard(entry)
            if not self._subs:
                await self.close()

    async def close(self) -> None:
        async with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None and not conn.is_closed():
                with contextlib.suppress(Exception):
                    await conn.close()


hub = Hub()


async def next_event(q: asyncio.Queue, timeout: float) -> dict | None:
    try:
        return await asyncio.wait_for(q.get(), timeout)
    except TimeoutError:
        return None


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
