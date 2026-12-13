"""Validated request and response contracts for grounded chat."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    """A question and explicit knowledge-base selectors for one stateless turn."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)
    knowledge_base_ids: list[UUID] = Field(min_length=1, max_length=10)
    locale: str = Field(default="en", min_length=2, max_length=20)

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

    message_id: UUID
    status: Literal["answered", "abstained", "emergency"]
    answer: str
    citations: list[ChatCitation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    safety: ChatSafety
    metadata: ChatMetadata
