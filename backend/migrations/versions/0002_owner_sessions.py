"""The single owner, session protocol, throttling and append-only audit."""

from alembic import op

revision = "0002_owner_sessions"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE owners (
            singleton smallint PRIMARY KEY DEFAULT 1 CHECK (singleton = 1),
            id uuid UNIQUE NOT NULL,
            username varchar(64) NOT NULL CHECK (username ~ '^[a-z0-9._-]{3,64}$'),
            password_hash text NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE owner_sessions (
            token_hash bytea PRIMARY KEY CHECK (length(token_hash) = 32),
            csrf varchar(43) NOT NULL,
            owner_id uuid REFERENCES owners (id),
            expires_at timestamptz NOT NULL,
            last_activity timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE UNIQUE INDEX owner_sessions_active ON owner_sessions (owner_id)")
    op.execute("CREATE INDEX owner_sessions_expiry ON owner_sessions (expires_at)")
    op.execute("""
        CREATE TABLE auth_throttles (
            scope text NOT NULL CHECK (length(scope) <= 80),
            bucket bigint NOT NULL,
            attempts integer NOT NULL CHECK (attempts >= 0),
            PRIMARY KEY (scope, bucket)
        )
    """)
    op.execute("""
        CREATE TABLE audit_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now(),
            actor_id uuid REFERENCES owners (id),
            action varchar(80) NOT NULL,
            case_id uuid,
            resource_id uuid,
            run_id uuid,
            request_id uuid,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        )
    """)
    op.execute("GRANT SELECT, UPDATE (password_hash) ON owners TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON owner_sessions, auth_throttles TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON audit_events TO procurement_runtime")
    op.execute("GRANT USAGE ON SEQUENCE audit_events_id_seq TO procurement_runtime")


def downgrade():
    op.execute("DROP TABLE audit_events, auth_throttles, owner_sessions, owners")
