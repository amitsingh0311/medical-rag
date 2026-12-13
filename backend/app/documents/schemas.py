"""Validated request and response contracts for knowledge bases and documents."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class KnowledgeBaseCreate(BaseModel):
    name: NonEmptyText = Field(max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    access_classification: Literal["restricted", "hospital_shared"] = "restricted"


class KnowledgeBaseGrantRequest(BaseModel):
    membership_id: UUID


class DocumentApprovalRequest(BaseModel):
    approval_status: Literal["approved", "rejected"]


class KnowledgeBaseResponse(BaseModel):
    id: UUID
    name: str
    description: str | None
    access_classification: str
    status: str
    corpus_version: int

    model_config = ConfigDict(from_attributes=True)


class DocumentVersionResponse(BaseModel):
    version_number: int
    original_filename: str
    media_type: str
    size_bytes: int
    sha256: str
    approval_status: str
    source_organization: str | None
    author_department: str | None
    effective_date: datetime | None
    review_date: datetime | None
    expires_at: datetime | None
    uploaded_at: datetime
    processing_status: str
    safe_error_code: str | None


class DocumentResponse(BaseModel):
    id: UUID
    knowledge_base_id: UUID
    title: str
    category: str
    description: str | None
    status: str
    current_version: int
    created_at: datetime
    processing_status: str
    safe_error_code: str | None
    version: DocumentVersionResponse
