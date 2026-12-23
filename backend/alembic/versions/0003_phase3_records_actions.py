"""phase 3: idempotent bot writes, record lookups

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # pending_action.id is the idempotency key (design §7): a double "Confirm" cannot insert twice.
    op.execute("ALTER TABLE records ADD COLUMN idempotency_key text")
    op.execute("CREATE UNIQUE INDEX records_bot_idempotency ON records (bot_id, idempotency_key) WHERE idempotency_key IS NOT NULL")
    op.execute("CREATE INDEX records_entity_status ON records (entity_id, status)")
    op.execute("CREATE INDEX entity_fields_entity_ord ON entity_fields (entity_id, ord)")
    op.execute("CREATE INDEX actions_bot ON actions (bot_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS actions_bot")
    op.execute("DROP INDEX IF EXISTS entity_fields_entity_ord")
    op.execute("DROP INDEX IF EXISTS records_entity_status")
    op.execute("DROP INDEX IF EXISTS records_bot_idempotency")
    op.execute("ALTER TABLE records DROP COLUMN idempotency_key")
