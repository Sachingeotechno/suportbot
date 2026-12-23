"""phase 2: knowledge source config, playground conversations

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Q&A pairs and URL fetch settings live here (design §8 lists them as source kinds).
    op.execute("ALTER TABLE knowledge_sources ADD COLUMN config jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE knowledge_sources ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now()")
    op.execute("CREATE INDEX ON knowledge_sources (bot_id, created_at DESC)")
    # Playground chats run on the draft config, which has no bot_versions row.
    op.execute("ALTER TABLE conversations ALTER COLUMN bot_version_id DROP NOT NULL")
    op.execute("CREATE INDEX ON conversations (bot_id, last_message_at DESC)")


def downgrade() -> None:
    op.execute("DELETE FROM conversations WHERE bot_version_id IS NULL")
    op.execute("ALTER TABLE conversations ALTER COLUMN bot_version_id SET NOT NULL")
    op.execute("ALTER TABLE knowledge_sources DROP COLUMN updated_at")
    op.execute("ALTER TABLE knowledge_sources DROP COLUMN config")
