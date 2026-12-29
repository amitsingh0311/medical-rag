"""Hospital- and grant-scoped hybrid retrieval over approved document chunks."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, case, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.models import (
    Document,
    DocumentChunk,
    DocumentVersion,
    KnowledgeBase,
    KnowledgeBaseGrant,
)

DEFAULT_RRF_K = 60
MAX_RETRIEVAL_CANDIDATES = 100


@dataclass(frozen=True)
class RetrievedChunk:
    """A retrieved passage with authoritative source metadata and fused rank."""

    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    document_title: str
    version_number: int
    content: str
    page_number: int | None
    section_title: str | None
    knowledge_base_id: UUID
    cosine_similarity: float
    rrf_score: float
    dense_rank: int | None
    keyword_rank: int | None
    parent_content: str | None = None


@dataclass(frozen=True)
class Citation:
    """Server-resolved citation metadata; the model never supplies these fields."""

    chunk_id: UUID
    document_id: UUID
    document_title: str
    version_number: int
    page_number: int | None
    section_title: str | None


def reciprocal_rank_fusion(
    dense_ids: Sequence[UUID],
    keyword_ids: Sequence[UUID],
    *,
    rrf_k: int = DEFAULT_RRF_K,
    limit: int = 10,
    keyword_weight: float = 1.0,
) -> list[tuple[UUID, float, int | None, int | None]]:
    """Combine independent ranked lists without mixing incomparable raw scores."""

    if not math.isfinite(keyword_weight) or keyword_weight <= 0:
        raise ValueError("keyword_weight must be positive and finite")
    if rrf_k < 1 or limit < 1:
        raise ValueError("rrf_k and limit must be positive")
    scores: dict[UUID, float] = {}
    dense_rank: dict[UUID, int] = {}
    keyword_rank: dict[UUID, int] = {}
    for rank, chunk_id in enumerate(dense_ids, start=1):
        if chunk_id not in dense_rank:
            dense_rank[chunk_id] = rank
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (rrf_k + rank)
    for rank, chunk_id in enumerate(keyword_ids, start=1):
        if chunk_id not in keyword_rank:
            keyword_rank[chunk_id] = rank
            scores[chunk_id] = scores.get(chunk_id, 0.0) + keyword_weight / (rrf_k + rank)
    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id.hex))
    return [
        (chunk_id, scores[chunk_id], dense_rank.get(chunk_id), keyword_rank.get(chunk_id))
        for chunk_id in ordered[:limit]
    ]


def resolve_citations(
    retrieved: Sequence[RetrievedChunk], candidate_chunk_ids: Sequence[UUID]
) -> list[Citation] | None:
    """Resolve only citations to passages actually retrieved for this request."""

    if not candidate_chunk_ids or len(candidate_chunk_ids) != len(set(candidate_chunk_ids)):
        return None
    by_id = {chunk.chunk_id: chunk for chunk in retrieved}
    if any(chunk_id not in by_id for chunk_id in candidate_chunk_ids):
        return None
    return [
        Citation(
            chunk_id=chunk.chunk_id,
            document_id=chunk.document_id,
            document_title=chunk.document_title,
            version_number=chunk.version_number,
            page_number=chunk.page_number,
            section_title=chunk.section_title,
        )
        for chunk_id in candidate_chunk_ids
        for chunk in [by_id[chunk_id]]
    ]


def _authorized_candidate_query(
    *,
    hospital_id: UUID,
    membership_id: UUID,
    knowledge_base_ids: Sequence[UUID],
    now: datetime,
) -> Select[tuple[DocumentChunk, Document, DocumentVersion, KnowledgeBase]]:
    """Build a query with tenant, grant, approval, current-version, and date filters."""

    return (
        select(DocumentChunk, Document, DocumentVersion, KnowledgeBase)
        .join(
            DocumentVersion,
            (DocumentVersion.hospital_id == DocumentChunk.hospital_id)
            & (DocumentVersion.id == DocumentChunk.document_version_id),
        )
        .join(
            Document,
            (Document.hospital_id == DocumentVersion.hospital_id)
            & (Document.id == DocumentVersion.document_id),
        )
        .join(
            KnowledgeBase,
            (KnowledgeBase.hospital_id == Document.hospital_id)
            & (KnowledgeBase.id == Document.knowledge_base_id),
        )
        .join(
            KnowledgeBaseGrant,
            (KnowledgeBaseGrant.hospital_id == KnowledgeBase.hospital_id)
            & (KnowledgeBaseGrant.knowledge_base_id == KnowledgeBase.id),
        )
        .where(
            DocumentChunk.hospital_id == hospital_id,
            Document.hospital_id == hospital_id,
            DocumentVersion.hospital_id == hospital_id,
            KnowledgeBase.hospital_id == hospital_id,
            KnowledgeBaseGrant.hospital_id == hospital_id,
            KnowledgeBaseGrant.membership_id == membership_id,
            KnowledgeBaseGrant.knowledge_base_id.in_(knowledge_base_ids),
            KnowledgeBase.status == "active",
            Document.status == "ready",
            Document.current_version == DocumentVersion.version_number,
            DocumentVersion.approval_status == "approved",
            (DocumentVersion.effective_date.is_(None) | (DocumentVersion.effective_date <= now)),
            (DocumentVersion.expires_at.is_(None) | (DocumentVersion.expires_at > now)),
        )
    )


async def authorized_knowledge_base_scope(
    session: AsyncSession,
    *,
    hospital_id: UUID,
    membership_id: UUID,
    knowledge_base_ids: Sequence[UUID],
) -> bool:
    """Confirm every requested KB is active and granted before query text leaves the app."""

    requested = set(knowledge_base_ids)
    if not requested:
        return False
    authorized = set(
        (
            await session.scalars(
                select(KnowledgeBase.id)
                .join(
                    KnowledgeBaseGrant,
                    (KnowledgeBaseGrant.hospital_id == KnowledgeBase.hospital_id)
                    & (KnowledgeBaseGrant.knowledge_base_id == KnowledgeBase.id),
                )
                .where(
                    KnowledgeBase.hospital_id == hospital_id,
                    KnowledgeBaseGrant.hospital_id == hospital_id,
                    KnowledgeBaseGrant.membership_id == membership_id,
                    KnowledgeBase.status == "active",
                    KnowledgeBase.id.in_(requested),
                )
            )
        ).all()
    )
    return authorized == requested


async def retrieve_authorized_chunks(
    session: AsyncSession,
    *,
    hospital_id: UUID,
    membership_id: UUID,
    knowledge_base_ids: Sequence[UUID],
    query_text: str,
    keyword_variants: Sequence[str] = (),
    keyword_weight: float = 1.0,
    query_embedding: list[float],
    embedding_model: str,
    embedding_revision: str | None,
    limit: int = 8,
    candidate_limit: int = 40,
    rrf_k: int = DEFAULT_RRF_K,
    now: datetime | None = None,
) -> list[RetrievedChunk]:
    """Retrieve dense and full-text candidates only after explicit tenant/grant filters."""

    normalized_query = query_text.strip()
    if not normalized_query or not query_embedding or not knowledge_base_ids:
        return []
    if not 1 <= limit <= MAX_RETRIEVAL_CANDIDATES:
        raise ValueError("limit is outside the supported range")
    if not 1 <= candidate_limit <= MAX_RETRIEVAL_CANDIDATES:
        raise ValueError("candidate_limit is outside the supported range")

    retrieved_at = now or datetime.now(UTC)
    base = _authorized_candidate_query(
        hospital_id=hospital_id,
        membership_id=membership_id,
        knowledge_base_ids=knowledge_base_ids,
        now=retrieved_at,
    )
    # CASE protects the distance operator even if PostgreSQL reorders predicates.
    compatible = (
        (DocumentChunk.embedding_model == embedding_model)
        & (DocumentChunk.embedding_revision == embedding_revision)
        & (func.vector_dims(DocumentChunk.embedding) == len(query_embedding))
    )
    distance = case((compatible, DocumentChunk.embedding.cosine_distance(query_embedding)))
    base = base.where(compatible).add_columns(distance.label("cosine_distance"))
    dense_rows = (
        await session.execute(
            base.order_by(distance.asc(), DocumentChunk.id.asc()).limit(candidate_limit)
        )
    ).all()

    search_vector = literal_column("document_chunks.search_vector")
    query = func.plainto_tsquery("english", normalized_query)
    literal_match = search_vector.op("@@")(query)
    for variant in keyword_variants[:5]:
        query = query.op("||")(func.plainto_tsquery("english", variant))
    rank = func.ts_rank_cd(search_vector, query)
    order = [rank.desc(), DocumentChunk.id.asc()]
    if keyword_variants:
        order.insert(0, literal_match.desc())
    keyword_rows = (
        await session.execute(
            base.where(search_vector.op("@@")(query)).order_by(*order).limit(candidate_limit)
        )
    ).all()

    dense_ids = [row[0].id for row in dense_rows]
    keyword_ids = [row[0].id for row in keyword_rows]
    fused = reciprocal_rank_fusion(
        dense_ids, keyword_ids, rrf_k=rrf_k, limit=limit, keyword_weight=keyword_weight
    )
    rows_by_id = {row[0].id: row for row in [*dense_rows, *keyword_rows]}
    results: list[RetrievedChunk] = []
    for chunk_id, score, dense_position, keyword_position in fused:
        chunk, document, version, knowledge_base, raw_distance = rows_by_id[chunk_id]
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=document.id,
                document_version_id=version.id,
                document_title=document.title,
                version_number=version.version_number,
                content=chunk.content,
                parent_content=chunk.parent_content,
                page_number=chunk.page_number,
                section_title=chunk.section_title,
                knowledge_base_id=knowledge_base.id,
                cosine_similarity=1.0 - float(raw_distance),
                rrf_score=score,
                dense_rank=dense_position,
                keyword_rank=keyword_position,
            )
        )
    return results
