"""Store purchase setup independently of confirmed cases."""

from alembic import op

revision = "0014_purchase_setups"
down_revision = "0013_runtime_status"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE purchase_setups (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES owners (id),
            purchase text NOT NULL,
            currency varchar(3) NOT NULL CHECK (currency IN ('USD','EUR','COP')),
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            edits jsonb,
            proposal jsonb,
            active_run uuid,
            case_id uuid UNIQUE REFERENCES cases (id),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("CREATE INDEX purchase_setups_owner ON purchase_setups(owner_id, updated_at DESC)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON purchase_setups TO procurement_runtime")
    op.execute("ALTER TABLE runs ALTER COLUMN case_id DROP NOT NULL")
    op.execute("ALTER TABLE runs ADD COLUMN setup_id uuid REFERENCES purchase_setups (id)")
    op.execute("""
        ALTER TABLE runs ADD CONSTRAINT runs_subject CHECK (
            (kind = 'PURCHASE_SETUP' AND setup_id IS NOT NULL AND case_id IS NULL AND source_id IS NULL)
            OR (kind <> 'PURCHASE_SETUP' AND setup_id IS NULL AND case_id IS NOT NULL)
        )
    """)
    op.execute("CREATE INDEX runs_setup ON runs(setup_id) WHERE setup_id IS NOT NULL")
    op.execute("ALTER TABLE purchase_setups ADD FOREIGN KEY (active_run) REFERENCES runs(id)")


def downgrade():
    raise RuntimeError("Purchase setup history must be preserved. Restore a verified pre-upgrade backup if necessary.")
