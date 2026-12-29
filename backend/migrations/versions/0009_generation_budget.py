"""Independent generation reservations and tenant-scoped usage."""

from alembic import op

revision = "0009_generation_budget"
down_revision = "0008_feedback"


def upgrade() -> None:
    op.execute("""CREATE TABLE generation_daily (
        day date PRIMARY KEY, tokens bigint NOT NULL CHECK (tokens >= 0))""")
    op.execute("""CREATE TABLE generation_charges (
        id uuid PRIMARY KEY, hospital_id uuid NOT NULL, membership_id uuid NOT NULL,
        day date NOT NULL, reserved integer NOT NULL CHECK (reserved > 0),
        reported bigint CHECK (reported > 0))""")
    op.execute("CREATE INDEX charges_scope ON generation_charges (hospital_id,day)")
    op.execute("ALTER TABLE generation_charges ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE generation_charges FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY charges_tenant ON generation_charges
        USING (hospital_id=NULLIF(current_setting('app.current_hospital_id',true),'')::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE generation_charges")
    op.execute("DROP TABLE generation_daily")
