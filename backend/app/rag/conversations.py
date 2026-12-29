"""Owner-scoped history. Reconstruct quotes only from still-authorized source rows."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import JSON, DateTime, ForeignKeyConstraint, Index, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.models import HospitalMembership
from app.db.base import Base
from app.documents.models import DocumentChunk
from app.rag.generation import GroundedModelOutput
from app.rag.grounding import verify
from app.rag.retrieval import _authorized_candidate_query, authorized_knowledge_base_scope
from app.rag.safety import QuestionClass, blocked_reference, classify_question
from app.rag.schemas import ChatCitation, ChatClaim, ChatResponse

MAX_TURNS = 20


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["hospital_id", "membership_id"],
            ["hospital_memberships.hospital_id", "hospital_memberships.id"],
            ondelete="CASCADE",
        ),
        Index("ix_conversation_owner", "hospital_id", "membership_id", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    hospital_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    libraries: Mapped[list[str]] = mapped_column(JSON)
    turns: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Summary(BaseModel):
    id: UUID
    updated_at: datetime
    expires_at: datetime
    count: int


class Turn(BaseModel):
    feedback_token: str | None = None
    message_id: UUID
    question: str
    claims: list[ChatClaim]
    citations: list[ChatCitation]


class History(Summary):
    knowledge_base_ids: list[UUID]
    turns: list[Turn]


def summary(row: Conversation) -> Summary:
    return Summary(
        id=row.id, updated_at=row.updated_at, expires_at=row.expires_at, count=len(row.turns)
    )


def unavailable() -> HTTPException:
    return HTTPException(404, "Conversation unavailable.")


def owner(member: HospitalMembership) -> tuple[Any, ...]:
    return (Conversation.hospital_id == member.hospital_id, Conversation.membership_id == member.id)


async def purge_expired(db: AsyncSession, member: HospitalMembership) -> None:
    await db.execute(
        delete(Conversation)
        .where(*owner(member), Conversation.expires_at <= datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )


async def load(
    db: AsyncSession, member: HospitalMembership, key: UUID, *, lock: bool = False
) -> Conversation:
    stmt = select(Conversation).where(
        *owner(member), Conversation.id == key, Conversation.expires_at > datetime.now(UTC)
    )
    row = await db.scalar(stmt.with_for_update() if lock else stmt)
    if row is None:
        raise unavailable()
    return row


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


async def restore(db: AsyncSession, member: HospitalMembership, row: Conversation) -> History:
    libraries = [UUID(k) for k in row.libraries]
    if not await authorized_knowledge_base_scope(
        db, hospital_id=member.hospital_id, membership_id=member.id, knowledge_base_ids=libraries
    ):
        raise unavailable()
    ids = {UUID(c["id"]) for turn in row.turns for c in turn["refs"]}
    query = _authorized_candidate_query(
        hospital_id=member.hospital_id,
        membership_id=member.id,
        knowledge_base_ids=libraries,
        now=datetime.now(UTC),
    ).where(DocumentChunk.id.in_(ids))
    hits = {
        chunk.id: (chunk, doc, version)
        for chunk, doc, version, _ in (
            await db.execute(query.execution_options(populate_existing=True))
        ).all()
    }
    if set(hits) != ids:
        raise unavailable()
    turns = []
    for item in row.turns:
        if classify_question(item["question"]).classification != QuestionClass.KNOWLEDGE_LOOKUP:
            raise unavailable()
        claims = []
        citations: dict[UUID, ChatCitation] = {}
        evidence = []
        for ref in item["refs"]:
            key = UUID(ref["id"])
            chunk, doc, version = hits[key]
            if any(
                blocked_reference(t)
                for t in (chunk.content, chunk.parent_content, doc.title, chunk.section_title)
                if t
            ):
                raise unavailable()
            quote = None
            for text in (chunk.parent_content, chunk.content):
                if not text:
                    continue
                candidate = text[ref["start"] : ref["end"]]
                if fingerprint(candidate) == ref["digest"]:
                    quote = candidate
                    evidence.append({"chunk_id": str(key), "text": text})
                    break
            if not quote:
                raise unavailable()
            claims.append(ChatClaim(chunk_id=key, quote=quote))
            citations[key] = ChatCitation(
                chunk_id=key,
                document_id=doc.id,
                document_title=doc.title,
                version_number=version.version_number,
                page_number=chunk.page_number,
                section_title=chunk.section_title,
            )
        if verify(
            GroundedModelOutput(status="answered", claims=claims),
            evidence,
            question=item["question"],
        ):
            raise unavailable()
        turns.append(
            Turn(
                feedback_token=item.get("feedback_token"),
                message_id=item["message_id"],
                question=item["question"],
                claims=claims,
                citations=list(citations.values()),
            )
        )
    return History(**summary(row).model_dump(), knowledge_base_ids=libraries, turns=turns)


async def append_turn(
    db: AsyncSession,
    member: HospitalMembership,
    row: Conversation | None,
    libraries: list[UUID],
    question: str,
    result: ChatResponse,
    days: int,
) -> UUID:
    now = datetime.now(UTC)
    if not row:
        await purge_expired(db, member)
        row = Conversation(
            id=uuid4(),
            hospital_id=member.hospital_id,
            membership_id=member.id,
            libraries=[str(k) for k in libraries],
            turns=[],
            updated_at=now,
            expires_at=now + timedelta(days=days),
        )
    if row.expires_at.replace(tzinfo=UTC) <= now:
        raise unavailable()
    ids = {c.chunk_id for c in result.claims}
    if not ids:
        raise unavailable()
    query = _authorized_candidate_query(
        hospital_id=member.hospital_id,
        membership_id=member.id,
        knowledge_base_ids=libraries,
        now=now,
    ).where(DocumentChunk.id.in_(ids))
    hits = {c.id: c for c, _, _, _ in (await db.execute(query)).all()}
    refs = []
    for claim in result.claims:
        chunk = hits.get(claim.chunk_id)
        if not chunk:
            raise unavailable()
        for text in (chunk.parent_content, chunk.content):
            if text and claim.quote in text:
                offset = text.index(claim.quote)
                refs.append(
                    dict(
                        id=str(chunk.id),
                        start=offset,
                        end=offset + len(claim.quote),
                        digest=fingerprint(claim.quote),
                    )
                )
                break
        else:
            raise unavailable()
    row.turns = [
        *row.turns,
        dict(
            message_id=str(result.message_id),
            question=question,
            refs=refs,
            feedback_token=result.feedback_token,
        ),
    ]
    row.updated_at = now
    await restore(db, member, row)
    db.add(row)
    await db.commit()
    return row.id


_FOLLOW = re.compile(
    r"^(?:and\b|what about\b|how about\b|what if\b|which (?:source|document)\b|"
    r"where (?:does it|is that)\b|does (?:it|that|this)\b|can you (?:cite|explain)\b)",
    re.I,
)


def contextualize(question: str, history: History) -> str:
    """Only carry the topic and at most one previous follow-up, never generated prose."""
    if not _FOLLOW.match(question):
        return question
    previous = [turn.question for turn in history.turns]
    anchor = next((q for q in reversed(previous) if not _FOLLOW.match(q)), previous[0])
    parts = [anchor] if anchor == previous[-1] else [anchor, previous[-1]]
    combined = " ".join([*parts, question])
    if len(combined) > 4000:
        raise HTTPException(422, "Please restate the question with its topic.")
    return combined
