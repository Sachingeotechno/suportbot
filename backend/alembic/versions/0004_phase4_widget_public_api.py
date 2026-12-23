"""phase 4: widget settings, message UI metadata, api key lookup

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Widget look (colours, position, launcher text) is live, not versioned with the bot config.
    op.execute("ALTER TABLE bots ADD COLUMN widget jsonb NOT NULL DEFAULT '{}'")
    # Buttons and token card of an assistant message, so a resumed chat looks the same.
    op.execute("ALTER TABLE messages ADD COLUMN meta jsonb")
    op.execute("CREATE UNIQUE INDEX api_keys_hash ON api_keys (key_hash)")
    op.execute("CREATE INDEX api_keys_bot ON api_keys (bot_id)")
    op.execute("CREATE INDEX conversations_contact ON conversations (contact_id, last_message_at DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS conversations_contact")
    op.execute("DROP INDEX IF EXISTS api_keys_bot")
    op.execute("DROP INDEX IF EXISTS api_keys_hash")
    op.execute("ALTER TABLE messages DROP COLUMN meta")
    op.execute("ALTER TABLE bots DROP COLUMN widget")
