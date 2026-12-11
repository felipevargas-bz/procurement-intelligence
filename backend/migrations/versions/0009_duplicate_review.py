"""Explicit, version-bound quotation duplicate decisions."""

from alembic import op

revision = "0009_duplicate_review"
down_revision = "0008_quote_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE quote_revisions ADD CONSTRAINT quote_revision_identity UNIQUE (quote_id, id)")
    op.execute("""
        CREATE TABLE duplicate_decisions (
            id uuid PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
            case_id uuid NOT NULL REFERENCES cases (id),
            quote_id uuid NOT NULL,
            quote_revision_id uuid NOT NULL,
            canonical_id uuid NOT NULL,
            canonical_quote_revision_id uuid NOT NULL,
            decision varchar(12) NOT NULL CHECK (decision IN ('CONFIRM','REJECT')),
            reason text NOT NULL,
            actor_id uuid NOT NULL REFERENCES owners (id),
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (quote_id <> canonical_id),
            FOREIGN KEY (case_id, quote_id) REFERENCES quotes (case_id, id),
            FOREIGN KEY (case_id, canonical_id) REFERENCES quotes (case_id, id),
            FOREIGN KEY (quote_id, quote_revision_id) REFERENCES quote_revisions (quote_id, id),
            FOREIGN KEY (canonical_id, canonical_quote_revision_id) REFERENCES quote_revisions (quote_id, id)
        )
    """)
    op.execute("CREATE INDEX duplicate_case ON duplicate_decisions (case_id, quote_revision_id, canonical_quote_revision_id, sequence DESC)")
    op.execute("CREATE INDEX sources_revision_hash ON source_revisions (content_hash)")
    op.execute("GRANT SELECT, INSERT ON duplicate_decisions TO procurement_runtime")
    op.execute("GRANT USAGE ON SEQUENCE duplicate_decisions_sequence_seq TO procurement_runtime")


def downgrade():
    op.execute("DROP INDEX sources_revision_hash")
    op.execute("DROP TABLE duplicate_decisions")
    op.execute("ALTER TABLE quote_revisions DROP CONSTRAINT quote_revision_identity")
