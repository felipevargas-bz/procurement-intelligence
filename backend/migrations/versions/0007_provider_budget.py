"""Durable AI call reservations and validated results."""

from alembic import op

revision = "0007_provider_budget"
down_revision = "0006_document_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE provider_calls (
            id uuid PRIMARY KEY,
            run_id uuid NOT NULL REFERENCES runs (id),
            generation bigint NOT NULL,
            operation varchar(30) NOT NULL,
            model varchar(120) NOT NULL,
            prompt_version varchar(40) NOT NULL,
            schema_version varchar(40) NOT NULL,
            input_fingerprint char(64) NOT NULL,
            state varchar(12) NOT NULL CHECK (state IN ('RESERVED','COMPLETED','REJECTED','UNCERTAIN')),
            estimated_input int NOT NULL CHECK (estimated_input >= 0),
            estimated_output int NOT NULL CHECK (estimated_output >= 0),
            estimated_microusd bigint NOT NULL CHECK (estimated_microusd >= 0),
            input_tokens int,
            output_tokens int,
            used_microusd bigint,
            provider_request_id varchar(128),
            duration_ms int,
            error_code varchar(64),
            result jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz
        )
    """)
    op.execute("CREATE INDEX provider_call_run ON provider_calls (run_id, input_fingerprint)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON provider_calls TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE provider_calls")
