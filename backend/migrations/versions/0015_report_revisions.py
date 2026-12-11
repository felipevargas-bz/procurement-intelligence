"""Allow immutable question edits before finalizing a report."""

from alembic import op

revision = "0015_report_revisions"
down_revision = "0014_purchase_setups"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE reports DROP CONSTRAINT reports_current_revision_check, "
               "ADD CHECK (current_revision >= 1)")
    op.execute("ALTER TABLE report_revisions DROP CONSTRAINT report_revisions_number_check, "
               "ADD CHECK (number >= 1)")


def downgrade():
    op.execute("ALTER TABLE reports DROP CONSTRAINT reports_current_revision_check, "
               "ADD CHECK (current_revision IN (1,2))")
    op.execute("ALTER TABLE report_revisions DROP CONSTRAINT report_revisions_number_check, "
               "ADD CHECK (number IN (1,2))")
