"""Establish the migration baseline."""

from alembic import op

revision = "0001_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("GRANT SELECT ON alembic_version TO procurement_runtime")


def downgrade():
    op.execute("REVOKE SELECT ON alembic_version FROM procurement_runtime")
