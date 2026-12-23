"""phase 5: channels (WhatsApp), handoff, unanswered review, data sources, analytics indexes

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

BYPASS = "current_setting('app.bypass_rls', true) = 'on'"
ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"

STATEMENTS = [
    # External channels per bot (WhatsApp now; Telegram later). Secrets are referenced by name.
    """CREATE TABLE channels (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
      bot_id uuid NOT NULL REFERENCES bots ON DELETE CASCADE,
      kind text NOT NULL,
      config jsonb NOT NULL DEFAULT '{}',
      enabled boolean NOT NULL DEFAULT true,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE (bot_id, kind)
    )""",
    # Inbound webhooks find their bot by the WhatsApp phone number id.
    "CREATE UNIQUE INDEX channels_wa_phone ON channels ((config->>'phone_number_id')) WHERE kind = 'whatsapp'",
    "ALTER TABLE channels ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE channels FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY tenant_isolation ON channels USING ({BYPASS} OR org_id = {ORG}) WITH CHECK ({BYPASS} OR org_id = {ORG})",
    # Handoff.
    "ALTER TABLE conversations ADD COLUMN handoff_reason text, ADD COLUMN handoff_at timestamptz",
    "CREATE INDEX conversations_bot_recent ON conversations (bot_id, last_message_at DESC)",
    "CREATE INDEX conversations_org_recent ON conversations (org_id, last_message_at DESC)",
    # Messages: unanswered flag + review, operator author, channel message id (dedupe).
    "ALTER TABLE messages ADD COLUMN unanswered boolean NOT NULL DEFAULT false, ADD COLUMN reviewed_at timestamptz,"
    " ADD COLUMN author_id uuid REFERENCES users ON DELETE SET NULL, ADD COLUMN external_id text",
    "CREATE UNIQUE INDEX messages_external_id ON messages (external_id) WHERE external_id IS NOT NULL",
    "CREATE INDEX messages_review ON messages (conversation_id) WHERE (unanswered OR feedback = -1) AND reviewed_at IS NULL",
    # Data sources.
    "ALTER TABLE data_sources ADD COLUMN description text, ADD COLUMN created_at timestamptz NOT NULL DEFAULT now()",
    "CREATE INDEX data_sources_bot ON data_sources (bot_id)",
    # Analytics: bookings per day.
    "CREATE INDEX records_bot_created ON records (bot_id, created_at) WHERE created_via = 'bot'",
]


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS records_bot_created")
    op.execute("DROP INDEX IF EXISTS data_sources_bot")
    op.execute("ALTER TABLE data_sources DROP COLUMN created_at, DROP COLUMN description")
    op.execute("DROP INDEX IF EXISTS messages_review")
    op.execute("DROP INDEX IF EXISTS messages_external_id")
    op.execute("ALTER TABLE messages DROP COLUMN external_id, DROP COLUMN author_id, DROP COLUMN reviewed_at, DROP COLUMN unanswered")
    op.execute("DROP INDEX IF EXISTS conversations_org_recent")
    op.execute("DROP INDEX IF EXISTS conversations_bot_recent")
    op.execute("ALTER TABLE conversations DROP COLUMN handoff_at, DROP COLUMN handoff_reason")
    op.execute("DROP TABLE IF EXISTS channels")
