"""Database engine and tenant-scoped sessions.

Every session sets three transaction-local settings that the RLS policies read:
  app.org_id      current tenant (uuid or '')
  app.user_id     current admin user (uuid or '')
  app.bypass_rls  'on' only for platform/system work (super admin, worker, login)
"""

from contextlib import asynccontextmanager
from functools import lru_cache
from typing import AsyncIterator
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    s = get_settings()
    kwargs = {"poolclass": NullPool} if s.db_null_pool else {"pool_size": 10, "max_overflow": 10}
    return create_async_engine(s.database_url, pool_pre_ping=True, **kwargs)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def set_context(
    session: AsyncSession,
    *,
    org_id: UUID | None = None,
    user_id: UUID | None = None,
    bypass: bool = False,
) -> None:
    await session.execute(
        text(
            "SELECT set_config('app.org_id', :org, true),"
            " set_config('app.user_id', :usr, true),"
            " set_config('app.bypass_rls', :byp, true)"
        ),
        {"org": str(org_id) if org_id else "", "usr": str(user_id) if user_id else "", "byp": "on" if bypass else "off"},
    )


@asynccontextmanager
async def session_scope(
    *, org_id: UUID | None = None, user_id: UUID | None = None, bypass: bool = False
) -> AsyncIterator[AsyncSession]:
    """One transaction with the RLS context set; commits on success, rolls back on error."""
    async with get_sessionmaker()() as session:
        async with session.begin():
            await set_context(session, org_id=org_id, user_id=user_id, bypass=bypass)
            yield session
