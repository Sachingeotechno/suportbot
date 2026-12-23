"""phase 6: monthly usage (cost budget), TOTP 2FA, webhook delivery log, worker heartbeat

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

BYPASS = "current_setting('app.bypass_rls', true) = 'on'"
ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"


def _rls(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} USING ({BYPASS} OR org_id = {ORG}) WITH CHECK ({BYPASS} OR org_id = {ORG})",
    ]


STATEMENTS = [
    # Cost guard (design §12): one counter row per org and calendar month (UTC), upserted per reply.
    """CREATE TABLE usage_monthly (
      org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
      month date NOT NULL,
      tokens_in bigint NOT NULL DEFAULT 0,
      tokens_out bigint NOT NULL DEFAULT 0,
      replies integer NOT NULL DEFAULT 0,
      blocked integer NOT NULL DEFAULT 0,
      updated_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (org_id, month)
    )""",
    *_rls("usage_monthly"),
    # Optional TOTP 2FA. The secret is Fernet-encrypted like other secrets; last_step blocks code replay.
    "ALTER TABLE users ADD COLUMN totp_secret bytea, ADD COLUMN totp_enabled boolean NOT NULL DEFAULT false,"
    " ADD COLUMN totp_last_step bigint",
    # Webhook notifications: one row per delivery, updated on every attempt.
    """CREATE TABLE webhook_deliveries (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
      bot_id uuid REFERENCES bots ON DELETE CASCADE,
      action_name text,
      event text NOT NULL,
      url text NOT NULL,
      secret text,
      body jsonb NOT NULL,
      status text NOT NULL DEFAULT 'pending',
      attempts integer NOT NULL DEFAULT 0,
      response_code integer,
      last_error text,
      created_at timestamptz NOT NULL DEFAULT now(),
      delivered_at timestamptz
    )""",
    "CREATE INDEX webhook_deliveries_bot ON webhook_deliveries (bot_id, created_at DESC)",
    *_rls("webhook_deliveries"),
    # Liveness of background workers for /health (platform table, no tenant data).
    "CREATE TABLE worker_heartbeats (name text PRIMARY KEY, seen_at timestamptz NOT NULL DEFAULT now(), info jsonb NOT NULL DEFAULT '{}')",
    # Retention and housekeeping scans.
    "CREATE INDEX jobs_finished ON jobs (created_at) WHERE status IN ('done', 'failed')",
    "CREATE INDEX refresh_tokens_expires ON refresh_tokens (expires_at)",
]


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS refresh_tokens_expires")
    op.execute("DROP INDEX IF EXISTS jobs_finished")
    op.execute("DROP TABLE IF EXISTS worker_heartbeats")
    op.execute("DROP TABLE IF EXISTS webhook_deliveries")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS totp_last_step, DROP COLUMN IF EXISTS totp_enabled, DROP COLUMN IF EXISTS totp_secret")
    op.execute("DROP TABLE IF EXISTS usage_monthly")
