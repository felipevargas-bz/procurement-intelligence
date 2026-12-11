"""Persist redacted service observations for the authenticated status view."""

from alembic import op

revision = "0013_runtime_status"
down_revision = "0012_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE runtime_status (
            component varchar(24) PRIMARY KEY CHECK (component IN ('worker','scanner','parser','provider','storage')),
            state varchar(30) NOT NULL,
            metadata jsonb NOT NULL,
            observed_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON runtime_status TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE runtime_status")
