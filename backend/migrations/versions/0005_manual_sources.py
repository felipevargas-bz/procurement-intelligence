"""Immutable source snapshots and initial review proposals."""

from alembic import op

revision = "0005_manual_sources"
down_revision = "0004_durable_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE sources (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            kind varchar(16) NOT NULL CHECK (kind IN ('MANUAL_TEXT','FORM','FILE')),
            label varchar(160) NOT NULL,
            current_revision integer NOT NULL CHECK (current_revision >= 1),
            created_by uuid NOT NULL REFERENCES owners (id),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (case_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE source_revisions (
            source_id uuid NOT NULL REFERENCES sources (id),
            number integer NOT NULL CHECK (number >= 1),
            content bytea,
            storage_key uuid,
            content_hash char(64) NOT NULL,
            media_type varchar(32) NOT NULL,
            original_name varchar(200),
            size_bytes integer NOT NULL CHECK (size_bytes >= 0),
            scan_state varchar(24) NOT NULL CHECK (scan_state IN
                ('NOT_APPLICABLE','PENDING','CLEAN','BLOCKED','QUARANTINED')),
            scan_metadata jsonb,
            actor_id uuid NOT NULL REFERENCES owners (id),
            reason text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((content IS NULL) <> (storage_key IS NULL)),
            CHECK (content IS NULL OR octet_length(content) = size_bytes),
            PRIMARY KEY (source_id, number)
        )
    """)
    op.execute("""
        ALTER TABLE sources ADD CONSTRAINT source_active_revision
        FOREIGN KEY (id, current_revision) REFERENCES source_revisions (source_id, number)
        DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("""
        ALTER TABLE runs ADD CONSTRAINT runs_source_case
        FOREIGN KEY (case_id, source_id) REFERENCES sources (case_id, id)
    """)
    op.execute("CREATE INDEX runs_source ON runs (source_id, created_at DESC, id)")
    op.execute("""
        CREATE TABLE proposals (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES cases (id),
            source_id uuid NOT NULL,
            source_revision integer NOT NULL,
            requirements_number integer,
            run_id uuid NOT NULL,
            ordinal integer NOT NULL DEFAULT 1 CHECK (ordinal >= 1),
            active_revision integer NOT NULL CHECK (active_revision >= 1),
            kind varchar(16) NOT NULL DEFAULT 'QUOTATION' CHECK (kind IN ('QUOTATION','REQUIREMENTS')),
            UNIQUE (run_id, ordinal),
            UNIQUE (case_id, id),
            FOREIGN KEY (case_id, source_id) REFERENCES sources (case_id, id),
            FOREIGN KEY (source_id, source_revision) REFERENCES source_revisions (source_id, number),
            FOREIGN KEY (case_id, requirements_number) REFERENCES requirement_revisions (case_id, number),
            FOREIGN KEY (case_id, run_id) REFERENCES runs (case_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE proposal_revisions (
            proposal_id uuid NOT NULL REFERENCES proposals (id),
            number integer NOT NULL CHECK (number >= 1),
            definition jsonb NOT NULL,
            actor_id uuid REFERENCES owners (id),
            reason text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (proposal_id, number)
        )
    """)
    op.execute("""
        ALTER TABLE proposals ADD CONSTRAINT proposal_active_revision
        FOREIGN KEY (id, active_revision) REFERENCES proposal_revisions (proposal_id, number)
        DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE (current_revision) ON sources TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE (scan_state, scan_metadata) ON source_revisions TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE (active_revision) ON proposals TO procurement_runtime")
    op.execute("GRANT SELECT, INSERT ON proposal_revisions TO procurement_runtime")


def downgrade():
    op.execute("ALTER TABLE runs DROP CONSTRAINT runs_source_case")
    op.execute("ALTER TABLE proposals DROP CONSTRAINT proposal_active_revision")
    op.execute("ALTER TABLE sources DROP CONSTRAINT source_active_revision")
    op.execute("DROP TABLE proposal_revisions, proposals, source_revisions, sources")
