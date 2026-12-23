---
name: supportbot-dev
description: Build and extend the SupportBot platform (multi-tenant, no-code support bot: FastAPI + Postgres/pgvector backend, React admin, vanilla TS widget) by following docs/SYSTEM_DESIGN.md phase by phase. Use for any development task in this repo — new phase, migrations, models, admin/public API routes, bot engine, RAG, entities/actions, admin UI, widget, tests — and when asked "continue development", "start phase N" or "what's next".
---

# SupportBot development skill

`docs/SYSTEM_DESIGN.md` is the source of truth (exported from the Claude Doc
https://claude.ai/artifact/NEy5cyZJvkyLmggcZRBRYi). Follow its schema (§6), runtime (§7),
RAG (§8), booking/tokens (§9), APIs (§10), security (§12), repo layout (§14) and phases (§15)
exactly. When something is ambiguous, pick the simplest option consistent with the design
and record it in `DECISIONS.md` (one numbered entry: decision + why).

## Before you start a task

1. Read `PROGRESS.md` to see which phase is current and what is done.
2. Read the design sections for the area you touch (grep the headings in SYSTEM_DESIGN.md).
3. Read `DECISIONS.md` so you do not contradict earlier choices.

## Non-negotiables (check every change against these)

- **Tenancy:** every tenant-owned table has `org_id`; every query filters by it. Repositories
  take `org_id` as an argument. RLS policies use `current_setting('app.org_id')`, set with
  `SET LOCAL` per transaction (`app/db.py: tenant_session`). Every phase keeps a
  cross-tenant test green.
- **Server owns writes:** the LLM proposes; the server validates (dynamic Pydantic from
  `entity_fields`), checks permissions, and writes only after the confirmation protocol (§7).
  Token generation is atomic: `pg_advisory_xact_lock` + `sequences` upsert in the same
  transaction as the insert (§9).
- **No domain code:** hospital/school/etc. exist only as JSON in `backend/app/templates/`.
  Never write `if domain == "hospital"`.
- **Secrets:** Fernet-encrypted at rest (`APP_MASTER_KEY` in env only); secret values are
  write-only in the API; API keys stored as SHA-256 hash and shown once; PII masked in logs.
- **Minimal deps:** no Redis, Celery, LangChain or separate vector DB. LLM calls go through
  `app/llm/` adapters only (Gemini first). Background work uses the `jobs` table with
  `SELECT … FOR UPDATE SKIP LOCKED`.
- **Errors:** `{"error": {"code", "message", "fields"}}`; lists paginate `?page=&size=` (max 100).
- **Audit:** every admin write calls `services.audit.log(...)` with a diff and IP.

## Per-phase workflow (§16 handoff)

For each phase in §15, in this order:

1. Alembic migration(s) + SQLAlchemy models (`backend/app/models/`, one file per area).
2. Services (`backend/app/services/`) and routes (`backend/app/api/admin|public/`) with
   Pydantic schemas (`backend/app/schemas/`). Role checks via `require(...)` from `app/deps.py`.
3. pytest tests, including the phase's **"Done when"** checks as named tests
   (`tests/test_phaseN_acceptance.py`).
4. Admin UI screens for the phase (`admin/src/pages/…`, TanStack Query hooks in `admin/src/api/`).
5. Update `README.md` (setup, env vars, tests), `PROGRESS.md`, `DECISIONS.md`, then **stop
   for the user's review**. Do not start the next phase unasked.

## Repo conventions

- Backend: Python 3.12, FastAPI, SQLAlchemy 2.0 async + asyncpg, Pydantic v2, Alembic.
  Managed with `uv` (`backend/pyproject.toml`).
- Roles: `org_admin > editor > operator > viewer`, plus `users.is_super_admin` (platform).
  Permission matrix lives in `app/deps.py` (`ROLE_RANK`, `require(min_role)`).
- Admin auth: JWT access 15 min + refresh 7 days with rotation; refresh tokens tracked in
  `refresh_tokens` for revocation. Org is chosen per request with header `X-Org-Id`.
- Admin UI: React 18 + Vite + TS, TanStack Query, React Router, Tailwind.
- Widget: vanilla TS, Vite library mode, Shadow DOM, < 50 KB.

## Running and verifying

Local (no Docker): Postgres 16 with pgvector must be running.

```bash
cd backend && uv sync && uv run alembic upgrade head && uv run uvicorn app.main:app --reload
```

```bash
cd backend && uv run pytest -q
```

Tests create and drop their own database (`TEST_DATABASE_URL`, default
`postgresql+asyncpg://localhost/supportbot_test`) and connect as a **non-superuser** role so
RLS is actually enforced (superusers bypass RLS).

```bash
cd admin && npm install && npm run build
```

Full stack: `docker compose up --build` (api, worker, web, postgres, nginx).

A phase is done only when its acceptance tests pass, the admin builds, and README/PROGRESS
are updated. Report failures honestly with the output.
