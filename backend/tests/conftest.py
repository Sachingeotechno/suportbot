"""Test setup: a fresh database owned by a NON-superuser role, so RLS is enforced.

Env:
  TEST_ADMIN_DSN   superuser DSN used only to create the role/database (default: postgresql://localhost/postgres)
  TEST_DB_NAME     database to (re)create (default: supportbot_test)
"""

import asyncio
import os
import tempfile
from urllib.parse import urlparse

import asyncpg
import pytest
from cryptography.fernet import Fernet

ADMIN_DSN = os.environ.get("TEST_ADMIN_DSN", "postgresql://localhost/postgres")
DB_NAME = os.environ.get("TEST_DB_NAME", "supportbot_test")
APP_ROLE, APP_PW = "supportbot_test_app", "supportbot_test_app"
_u = urlparse(ADMIN_DSN)
_host = f"{_u.hostname or 'localhost'}:{_u.port or 5432}"

os.environ["DATABASE_URL"] = f"postgresql+asyncpg://{APP_ROLE}:{APP_PW}@{_host}/{DB_NAME}"
os.environ["DB_NULL_POOL"] = "true"
os.environ["APP_MASTER_KEY"] = Fernet.generate_key().decode()
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret!"
os.environ.pop("SUPERADMIN_EMAIL", None)
# Tests log in many times from one IP; the limit itself is tested with an override.
os.environ["LOGIN_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["SIGNUP_RATE_LIMIT_PER_HOUR"] = "1000"
os.environ["SIGNUP_ENABLED"] = "true"
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="supportbot-uploads-")
os.environ["ALLOW_FAKE_LLM"] = "true"
os.environ["APP_ENV"] = "test"
for _k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
    os.environ.pop(_k, None)

# Bot config for tests: offline fake LLM + fake embeddings. Fake (hashed bag-of-words)
# cosine scores are lower than real embeddings, hence the lower min_score.
FAKE_CONFIG = {
    "llm": {"provider": "fake", "model": "fake-1"},
    "embedding": {"provider": "fake", "model": "fake-embed"},
    "rag": {"top_k": 5, "min_score": 0.1, "chunk_size": 200, "chunk_overlap": 30},
}

SUPER_EMAIL, SUPER_PW = "root@platform.test", "RootPass#2026"


async def _create_db() -> None:
    admin = await asyncpg.connect(ADMIN_DSN)
    try:
        await admin.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{DB_NAME}' AND pid <> pg_backend_pid()"
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}"')
        exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", APP_ROLE)
        if not exists:
            await admin.execute(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PW}' NOSUPERUSER NOBYPASSRLS")
        await admin.execute(f'CREATE DATABASE "{DB_NAME}" OWNER {APP_ROLE}')
    finally:
        await admin.close()
    # Extensions need a superuser; the migration's CREATE EXTENSION IF NOT EXISTS then no-ops.
    db = await asyncpg.connect(ADMIN_DSN.rsplit("/", 1)[0] + f"/{DB_NAME}")
    try:
        for ext in ("vector", "pg_trgm", "pgcrypto", "citext"):
            await db.execute(f"CREATE EXTENSION IF NOT EXISTS {ext}")
    finally:
        await db.close()


@pytest.fixture(scope="session", autouse=True)
def database():
    asyncio.run(_create_db())
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")

    from app.services.auth import ensure_super_admin

    asyncio.run(ensure_super_admin(SUPER_EMAIL, SUPER_PW))
    yield


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app.services.ratelimit import chat_limiter, login_limiter

    login_limiter.reset()
    chat_limiter.reset()
    yield


@pytest.fixture
async def client():
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ---- helpers ---------------------------------------------------------------
class Api:
    def __init__(self, client):
        self.c = client

    async def login(self, email: str, password: str) -> dict:
        r = await self.c.post("/api/admin/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return r.json()

    async def token(self, email: str, password: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {(await self.login(email, password))['access_token']}"}

    async def super_headers(self) -> dict[str, str]:
        return await self.token(SUPER_EMAIL, SUPER_PW)

    async def make_org(self, slug: str) -> str:
        r = await self.c.post("/api/admin/orgs", json={"name": slug.title(), "slug": slug}, headers=await self.super_headers())
        assert r.status_code == 201, r.text
        return r.json()["id"]

    async def add_member(self, org_id: str, email: str, role: str, password: str = "Passw0rd!x") -> dict:
        r = await self.c.post(
            f"/api/admin/orgs/{org_id}/members",
            json={"email": email, "role": role, "password": password},
            headers=await self.super_headers(),
        )
        assert r.status_code == 201, r.text
        return r.json()


    async def org_admin(self, slug_prefix: str, uniq) -> tuple[str, dict[str, str]]:
        """New org + an editor in it. Returns (org_id, headers incl. X-Org-Id)."""
        org = await self.make_org(uniq(slug_prefix))
        email = f"{uniq('ed')}@{slug_prefix}.test"
        await self.add_member(org, email, "editor")
        return org, {**(await self.token(email, "Passw0rd!x")), "X-Org-Id": org}

    async def make_bot(self, headers: dict, slug: str, config: dict | None = None, name: str = "Asha Help Desk") -> dict:
        r = await self.c.post("/api/admin/bots", json={"name": name, "slug": slug, "config": config or FAKE_CONFIG}, headers=headers)
        assert r.status_code == 201, r.text
        return r.json()

    async def hospital(self, headers: dict, slug: str = "help-desk", sample_data: bool = True) -> dict:
        r = await self.c.post("/api/admin/bots/from-template/hospital", headers=headers,
                              json={"slug": slug, "config": FAKE_CONFIG, "sample_data": sample_data})
        assert r.status_code == 201, r.text
        return r.json()

    async def upload(self, headers: dict, bot_id: str, filename: str, data: bytes, title: str | None = None):
        form = {"kind": "file"} | ({"title": title} if title else {})
        return await self.c.post(f"/api/admin/bots/{bot_id}/knowledge", data=form, files={"file": (filename, data)}, headers=headers)

    async def chat(self, headers: dict, bot_id: str, text: str, conversation_id: str | None = None, payload: str | None = None) -> dict:
        body = {"text": text} | ({"conversation_id": conversation_id} if conversation_id else {}) | ({"payload": payload} if payload else {})
        r = await self.c.post(f"/api/admin/bots/{bot_id}/playground/messages", json=body, headers=headers)
        assert r.status_code == 200, r.text
        return parse_sse(r.text)


def parse_sse(raw: str) -> dict:
    """Collect SSE events: {'events': [(name, data)], 'session': {...}, 'message': {...}, 'debug': {...}, 'tokens': str}."""
    import json as _json

    out: dict = {"events": [], "tokens": ""}
    for block in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "event" not in lines:
            continue
        data = _json.loads(lines.get("data", "{}"))
        out["events"].append((lines["event"], data))
        if lines["event"] == "token":
            out["tokens"] += data["t"]
        else:
            out[lines["event"]] = data
    return out


async def drain_jobs(max_jobs: int = 100) -> int:
    """Run queued worker jobs until the queue is empty."""
    from app.worker.run import run_once

    n = 0
    while n < max_jobs and await run_once():
        n += 1
    return n


@pytest.fixture
def api(client):
    return Api(client)


_counter = iter(range(1, 10_000))


@pytest.fixture
def uniq():
    """Unique suffix so tests sharing the session DB never collide."""
    return lambda prefix: f"{prefix}-{next(_counter)}"
