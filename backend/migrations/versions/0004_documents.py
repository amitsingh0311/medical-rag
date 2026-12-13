"""Add tenant-scoped knowledge bases, document versions and processing jobs."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0004_documents"
down_revision = "0003_audit_insert_policy"
branch_labels = None
depends_on = None


DOCUMENT_PERMISSIONS = {
    "knowledge_base.manage": (
        "00000000-0000-4000-8000-000000000110",
        "Create knowledge bases and manage membership access",
    ),
    "document.manage": (
        "00000000-0000-4000-8000-000000000111",
        "Upload and manage hospital documents",
    ),
    "document.approve": (
        "00000000-0000-4000-8000-000000000112",
        "Approve or revoke a document version for knowledge access",
    ),
}


def _tenant_rls(table: str) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
    op.execute(
        f'CREATE POLICY "{table}_tenant_policy" ON "{table}" '
        "USING (hospital_id = NULLIF(current_setting('app.current_hospital_id', true), '')::uuid) "
        "WITH CHECK (hospital_id = NULLIF(current_setting('app.current_hospital_id', true), "
        "'')::uuid)"
    )


def upgrade() -> None:
    """Create document catalog tables with composite tenant ownership and RLS."""

    op.create_table(
        "knowledge_bases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(1000)),
        sa.Column(
            "access_classification", sa.String(32), nullable=False, server_default="restricted"
        ),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("corpus_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "id", name="uq_knowledge_bases_hospital_id_id"),
        sa.UniqueConstraint("hospital_id", "name", name="uq_knowledge_bases_hospital_name"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_knowledge_bases_status"),
        sa.CheckConstraint(
            "access_classification IN ('restricted', 'hospital_shared')",
            name="ck_knowledge_bases_access_classification",
        ),
    )
    op.create_index(
        "ix_knowledge_bases_hospital_status", "knowledge_bases", ["hospital_id", "status"]
    )

    op.create_table(
        "knowledge_base_grants",
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("knowledge_base_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("granted_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "knowledge_base_id"],
            ["knowledge_bases.hospital_id", "knowledge_bases.id"],
            ondelete="CASCADE",
            name="fk_knowledge_base_grants_knowledge_base_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
            name="fk_knowledge_base_grants_membership_tenant",
        ),
        sa.ForeignKeyConstraint(["granted_by_user_id"], ["users.id"], ondelete="RESTRICT"),
    )
    op.create_index(
        "ix_knowledge_base_grants_membership",
        "knowledge_base_grants",
        ["hospital_id", "membership_id"],
    )

    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_base_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("description", sa.String(2000)),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["hospital_id", "knowledge_base_id"],
            ["knowledge_bases.hospital_id", "knowledge_bases.id"],
            ondelete="RESTRICT",
            name="fk_documents_knowledge_base_tenant",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "id", name="uq_documents_hospital_id_id"),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'review', 'ready', 'failed', 'archived')",
            name="ck_documents_status",
        ),
    )
    op.create_index(
        "ix_documents_hospital_kb_status",
        "documents",
        ["hospital_id", "knowledge_base_id", "status"],
    )
    op.create_index("ix_documents_hospital_created", "documents", ["hospital_id", "created_at"])

    op.create_table(
        "document_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(120), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False, unique=True),
        sa.Column("source_organization", sa.String(300)),
        sa.Column("author_department", sa.String(300)),
        sa.Column("approval_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("effective_date", sa.DateTime(timezone=True)),
        sa.Column("review_date", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("uploaded_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "uploaded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "document_id"],
            ["documents.hospital_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_document_versions_document_tenant",
        ),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "id", name="uq_document_versions_hospital_id_id"),
        sa.UniqueConstraint(
            "hospital_id", "document_id", "version_number", name="uq_document_versions_number"
        ),
        sa.CheckConstraint("version_number > 0", name="ck_document_versions_number_positive"),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected', 'superseded')",
            name="ck_document_versions_approval_status",
        ),
    )
    op.create_index(
        "ix_document_versions_document", "document_versions", ["hospital_id", "document_id"]
    )

    op.create_table(
        "document_processing_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        sa.Column("safe_error_code", sa.String(80)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["hospital_id", "document_version_id"],
            ["document_versions.hospital_id", "document_versions.id"],
            ondelete="CASCADE",
            name="fk_document_jobs_version_tenant",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'failed', 'cancelled')",
            name="ck_document_jobs_status",
        ),
        sa.CheckConstraint("attempts >= 0 AND max_attempts > 0", name="ck_document_jobs_attempts"),
    )
    op.create_index("ix_document_jobs_queue", "document_processing_jobs", ["status", "created_at"])
    op.create_index(
        "ix_document_jobs_hospital", "document_processing_jobs", ["hospital_id", "created_at"]
    )

    op.create_table(
        "document_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("hospital_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("section_title", sa.String(500)),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column("embedding_model", sa.String(300), nullable=False),
        sa.Column("embedding_revision", sa.String(100)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id", "document_version_id"],
            ["document_versions.hospital_id", "document_versions.id"],
            ondelete="CASCADE",
            name="fk_document_chunks_version_tenant",
        ),
        sa.UniqueConstraint(
            "hospital_id",
            "document_version_id",
            "chunk_index",
            name="uq_document_chunks_version_index",
        ),
        sa.CheckConstraint("chunk_index >= 0", name="ck_document_chunks_index"),
    )
    op.create_index(
        "ix_document_chunks_hospital_doc",
        "document_chunks",
        ["hospital_id", "document_version_id"],
    )
    op.execute(
        "ALTER TABLE document_chunks ADD COLUMN search_vector tsvector GENERATED ALWAYS AS "
        "(to_tsvector('english', content)) STORED"
    )
    op.create_index(
        "ix_document_chunks_search_vector",
        "document_chunks",
        ["search_vector"],
        postgresql_using="gin",
    )

    bind = op.get_bind()
    permissions = [
        {
            "id": value[0],
            "code": code,
            "description": value[1],
        }
        for code, value in DOCUMENT_PERMISSIONS.items()
    ]
    bind.execute(
        sa.text(
            "INSERT INTO permissions (id, code, description) VALUES (:id, :code, :description)"
        ),
        permissions,
    )
    hospital_admin_id = "00000000-0000-4000-8000-000000000002"
    codes = ["knowledge_base.manage", "knowledge_base.read", "document.manage", "document.read"]
    role_rows = [
        {
            "role_id": hospital_admin_id,
            "permission_id": (
                DOCUMENT_PERMISSIONS[code][0]
                if code in DOCUMENT_PERMISSIONS
                else "00000000-0000-4000-8000-000000000108"
                if code == "knowledge_base.read"
                else "00000000-0000-4000-8000-000000000109"
            ),
        }
        for code in codes
    ]
    bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) VALUES "
            "(:role_id, :permission_id)"
        ),
        role_rows,
    )

    for table in (
        "knowledge_bases",
        "knowledge_base_grants",
        "documents",
        "document_versions",
        "document_processing_jobs",
        "document_chunks",
    ):
        _tenant_rls(table)


def downgrade() -> None:
    """Remove the Stage 4 document catalog and its permissions."""

    for table in (
        "document_chunks",
        "document_processing_jobs",
        "document_versions",
        "documents",
        "knowledge_base_grants",
        "knowledge_bases",
    ):
        op.execute(f'DROP POLICY IF EXISTS "{table}_tenant_policy" ON "{table}"')
        op.drop_table(table)
    op.execute(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code IN "
        "('knowledge_base.manage', 'document.manage')) "
        "OR (role_id = '00000000-0000-4000-8000-000000000002'::uuid AND permission_id IN "
        "('00000000-0000-4000-8000-000000000108'::uuid, "
        "'00000000-0000-4000-8000-000000000109'::uuid))"
    )
    op.execute(
        "DELETE FROM permissions WHERE code IN "
        "('knowledge_base.manage', 'document.manage', 'document.approve')"
    )
