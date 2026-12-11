"""Cases, immutable requirements and persisted idempotent responses."""

from alembic import op

revision = "0003_cases_requirements"
down_revision = "0002_owner_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE cases (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES owners (id),
            title varchar(160) NOT NULL,
            description text NOT NULL,
            comparison_currency varchar(3) NOT NULL CHECK (comparison_currency IN ('USD','EUR','COP')),
            archived boolean NOT NULL DEFAULT false,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            requirement_number integer CHECK (requirement_number >= 1),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE requirement_revisions (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            number integer NOT NULL CHECK (number >= 1),
            definition jsonb NOT NULL,
            reason text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (case_id, number)
        )
    """)
    op.execute("""
        ALTER TABLE cases ADD CONSTRAINT cases_current_requirement
        FOREIGN KEY (id, requirement_number) REFERENCES requirement_revisions (case_id, number)
    """)
    op.execute("CREATE INDEX cases_owner_id_id ON cases (owner_id, id)")
    op.execute("""
        CREATE TABLE idempotency_records (
            owner_id uuid NOT NULL REFERENCES owners (id),
            route varchar(180) NOT NULL,
            key varchar(128) NOT NULL,
            payload_hash bytea NOT NULL CHECK (length(payload_hash) = 32),
            response_status smallint NOT NULL,
            response_body jsonb NOT NULL,
            etag varchar(80),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (owner_id, route, key)
        )
    """)
    op.execute("CREATE INDEX idempotency_records_age ON idempotency_records (created_at)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON cases TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON requirement_revisions TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT, DELETE ON idempotency_records TO procurement_runtime")


def downgrade():
    op.execute("ALTER TABLE cases DROP CONSTRAINT cases_current_requirement")
    op.execute("DROP TABLE idempotency_records, requirement_revisions, cases")
