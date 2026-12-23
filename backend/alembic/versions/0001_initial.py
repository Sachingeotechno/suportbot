"""initial schema (design section 6) + refresh tokens + row-level security

Revision ID: 0001
Revises:
Create Date: 2026-12-08
"""

from alembic import op
from sqlalchemy.util import await_only

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# --- Section 6 schema, verbatim from docs/SYSTEM_DESIGN.md (plus citext extension) ---
SCHEMA = r"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

-- Tenancy & auth
CREATE TABLE organizations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL, slug text UNIQUE NOT NULL,
  settings jsonb NOT NULL DEFAULT '{}',          -- timezone, locale, branding
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email citext UNIQUE NOT NULL, password_hash text NOT NULL,
  full_name text, is_super_admin boolean DEFAULT false,
  is_active boolean DEFAULT true, created_at timestamptz DEFAULT now()
);
CREATE TABLE memberships (
  user_id uuid REFERENCES users ON DELETE CASCADE,
  org_id uuid REFERENCES organizations ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('org_admin','editor','operator','viewer')),
  PRIMARY KEY (user_id, org_id)
);
CREATE TABLE secrets (                              -- LLM keys, DB passwords (Fernet-encrypted)
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
  name text NOT NULL, kind text NOT NULL,          -- 'llm_api_key' | 'db_password' | 'webhook_secret'
  ciphertext bytea NOT NULL, created_at timestamptz DEFAULT now(),
  UNIQUE (org_id, name)
);

-- Bots
CREATE TABLE bots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
  name text NOT NULL, slug text NOT NULL,
  draft_config jsonb NOT NULL,                     -- persona, prompt, llm, rag, languages, handoff...
  published_version_id uuid,                       -- FK to bot_versions
  status text NOT NULL DEFAULT 'draft',            -- draft | live | paused
  created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now(),
  UNIQUE (org_id, slug)
);
CREATE TABLE bot_versions (                         -- immutable snapshot: bot config + entities + actions
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  bot_id uuid NOT NULL REFERENCES bots ON DELETE CASCADE,
  version int NOT NULL, snapshot jsonb NOT NULL,
  published_by uuid REFERENCES users, published_at timestamptz DEFAULT now(),
  UNIQUE (bot_id, version)
);

-- Knowledge / RAG
CREATE TABLE knowledge_sources (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL REFERENCES bots ON DELETE CASCADE,
  kind text NOT NULL,                              -- file | url | qa
  title text NOT NULL, file_path text, url text, mime text, size_bytes int,
  status text NOT NULL DEFAULT 'queued',           -- queued|processing|ready|failed
  error text, chunk_count int DEFAULT 0, content_hash text,
  created_at timestamptz DEFAULT now()
);
CREATE TABLE chunks (
  id bigserial PRIMARY KEY,
  org_id uuid NOT NULL, bot_id uuid NOT NULL,
  source_id uuid NOT NULL REFERENCES knowledge_sources ON DELETE CASCADE,
  ord int NOT NULL, content text NOT NULL,
  metadata jsonb DEFAULT '{}',                     -- page, heading, lang
  embedding vector(768) NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED
);
CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON chunks USING gin (tsv);
CREATE INDEX ON chunks (bot_id);

