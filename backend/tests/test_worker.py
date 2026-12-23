from sqlalchemy import text

from app.db import session_scope
from app.worker import run as worker


async def test_worker_runs_and_retries_jobs():
    async with session_scope(bypass=True) as s:
        ok = (await s.execute(text("INSERT INTO jobs (kind, payload) VALUES ('noop', '{}') RETURNING id"))).scalar()
        bad = (await s.execute(text("INSERT INTO jobs (kind, payload) VALUES ('unknown_kind', '{}') RETURNING id"))).scalar()
    while await worker.run_once():
        pass
    async with session_scope(bypass=True) as s:
        st = dict((await s.execute(text("SELECT id, status FROM jobs WHERE id IN (:a, :b)"), {"a": ok, "b": bad})).all())
        attempts = await s.scalar(text("SELECT attempts FROM jobs WHERE id=:b"), {"b": bad})
    assert st[ok] == "done"
    assert st[bad] == "queued" and attempts == 1  # re-queued with backoff, run_after in the future
