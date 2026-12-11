"""Immutable exchange-rate snapshots."""

from alembic import op

revision = "0010_fx_snapshots"
down_revision = "0009_duplicate_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE fx_snapshots (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            run_id uuid UNIQUE REFERENCES runs (id),
            actor_id uuid REFERENCES owners (id),
            mode varchar(8) NOT NULL CHECK (mode IN ('PROVIDED','MANUAL','EXTERNAL')),
            base_currency char(3) NOT NULL CHECK (base_currency IN ('USD','EUR','COP')),
            quote_currency char(3) NOT NULL CHECK (quote_currency IN ('USD','EUR','COP')),
            rate varchar(27) NOT NULL,
            effective_date date,
            source_note varchar(1000) NOT NULL,
            source_url varchar(1000),
            response_hash char(64),
            recorded_at timestamptz NOT NULL DEFAULT now(),
            CHECK (base_currency <> quote_currency),
            CHECK (mode='PROVIDED' OR effective_date IS NOT NULL),
            UNIQUE(case_id,id)
        )
    """)
    op.execute("CREATE INDEX fx_case ON fx_snapshots (case_id, recorded_at DESC, id)")
    op.execute("GRANT SELECT, INSERT ON fx_snapshots TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE fx_snapshots")
