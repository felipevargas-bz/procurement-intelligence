"""Permit the fenced document worker to set a derived source display name."""

from alembic import op

revision = "0016_source_display_names"
down_revision = "0015_report_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("GRANT UPDATE (label) ON sources TO procurement_runtime")


def downgrade():
    op.execute("REVOKE UPDATE (label) ON sources FROM procurement_runtime")
