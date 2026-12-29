"""Authenticated, hospital-scoped RAG chat endpoint."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    get_database_session,
    require_database,
    require_permission,
    verify_csrf,
)
from app.auth.models import HospitalMembership
from app.core.telemetry import current
from app.documents.models import DocumentChunk, KnowledgeBaseGrant
from app.rag import conversations as history
from app.rag.feedback import issue
from app.rag.retrieval import _authorized_candidate_query
from app.rag.safety import QuestionClass, blocked_reference, classify_question
from app.rag.schemas import ChatRequest, ChatResponse
from app.rag.service import RagService, RagServiceUnavailable

router = APIRouter(tags=["chat"])
chat_access = require_permission("chat.use")
library_access = require_permission("knowledge_base.read")


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(private_response)])
async def ask_question(
    body: ChatRequest,
    request: Request,
    membership: HospitalMembership = Depends(chat_access),
    _knowledge_base_permission: HospitalMembership = Depends(library_access),
    _csrf: None = Depends(verify_csrf),
    db: AsyncSession | None = Depends(get_database_session),
) -> ChatResponse:
    """Use current evidence for each turn, including saved follow-ups."""

    session = require_database(db)
    service: RagService = request.app.state.rag_service
    trace = current.get()
    if trace is not None:
        trace.chat = True
    thread = None
    question = body.question
    if (
        body.conversation_id
        and classify_question(question).classification == QuestionClass.KNOWLEDGE_LOOKUP
    ):
        thread = await history.load(session, membership, body.conversation_id, lock=True)
        if set(thread.libraries) != {str(key) for key in body.knowledge_base_ids}:
            raise history.unavailable()
        if len(thread.turns) >= history.MAX_TURNS:
            raise HTTPException(409, "Conversation is full. Start a new conversation.")
        detail = await history.restore(session, membership, thread)
        body = body.model_copy(update={"question": history.contextualize(question, detail)})
    try:
        result = await service.answer(
            body,
            session=session,
            hospital_id=membership.hospital_id,
            membership_id=membership.id,
        )
        result.feedback_token = issue(result, membership, request.app.state.settings)
        if (body.save_history or thread is not None) and result.status == "answered":
            result.conversation_id = await history.append_turn(
                session,
                membership,
                thread,
                body.knowledge_base_ids,
                question,
                result,
                request.app.state.settings.conversation_retention_days,
            )
        if trace is not None:
            trace.outcome = result.status
        return result
    except RagServiceUnavailable as exc:
        if exc.code == "generation_budget_exhausted":
            raise HTTPException(429, exc.code) from None
        if exc.code == "request_token_limit":
            raise HTTPException(413, exc.code) from None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The learning knowledge service is temporarily unavailable.",
        ) from None


@router.get("/conversations")
async def list_conversations(
    response: Response,
    membership: HospitalMembership = Depends(chat_access),
    _permission: HospitalMembership = Depends(library_access),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[history.Summary]:
    response.headers["Cache-Control"] = "no-store"
    session = require_database(db)
    await history.purge_expired(session, membership)
    rows = await session.scalars(
        select(history.Conversation)
        .where(*history.owner(membership), history.Conversation.expires_at > datetime.now(UTC))
        .order_by(history.Conversation.updated_at.desc())
    )
    result = [history.summary(row) for row in rows]
    await session.commit()
    return result


@router.get("/conversations/{conversation_id}")
async def read_conversation(
    conversation_id: UUID,
    response: Response,
    membership: HospitalMembership = Depends(chat_access),
    _permission: HospitalMembership = Depends(library_access),
    db: AsyncSession | None = Depends(get_database_session),
) -> history.History:
    response.headers["Cache-Control"] = "no-store"
    session = require_database(db)
    return await history.restore(
        session, membership, await history.load(session, membership, conversation_id)
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID,
    membership: HospitalMembership = Depends(chat_access),
    _csrf: None = Depends(verify_csrf),
    db: AsyncSession | None = Depends(get_database_session),
) -> None:
    session = require_database(db)
    removed = await session.scalar(
        delete(history.Conversation)
        .where(*history.owner(membership), history.Conversation.id == conversation_id)
        .returning(history.Conversation.id)
    )
    if removed is None:
        raise history.unavailable()
    await session.commit()


class Preview(BaseModel):
    document_id: UUID
    version_number: int
    page_number: int | None
    text: str
    pdf: bool


@router.get("/chat/sources/{chunk_id}", dependencies=[Depends(private_response)])
async def preview_source(
    chunk_id: UUID,
    membership: HospitalMembership = Depends(chat_access),
    _library: HospitalMembership = Depends(library_access),
    _document: HospitalMembership = Depends(require_permission("document.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Preview:
    session = require_database(db)
    grants = await session.scalars(
        select(KnowledgeBaseGrant.knowledge_base_id).where(
            KnowledgeBaseGrant.hospital_id == membership.hospital_id,
            KnowledgeBaseGrant.membership_id == membership.id,
        )
    )
    query = _authorized_candidate_query(
        hospital_id=membership.hospital_id,
        membership_id=membership.id,
        knowledge_base_ids=grants.all(),
        now=datetime.now(UTC),
    ).where(DocumentChunk.id == chunk_id)
    row = (await session.execute(query)).first()
    if row:
        chunk, doc, version, _ = row
        text = chunk.parent_content or chunk.content
        if not any(
            blocked_reference(value)
            for value in (chunk.content, chunk.parent_content, doc.title, chunk.section_title)
            if value
        ):
            return Preview(
                document_id=doc.id,
                version_number=version.version_number,
                page_number=chunk.page_number,
                text=text,
                pdf=version.media_type == "application/pdf",
            )
    raise HTTPException(404, "Source unavailable.")


class HistorySearch(BaseModel):
    query: str = Field(min_length=1, max_length=120, pattern=r"\S")


@router.post(
    "/conversations/search", dependencies=[Depends(private_response), Depends(verify_csrf)]
)
async def search_conversations(
    body: HistorySearch,
    membership: HospitalMembership = Depends(chat_access),
    _permission: HospitalMembership = Depends(library_access),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[history.Summary]:
    """Search owned question text locally. No query strings in URLs or external requests."""
    session = require_database(db)
    rows = await session.scalars(
        select(history.Conversation)
        .where(*history.owner(membership), history.Conversation.expires_at > datetime.now(UTC))
        .order_by(history.Conversation.updated_at.desc())
    )
    needle = body.query.strip().casefold()
    results = []
    for row in rows:
        if not any(needle in turn["question"].casefold() for turn in row.turns):
            continue
        try:
            await history.restore(session, membership, row)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            continue
        results.append(history.summary(row))
    return results
