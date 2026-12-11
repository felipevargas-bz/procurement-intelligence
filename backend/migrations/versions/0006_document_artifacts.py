"""Trusted parser artifacts with immutable source lineage."""

from alembic import op

revision = "0006_document_artifacts"
down_revision = "0005_manual_sources"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE document_artifacts (
            id uuid PRIMARY KEY,
            run_id uuid NOT NULL REFERENCES runs (id),
            source_id uuid NOT NULL,
            source_revision integer NOT NULL,
            parser_version varchar(40) NOT NULL,
            input_hash char(64) NOT NULL,
            text_hash char(64) NOT NULL,
            normalized_text bytea NOT NULL CHECK (octet_length(normalized_text) <= 2097152),
            pages jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (source_id, source_revision) REFERENCES source_revisions (source_id, number)
        )
    """)
    op.execute("CREATE INDEX document_artifact_source ON document_artifacts (source_id, source_revision, created_at DESC)")
    op.execute("GRANT SELECT, INSERT ON document_artifacts TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE document_artifacts")