-- Dynamic entities
CREATE TABLE entities (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL REFERENCES bots ON DELETE CASCADE,
  key text NOT NULL, label jsonb NOT NULL,         -- {"en":"Appointment","hi":"अपॉइंटमेंट"}
  description text,                                -- shown to LLM
  display_field text,
  bot_can_read boolean DEFAULT true,
  bot_can_create boolean DEFAULT false,
  bot_can_update_own boolean DEFAULT false,
  created_at timestamptz DEFAULT now(),
  UNIQUE (bot_id, key)
);
CREATE TABLE entity_fields (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entity_id uuid NOT NULL REFERENCES entities ON DELETE CASCADE,
  key text NOT NULL, label jsonb NOT NULL, type text NOT NULL,
  required boolean DEFAULT false, ask_prompt jsonb,
  validation jsonb DEFAULT '{}',                   -- {regex,min,max,min_date,max_date}
  options jsonb,                                   -- enum values
  ref_entity_id uuid REFERENCES entities, default_value jsonb,
  pii boolean DEFAULT false, visible_to_bot boolean DEFAULT true,
  ord int NOT NULL DEFAULT 0,
  UNIQUE (entity_id, key)
);
CREATE TABLE records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL,
  entity_id uuid NOT NULL REFERENCES entities ON DELETE CASCADE,
  data jsonb NOT NULL,
  status text,                                     -- optional workflow status
  ref_code text,                                   -- token / ticket number
  created_via text NOT NULL DEFAULT 'admin',       -- admin | bot | import | api
  conversation_id uuid, contact_id uuid,
  created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now()
);
CREATE INDEX ON records (entity_id, created_at DESC);
CREATE INDEX ON records USING gin (data jsonb_path_ops);
CREATE UNIQUE INDEX ON records (bot_id, ref_code) WHERE ref_code IS NOT NULL;

-- Actions, sequences, data sources
CREATE TABLE actions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL REFERENCES bots ON DELETE CASCADE,
  name text NOT NULL, type text NOT NULL, description text NOT NULL,
  entity_id uuid REFERENCES entities, data_source_id uuid,
  config jsonb NOT NULL DEFAULT '{}',              -- steps, input_schema, templates, token rule, rate limit
  requires_confirmation boolean DEFAULT true, enabled boolean DEFAULT true,
  UNIQUE (bot_id, name)
);
CREATE TABLE sequences (                            -- atomic token counters
  bot_id uuid NOT NULL, scope_key text NOT NULL,   -- e.g. 'appointment:OPD:2026-12-09'
  value int NOT NULL DEFAULT 0,
  PRIMARY KEY (bot_id, scope_key)
);
CREATE TABLE data_sources (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid REFERENCES bots ON DELETE CASCADE,
  name text NOT NULL, kind text NOT NULL,          -- postgres|mysql|mssql|rest
  config jsonb NOT NULL, secret_id uuid REFERENCES secrets
);

-- Conversations
CREATE TABLE contacts (                             -- end users of the bot
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL,
  channel text NOT NULL, external_id text,         -- widget visitor id / WhatsApp number
  name text, phone text, attributes jsonb DEFAULT '{}',
  created_at timestamptz DEFAULT now(),
  UNIQUE (bot_id, channel, external_id)
);
CREATE TABLE conversations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL, bot_version_id uuid NOT NULL,
  contact_id uuid REFERENCES contacts, channel text NOT NULL,
  state jsonb NOT NULL DEFAULT '{}',               -- pending_action, collected slots, language
  mode text NOT NULL DEFAULT 'bot',                -- bot | human | closed
  assigned_to uuid REFERENCES users,
  outcome text,                                    -- resolved | booked | handoff | abandoned
  started_at timestamptz DEFAULT now(), last_message_at timestamptz DEFAULT now()
);
CREATE TABLE messages (
  id bigserial PRIMARY KEY,
  conversation_id uuid NOT NULL REFERENCES conversations ON DELETE CASCADE,
  role text NOT NULL,                              -- user | assistant | tool | operator | system
  content text, tool_name text, tool_args jsonb, tool_result jsonb,
  citations jsonb, tokens_in int, tokens_out int, latency_ms int,
  feedback smallint,                               -- -1 / 1 thumbs
  created_at timestamptz DEFAULT now()
);
CREATE INDEX ON messages (conversation_id, id);

