"""Validated request and response contracts for grounded chat."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    """One question with explicit library selectors and optional saved context."""

    model_config = ConfigDict(extra="forbid")

    save_history: bool = False
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=4000)
    knowledge_base_ids: list[UUID] = Field(min_length=1, max_length=10)
    locale: str = Field(
        default="en", min_length=2, max_length=20, pattern=r"^[a-zA-Z]{2,3}(-[A-Za-z]{2,8}){0,2}$"
    )

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Question cannot be blank")
        return normalized

    @field_validator("knowledge_base_ids")
    @classmethod
    def require_unique_knowledge_bases(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("Knowledge-base selectors must be unique")
        return value


class ChatClaim(BaseModel):
    """One source quotation bound to one selected evidence passage."""

    model_config = ConfigDict(extra="forbid")
    quote: str = Field(min_length=1, max_length=1500)
    chunk_id: UUID


class ChatCitation(BaseModel):
    """Source metadata resolved by the backend from an authorized chunk."""

    chunk_id: UUID
    document_id: UUID
    document_title: str
    version_number: int
    page_number: int | None
    section_title: str | None


class ChatSafety(BaseModel):
    """Safety classification and user-facing handling notes."""

    classification: Literal["knowledge_lookup", "patient_specific", "emergency", "unsupported"]
    warnings: list[str] = Field(default_factory=list)
    requires_professional_review: bool = True


class ChatMetadata(BaseModel):
    """Non-sensitive processing metadata; raw prompts and provider payloads are omitted."""

    cache_hit: bool = False
    model: str | None = None
    retrieved_count: int = 0
    latency_ms: int = Field(ge=0)


class ChatResponse(BaseModel):
    """Grounded answer, abstention, or emergency notice."""

    feedback_token: str | None = None
    conversation_id: UUID | None = None
    message_id: UUID
    status: Literal["answered", "abstained", "emergency"]
    answer: str
    claims: list[ChatClaim] = Field(default_factory=list, max_length=8)
    citations: list[ChatCitation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    safety: ChatSafety
    metadata: ChatMetadata
