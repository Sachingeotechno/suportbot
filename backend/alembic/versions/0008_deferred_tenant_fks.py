"""deferred foreign keys between tenant tables, so deleting a bot or an organization cascades cleanly

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

# Each points from one row a bot/org owns to another row it owns. A cascade deletes both, but Postgres may check
# the reference while the pointing row still exists (entity B's reference field -> entity A), and the delete fails.
# Checked at commit instead, the whole tree is gone by then. A direct delete of a row still in use still fails.
FKS = [
    ("entity_fields", "entity_fields_ref_entity_id_fkey"),
    ("actions", "actions_entity_id_fkey"),
    ("data_sources", "data_sources_secret_id_fkey"),
    ("conversations", "conversations_contact_id_fkey"),
]


def upgrade() -> None:
    for table, name in FKS:
        op.execute(f"ALTER TABLE {table} ALTER CONSTRAINT {name} DEFERRABLE INITIALLY DEFERRED")


def downgrade() -> None:
    for table, name in FKS:
        op.execute(f"ALTER TABLE {table} ALTER CONSTRAINT {name} NOT DEFERRABLE")
