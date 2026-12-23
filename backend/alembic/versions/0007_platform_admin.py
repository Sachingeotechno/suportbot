"""platform admin: organization status (suspend), indexes for the platform activity log

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A super admin can suspend an organization: its members lose access and its bots stop answering.
    op.execute("ALTER TABLE organizations ADD COLUMN status text NOT NULL DEFAULT 'active'"
               " CHECK (status IN ('active', 'suspended'))")
    # The platform activity log reads across orgs, newest first, often by user.
    op.execute("CREATE INDEX audit_logs_created ON audit_logs (created_at DESC)")
    op.execute("CREATE INDEX audit_logs_user ON audit_logs (user_id, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS audit_logs_user")
    op.execute("DROP INDEX IF EXISTS audit_logs_created")
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS status")
