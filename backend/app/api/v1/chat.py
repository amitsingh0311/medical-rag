"""Authenticated, hospital-scoped RAG chat endpoint."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    get_database_session,
    require_database,
    require_permission,
    verify_csrf,
)
from app.auth.models import HospitalMembership
from app.rag.schemas import ChatRequest, ChatResponse
from app.rag.service import RagService, RagServiceUnavailable

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
async def ask_question(
    body: ChatRequest,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("chat.use")),
    _knowledge_base_permission: HospitalMembership = Depends(
        require_permission("knowledge_base.read")
    ),
    _csrf: None = Depends(verify_csrf),
    db: AsyncSession | None = Depends(get_database_session),
) -> ChatResponse:
    """Answer one question using only current approved passages in granted KBs."""

    session = require_database(db)
    service: RagService = request.app.state.rag_service
    try:
        return await service.answer(
            body,
            session=session,
            hospital_id=membership.hospital_id,
            membership_id=membership.id,
        )
    except RagServiceUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The learning knowledge service is temporarily unavailable.",
        ) from None
