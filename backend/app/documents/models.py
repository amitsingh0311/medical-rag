"""Persistence models for hospital knowledge bases and uploaded document versions."""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class KnowledgeBase(Base):
    """Hospital-owned corpus container with explicit membership grants."""

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        UniqueConstraint("hospital_id", "id", name="uq_knowledge_bases_hospital_id_id"),
        UniqueConstraint("hospital_id", "name", name="uq_knowledge_bases_hospital_name"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_knowledge_bases_status"),
        CheckConstraint(
            "access_classification IN ('restricted', 'hospital_shared')",
            name="ck_knowledge_bases_access_classification",
        ),
        Index("ix_knowledge_bases_hospital_status", "hospital_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hospitals.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    access_classification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="restricted"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    corpus_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class KnowledgeBaseGrant(Base):
    """Explicit access to a knowledge base for one active hospital membership."""

    __tablename__ = "knowledge_base_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "knowledge_base_id"],
            ["knowledge_bases.hospital_id", "knowledge_bases.id"],
            ondelete="CASCADE",
            name="fk_knowledge_base_grants_knowledge_base_tenant",
        ),
        ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
            name="fk_knowledge_base_grants_membership_tenant",
        ),
        Index("ix_knowledge_base_grants_membership", "hospital_id", "membership_id"),
    )

    hospital_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    knowledge_base_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    membership_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    granted_by_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Document(Base):
    """Logical document whose versions are immutable source objects."""

    __tablename__ = "documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "knowledge_base_id"],
            ["knowledge_bases.hospital_id", "knowledge_bases.id"],
            ondelete="RESTRICT",
            name="fk_documents_knowledge_base_tenant",
        ),
        UniqueConstraint("hospital_id", "id", name="uq_documents_hospital_id_id"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'review', 'ready', 'failed', 'archived')",
            name="ck_documents_status",
        ),
        Index("ix_documents_hospital_kb_status", "hospital_id", "knowledge_base_id", "status"),
        Index("ix_documents_hospital_created", "hospital_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hospitals.id", ondelete="RESTRICT"), nullable=False
    )
    knowledge_base_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DocumentVersion(Base):
    """Immutable metadata for one privately stored upload."""

    __tablename__ = "document_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "document_id"],
            ["documents.hospital_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_document_versions_document_tenant",
        ),
        UniqueConstraint("hospital_id", "id", name="uq_document_versions_hospital_id_id"),
        UniqueConstraint(
            "hospital_id", "document_id", "version_number", name="uq_document_versions_number"
        ),
        CheckConstraint("version_number > 0", name="ck_document_versions_number_positive"),
        CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected', 'superseded')",
            name="ck_document_versions_approval_status",
        ),
        Index("ix_document_versions_document", "hospital_id", "document_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    source_organization: Mapped[str | None] = mapped_column(String(300))
    author_department: Mapped[str | None] = mapped_column(String(300))
    approval_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    effective_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_by_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DocumentProcessingJob(Base):
    """Durable, tenant-bound processing request with retry and safe error fields."""

    __tablename__ = "document_processing_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "document_version_id"],
            ["document_versions.hospital_id", "document_versions.id"],
            ondelete="CASCADE",
            name="fk_document_jobs_version_tenant",
        ),
        CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'failed', 'cancelled')",
            name="ck_document_jobs_status",
        ),
        CheckConstraint("attempts >= 0 AND max_attempts > 0", name="ck_document_jobs_attempts"),
        UniqueConstraint("idempotency_key", name="uq_document_jobs_idempotency_key"),
        Index("ix_document_jobs_queue", "status", "created_at"),
        Index("ix_document_jobs_hospital", "hospital_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    safe_error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentChunk(Base):
    """Tenant-bound extracted passage and its versioned dense embedding."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "document_version_id"],
            ["document_versions.hospital_id", "document_versions.id"],
            ondelete="CASCADE",
            name="fk_document_chunks_version_tenant",
        ),
        UniqueConstraint(
            "hospital_id",
            "document_version_id",
            "chunk_index",
            name="uq_document_chunks_version_index",
        ),
        CheckConstraint("chunk_index >= 0", name="ck_document_chunks_index"),
        Index("ix_document_chunks_hospital_doc", "hospital_id", "document_version_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer)
    section_title: Mapped[str | None] = mapped_column(String(500))
    parent_content: Mapped[str | None] = mapped_column(Text)
    token_count: Mapped[int | None] = mapped_column(Integer)
    text_quality: Mapped[int | None] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(
        Vector().with_variant(JSON(), "sqlite"), nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(String(300), nullable=False)
    embedding_revision: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
