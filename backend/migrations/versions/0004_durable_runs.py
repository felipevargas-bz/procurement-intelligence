"""Durable runs with fenced stage attempts and ordered event history."""

from alembic import op

revision = "0004_durable_runs"
down_revision = "0003_cases_requirements"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE runs (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            source_id uuid,
            request_id uuid,
            kind varchar(40) NOT NULL,
            state varchar(24) NOT NULL CHECK (state IN ('QUEUED','RUNNING','WAITING_RETRY',
                'WAITING_REVIEW','SUCCEEDED','FAILED','QUARANTINED','CANCELLED')),
            generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
            lease_owner uuid,
            lease_expires_at timestamptz,
            attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            cancel_requested_at timestamptz,
            input_fingerprint char(64) NOT NULL,
            input jsonb NOT NULL,
            result_ref uuid,
            error_code varchar(64),
            retryable boolean NOT NULL DEFAULT false,
            sequence bigint NOT NULL DEFAULT 0 CHECK (sequence >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT runs_lease CHECK (
                (state = 'RUNNING' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
                OR (state <> 'RUNNING' AND lease_owner IS NULL AND lease_expires_at IS NULL)),
            UNIQUE (case_id, id)
        )
    """)
    op.execute("CREATE INDEX runs_claim ON runs (next_attempt_at, created_at) WHERE state IN ('QUEUED','WAITING_RETRY','RUNNING')")
    op.execute("CREATE INDEX runs_case ON runs (case_id, id)")
    op.execute("""
        CREATE TABLE run_events (
            run_id uuid NOT NULL REFERENCES runs (id),
            sequence bigint NOT NULL,
            event varchar(40) NOT NULL,
            state varchar(24) NOT NULL,
            stage varchar(40),
            error_code varchar(64),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (run_id, sequence)
        )
    """)
    op.execute("""
        CREATE TABLE run_attempts (
            run_id uuid NOT NULL REFERENCES runs (id),
            stage varchar(40) NOT NULL,
            input_fingerprint char(64) NOT NULL,
            processor_version varchar(40) NOT NULL,
            attempt integer NOT NULL CHECK (attempt BETWEEN 1 AND 3),
            generation bigint NOT NULL,
            state varchar(24) NOT NULL CHECK (state IN ('RUNNING','SUCCEEDED','FAILED','SKIPPED','NOT_APPLICABLE')),
            output jsonb,
            output_hash char(64),
            error_code varchar(64),
            started_at timestamptz NOT NULL DEFAULT now(),
            completed_at timestamptz,
            PRIMARY KEY (run_id, stage, input_fingerprint, processor_version, attempt)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX run_checkpoints ON run_attempts (run_id, stage, input_fingerprint, processor_version)
        WHERE state IN ('SUCCEEDED','SKIPPED','NOT_APPLICABLE')
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON runs, run_attempts TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON run_events TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE run_events, run_attempts, runs")
