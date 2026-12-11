"""Owner confirmation, immutable quotation snapshots and assistant messages."""

from alembic import op

revision = "0008_quote_review"
down_revision = "0007_provider_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE proposals ADD COLUMN rejected_at timestamptz")
    op.execute("ALTER TABLE proposals ADD COLUMN rejected_reason text")
    op.execute("ALTER TABLE proposal_revisions ADD COLUMN review_run_id uuid REFERENCES runs (id)")
    op.execute("GRANT UPDATE (rejected_at, rejected_reason) ON proposals TO procurement_runtime")
    op.execute("""
        CREATE TABLE quotes (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            proposal_id uuid NOT NULL UNIQUE,
            current_revision integer NOT NULL CHECK (current_revision >= 1),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (case_id, id),
            FOREIGN KEY (case_id, proposal_id) REFERENCES proposals (case_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE quote_revisions (
            id uuid PRIMARY KEY,
            quote_id uuid NOT NULL REFERENCES quotes (id),
            number integer NOT NULL CHECK (number >= 1),
            proposal_id uuid NOT NULL,
            proposal_revision integer NOT NULL,
            requirements_number integer NOT NULL,
            definition jsonb NOT NULL,
            reason text,
            confirmed_by uuid NOT NULL REFERENCES owners (id),
            confirmed_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (quote_id, number),
            UNIQUE (proposal_id, proposal_revision),
            FOREIGN KEY (proposal_id, proposal_revision) REFERENCES proposal_revisions (proposal_id, number)
        )
    """)
    op.execute("""
        ALTER TABLE quotes ADD CONSTRAINT quote_current_revision
        FOREIGN KEY (id, current_revision) REFERENCES quote_revisions (quote_id, number)
        DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("""
        CREATE TABLE assistant_messages (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            run_id uuid NOT NULL,
            role varchar(16) NOT NULL CHECK (role IN ('OWNER','ASSISTANT')),
            body text NOT NULL,
            evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
            proposal_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, role),
            FOREIGN KEY (case_id, run_id) REFERENCES runs (case_id, id),
            FOREIGN KEY (case_id, proposal_id) REFERENCES proposals (case_id, id)
        )
    """)
    op.execute("CREATE INDEX assistant_case_created ON assistant_messages (case_id, created_at, id)")
    op.execute("CREATE INDEX quotes_case ON quotes (case_id, id)")
    op.execute("GRANT SELECT, INSERT, UPDATE (current_revision) ON quotes TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON quote_revisions, assistant_messages TO procurement_runtime")


def downgrade():
    op.execute("ALTER TABLE quotes DROP CONSTRAINT quote_current_revision")
    op.execute("DROP TABLE assistant_messages, quote_revisions, quotes")
    op.execute("ALTER TABLE proposal_revisions DROP COLUMN review_run_id")
    op.execute("ALTER TABLE proposals DROP COLUMN rejected_at, DROP COLUMN rejected_reason")
