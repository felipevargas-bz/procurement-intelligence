"""Frozen analysis manifests and immutable result snapshots."""

from alembic import op

revision = "0011_analyses"
down_revision = "0010_fx_snapshots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE analyses (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL,
            run_id uuid NOT NULL UNIQUE,
            owner_id uuid NOT NULL REFERENCES owners (id),
            engine_version varchar(40) NOT NULL,
            input_hash char(64) NOT NULL,
            manifest jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (case_id,id),
            FOREIGN KEY (case_id,run_id) REFERENCES runs (case_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE analysis_results (
            analysis_id uuid PRIMARY KEY REFERENCES analyses (id),
            result_hash char(64) NOT NULL,
            result jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX analyses_case ON analyses(case_id, created_at DESC, id)")
    op.execute("GRANT SELECT, INSERT ON analyses, analysis_results TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE analysis_results, analyses")
