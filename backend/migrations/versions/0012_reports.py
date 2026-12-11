"""Immutable draft and finalized report renditions."""

from alembic import op

revision = "0012_reports"
down_revision = "0011_analyses"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE reports (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL,
            analysis_id uuid NOT NULL UNIQUE,
            current_revision integer NOT NULL CHECK (current_revision IN (1,2)),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (case_id,id),
            FOREIGN KEY (case_id,analysis_id) REFERENCES analyses (case_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE report_revisions (
            report_id uuid NOT NULL REFERENCES reports (id),
            number integer NOT NULL CHECK (number IN (1,2)),
            status varchar(12) NOT NULL CHECK (status IN ('DRAFT','FINALIZED')),
            content jsonb NOT NULL,
            content_hash char(64) NOT NULL,
            actor_id uuid NOT NULL REFERENCES owners (id),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (report_id,number)
        )
    """)
    op.execute("""
        ALTER TABLE reports ADD CONSTRAINT active_report_revision
        FOREIGN KEY (id,current_revision) REFERENCES report_revisions (report_id,number)
        DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE (current_revision) ON reports TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON report_revisions TO procurement_runtime")


def downgrade():
    op.execute("ALTER TABLE reports DROP CONSTRAINT active_report_revision")
    op.execute("DROP TABLE report_revisions, reports")
