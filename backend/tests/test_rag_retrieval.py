"""Retrieval ranking, authorization filters, and citation resolution tests."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.rag.retrieval import (
    RetrievedChunk,
    _authorized_candidate_query,
    reciprocal_rank_fusion,
    resolve_citations,
    retrieve_authorized_chunks,
)


def _hit(chunk_id: UUID) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        document_id=uuid4(),
        document_version_id=uuid4(),
        document_title="Public synthetic guideline",
        version_number=2,
        content="Synthetic evidence passage.",
        page_number=4,
        section_title="Example section",
        knowledge_base_id=uuid4(),
        cosine_similarity=0.8,
        rrf_score=0.02,
        dense_rank=1,
        keyword_rank=2,
    )


def test_rrf_combines_lists_deduplicates_and_respects_limit() -> None:
    first, second, third = uuid4(), uuid4(), uuid4()

    results = reciprocal_rank_fusion([first, first, second], [second, first, third], limit=2)

    assert [item[0] for item in results] == [first, second]
    assert results[0][2:] == (1, 2)
    assert results[1][2:] == (3, 1)
    assert results[0][1] > results[1][1]


def test_rrf_rejects_invalid_rank_parameters() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        reciprocal_rank_fusion([], [], limit=0)


def test_citations_resolve_only_to_retrieved_chunks_and_server_metadata() -> None:
    hit = _hit(uuid4())

    citations = resolve_citations([hit], [hit.chunk_id])

    assert citations is not None
    assert citations[0].document_title == hit.document_title
    assert citations[0].document_id == hit.document_id
    assert citations[0].version_number == hit.version_number
    assert citations[0].page_number == hit.page_number


def test_citations_reject_unknown_or_duplicate_model_chunk_ids() -> None:
    hit = _hit(uuid4())

    assert resolve_citations([hit], [uuid4()]) is None
    assert resolve_citations([hit], [hit.chunk_id, hit.chunk_id]) is None
    assert resolve_citations([hit], []) is None


def test_candidate_query_filters_tenant_grant_approval_version_and_dates() -> None:
    hospital_id, membership_id, knowledge_base_id = uuid4(), uuid4(), uuid4()
    retrieved_at = datetime(2026, 12, 12, tzinfo=UTC)
    statement = _authorized_candidate_query(
        hospital_id=hospital_id,
        membership_id=membership_id,
        knowledge_base_ids=[knowledge_base_id],
        now=retrieved_at,
    )
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    params = compiled.params

    assert "knowledge_base_grants.membership_id" in sql
    assert "documents.current_version = document_versions.version_number" in sql
    assert "document_versions.approval_status" in sql
    assert "document_versions.effective_date" in sql
    assert "document_versions.expires_at" in sql
    assert list(params.values()).count(hospital_id) >= 4
    assert membership_id in params.values()
    assert knowledge_base_id in params["knowledge_base_id_1"]


def test_empty_scope_short_circuits_without_database_access() -> None:
    class NoDatabaseAccess:
        async def execute(self, _statement):
            raise AssertionError("empty authorized scope must short-circuit")

    result = asyncio.run(
        retrieve_authorized_chunks(
            NoDatabaseAccess(),  # type: ignore[arg-type]
            hospital_id=uuid4(),
            membership_id=uuid4(),
            knowledge_base_ids=[],
            query_text="query",
            embedding_model="test",
            embedding_revision=None,
            query_embedding=[0.0] * 2048,
        )
    )
    assert result == []
