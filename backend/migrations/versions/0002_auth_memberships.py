"""Add invite-only identity, hospital membership, RBAC, sessions, and audit."""

from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_auth_memberships"
down_revision = "0001_enable_pgvector"
branch_labels = None
depends_on = None


ROLE_IDS = {
    "platform_admin": "00000000-0000-4000-8000-000000000001",
    "hospital_admin": "00000000-0000-4000-8000-000000000002",
    "doctor": "00000000-0000-4000-8000-000000000003",
    "hospital_staff": "00000000-0000-4000-8000-000000000004",
}
PERMISSIONS = {
    "platform.hospital.manage": (
        "00000000-0000-4000-8000-000000000101",
        "Create and suspend hospitals",
    ),
    "hospital.read": ("00000000-0000-4000-8000-000000000102", "Read the selected hospital profile"),
    "hospital.settings.manage": (
        "00000000-0000-4000-8000-000000000103",
        "Manage own hospital settings",
    ),
    "membership.invite": ("00000000-0000-4000-8000-000000000104", "Invite users to own hospital"),
    "membership.read": ("00000000-0000-4000-8000-000000000105", "List own hospital memberships"),
    "membership.manage": (
        "00000000-0000-4000-8000-000000000106",
        "Manage own hospital memberships",
    ),
    "chat.use": ("00000000-0000-4000-8000-000000000107", "Use medical knowledge chat"),
    "knowledge_base.read": (
        "00000000-0000-4000-8000-000000000108",
        "Read assigned knowledge bases",
    ),
    "document.read": ("00000000-0000-4000-8000-000000000109", "Read assigned documents"),
}


def upgrade() -> None:
    """Create identity tables with tenant keys and row-level security."""

    op.create_table(
        "hospitals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("status IN ('active', 'suspended')", name="ck_hospitals_status"),
    )
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(512)),
        sa.Column("status", sa.String(24), nullable=False, server_default="invited"),
        sa.Column("email_verified_at", sa.DateTime(timezone=True)),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'disabled')",
            name="ck_users_status",
        ),
    )
    op.create_index("ix_users_status", "users", ["status"])
    op.create_table(
        "roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("scope", sa.String(24), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("scope IN ('platform', 'hospital')", name="ck_roles_scope"),
        sa.UniqueConstraint("scope", "name", name="uq_roles_scope_name"),
    )
    op.create_table(
        "permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.String(300), nullable=False),
    )
    op.create_table(
        "role_permissions",
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "permission_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("permissions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_table(
        "hospital_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hospital_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("hospitals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("hospital_id", "user_id", name="uq_memberships_hospital_user"),
        sa.UniqueConstraint("hospital_id", "id", name="uq_memberships_hospital_id_id"),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'revoked')", name="ck_memberships_status"
        ),
    )
    op.create_index("ix_memberships_user_status", "hospital_memberships", ["user_id", "status"])
    op.create_table(
        "membership_roles",
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
            name="fk_membership_roles_membership_tenant",
        ),
        sa.UniqueConstraint("hospital_id", "membership_id", "role_id", name="uq_membership_role"),
    )
    op.create_index(
        "ix_membership_roles_membership", "membership_roles", ["hospital_id", "membership_id"]
    )
    op.create_table(
        "membership_permission_grants",
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "permission_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("permissions.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "granted_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
            name="fk_permission_grants_membership_tenant",
        ),
        sa.UniqueConstraint(
            "hospital_id", "membership_id", "permission_id", name="uq_membership_permission_grant"
        ),
    )
    op.create_index(
        "ix_permission_grants_membership",
        "membership_permission_grants",
        ["hospital_id", "membership_id"],
    )
    op.create_table(
        "user_platform_roles",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "granted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hospital_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("hospitals.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "invited_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("hospital_id", "id", name="uq_invitations_hospital_id_id"),
    )
    op.create_index(
        "ix_invitations_email_status", "invitations", ["email", "accepted_at", "revoked_at"]
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_agent", sa.String(512)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_user_sessions_user_active", "user_sessions", ["user_id", "revoked_at"])
    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "replaced_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("refresh_tokens.id", ondelete="SET NULL"),
        ),
    )
    op.create_index("ix_refresh_tokens_session", "refresh_tokens", ["session_id"])
    op.create_table(
        "auth_action_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(40), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_auth_action_tokens_user_purpose", "auth_action_tokens", ["user_id", "purpose"]
    )
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "hospital_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("hospitals.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "target_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("event_code", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("request_id", sa.String(64)),
        sa.Column("metadata", sa.JSON()),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'denied', 'error', 'accepted')", name="ck_audit_outcome"
        ),
    )
    op.create_index("ix_audit_events_hospital_time", "audit_events", ["hospital_id", "occurred_at"])
    op.create_index("ix_audit_events_actor_time", "audit_events", ["actor_user_id", "occurred_at"])

    _seed_roles_and_permissions()
    _enable_row_level_security()


