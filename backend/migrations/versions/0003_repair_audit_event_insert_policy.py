"""Ensure the runtime can write anonymous authentication audit events."""

from alembic import op

revision = "0003_audit_insert_policy"
down_revision = "0002_auth_memberships"
branch_labels = None
depends_on = None


def _ensure_audit_insert_policy() -> None:
    """Repair installations where revision 0002 was applied without this policy."""

    op.execute("DROP POLICY IF EXISTS audit_events_insert_policy ON audit_events")
    op.execute(
        "CREATE POLICY audit_events_insert_policy ON audit_events FOR INSERT WITH CHECK (true)"
    )


def upgrade() -> None:
    """Allow safe, metadata-only audit inserts without an authenticated actor."""

    _ensure_audit_insert_policy()


def downgrade() -> None:
    """Restore the audit insert policy defined by revision 0002."""

    _ensure_audit_insert_policy()