-- Ops
CREATE TABLE jobs (
  id bigserial PRIMARY KEY, kind text NOT NULL, payload jsonb NOT NULL,
  status text NOT NULL DEFAULT 'queued', attempts int DEFAULT 0,
  run_after timestamptz DEFAULT now(), last_error text,
  created_at timestamptz DEFAULT now()
);
CREATE TABLE api_keys (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL, bot_id uuid NOT NULL,
  prefix text NOT NULL, key_hash text NOT NULL,
  kind text NOT NULL,                              -- public_widget | server
  allowed_origins text[], revoked_at timestamptz, created_at timestamptz DEFAULT now()
);
CREATE TABLE audit_logs (
  id bigserial PRIMARY KEY, org_id uuid, user_id uuid,
  action text NOT NULL, target_type text, target_id text,
  diff jsonb, ip inet, created_at timestamptz DEFAULT now()
);
"""

# --- Additions (see DECISIONS.md) ---
EXTRA = r"""
ALTER TABLE bots ADD CONSTRAINT bots_published_version_fk
  FOREIGN KEY (published_version_id) REFERENCES bot_versions(id) ON DELETE SET NULL;
CREATE INDEX ON memberships (org_id);
CREATE INDEX ON audit_logs (org_id, created_at DESC);
CREATE INDEX ON jobs (status, run_after) WHERE status = 'queued';

CREATE TABLE refresh_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  token_hash text UNIQUE NOT NULL,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON refresh_tokens (user_id);
"""

# Helper expressions read by every policy.
BYPASS = "current_setting('app.bypass_rls', true) = 'on'"
ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"
USR = "NULLIF(current_setting('app.user_id', true), '')::uuid"

# Tables with their own org_id column.
ORG_TABLES = [
    "secrets", "bots", "knowledge_sources", "chunks", "entities", "records", "actions",
    "data_sources", "contacts", "conversations", "api_keys", "audit_logs",
]
# Child tables without org_id: visible when their (RLS-filtered) parent is visible.
CHILD_TABLES = {
    "bot_versions": "EXISTS (SELECT 1 FROM bots p WHERE p.id = bot_versions.bot_id)",
    "entity_fields": "EXISTS (SELECT 1 FROM entities p WHERE p.id = entity_fields.entity_id)",
    "messages": "EXISTS (SELECT 1 FROM conversations p WHERE p.id = messages.conversation_id)",
    "sequences": "EXISTS (SELECT 1 FROM bots p WHERE p.id = sequences.bot_id)",
}


def _rls(table: str, using: str, check: str | None = None) -> str:
    check = check or using
    return (
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;\n"
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;\n"
        f"CREATE POLICY tenant_isolation ON {table} USING ({using}) WITH CHECK ({check});\n"
    )


def rls_sql() -> str:
    parts = [_rls(t, f"{BYPASS} OR org_id = {ORG}") for t in ORG_TABLES]
    parts += [_rls(t, f"{BYPASS} OR ({cond})") for t, cond in CHILD_TABLES.items()]
    # A user can always read their own memberships (to list "my orgs" and pick one).
    parts.append(_rls(
        "memberships",
        f"{BYPASS} OR org_id = {ORG} OR user_id = {USR}",
        f"{BYPASS} OR org_id = {ORG}",
    ))
    # Organizations: the current org, or any org the current user belongs to.
    parts.append(_rls(
        "organizations",
        f"{BYPASS} OR id = {ORG} OR EXISTS (SELECT 1 FROM memberships m WHERE m.org_id = organizations.id AND m.user_id = {USR})",
        f"{BYPASS} OR id = {ORG}",
    ))
    return "\n".join(parts)


def _exec_script(sql: str) -> None:
    """Run a multi-statement script via asyncpg's simple-query protocol (op.execute
    uses prepared statements, which allow only one command)."""
    raw = op.get_bind().connection.driver_connection
    await_only(raw.execute(sql))


def upgrade() -> None:
    _exec_script(SCHEMA)
    _exec_script(EXTRA)
    _exec_script(rls_sql())


TABLES_DROP_ORDER = [
    "refresh_tokens", "audit_logs", "api_keys", "jobs", "messages", "conversations", "contacts",
    "data_sources", "sequences", "actions", "records", "entity_fields", "entities", "chunks",
    "knowledge_sources", "bots", "bot_versions", "secrets", "memberships", "users", "organizations",
]


def downgrade() -> None:
    op.execute("ALTER TABLE bots DROP CONSTRAINT IF EXISTS bots_published_version_fk")
    for t in TABLES_DROP_ORDER:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