def _seed_roles_and_permissions() -> None:
    """Seed fixed role/permission identifiers and approved baseline grants."""

    bind = op.get_bind()
    for name, scope in (
        ("platform_admin", "platform"),
        ("hospital_admin", "hospital"),
        ("doctor", "hospital"),
        ("hospital_staff", "hospital"),
    ):
        bind.execute(
            sa.text("INSERT INTO roles (id, name, scope) VALUES (:id, :name, :scope)"),
            {"id": UUID(ROLE_IDS[name]), "name": name, "scope": scope},
        )
    for code, (permission_id, description) in PERMISSIONS.items():
        bind.execute(
            sa.text(
                "INSERT INTO permissions (id, code, description) VALUES (:id, :code, :description)"
            ),
            {"id": UUID(permission_id), "code": code, "description": description},
        )

    role_permissions = {
        "platform_admin": ["platform.hospital.manage"],
        "hospital_admin": [
            "hospital.read",
            "hospital.settings.manage",
            "membership.invite",
            "membership.read",
            "membership.manage",
        ],
        "doctor": ["hospital.read", "chat.use", "knowledge_base.read", "document.read"],
        "hospital_staff": ["hospital.read"],
    }
    for role_name, permission_codes in role_permissions.items():
        for permission_code in permission_codes:
            bind.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_id, permission_id) "
                    "VALUES (:role_id, :permission_id)"
                ),
                {
                    "role_id": UUID(ROLE_IDS[role_name]),
                    "permission_id": UUID(PERMISSIONS[permission_code][0]),
                },
            )


def _enable_row_level_security() -> None:
    """Scope tenant-owned identity rows to the transaction-local actor/hospital."""

    for table in (
        "hospital_memberships",
        "membership_roles",
        "membership_permission_grants",
        "invitations",
    ):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        if table == "hospital_memberships":
            using = (
                "hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid "
                "OR user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
            )
        elif table == "invitations":
            using = (
                "hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid "
                "OR token_hash = current_setting('app.invitation_token_hash', true)"
            )
        else:
            using = (
                "hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid"
            )
        policy_sql = (
            f'CREATE POLICY "{table}_tenant_policy" ON "{table}" '
            f"USING ({using}) WITH CHECK ("
            "hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid)"
        )
        op.execute(policy_sql)

    op.execute("ALTER TABLE user_sessions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE user_sessions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY user_sessions_actor_policy ON user_sessions "
        "USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid) "
        "WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
    )
    op.execute("ALTER TABLE refresh_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE refresh_tokens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY refresh_tokens_actor_policy ON refresh_tokens "
        "USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid "
        "OR token_hash = current_setting('app.refresh_token_hash', true)) "
        "WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
    )
    op.execute("ALTER TABLE auth_action_tokens ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE auth_action_tokens FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY auth_action_tokens_actor_policy ON auth_action_tokens "
        "USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid "
        "OR token_hash = current_setting('app.action_token_hash', true)) "
        "WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
    )
    op.execute("ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY audit_events_read_policy ON audit_events FOR SELECT "
        "USING (actor_user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid "
        "OR hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid)"
    )
    op.execute(
        "CREATE POLICY audit_events_insert_policy ON audit_events FOR INSERT WITH CHECK (true)"
    )


def downgrade() -> None:
    """Remove Stage 2 tables without touching the shared pgvector extension."""

    for table in (
        "audit_events",
        "auth_action_tokens",
        "refresh_tokens",
        "user_sessions",
        "invitations",
        "user_platform_roles",
        "membership_permission_grants",
        "membership_roles",
        "hospital_memberships",
        "role_permissions",
        "permissions",
        "roles",
        "users",
        "hospitals",
    ):
        op.drop_table(table)
