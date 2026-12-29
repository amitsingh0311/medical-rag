"""Search normalization, constrained variants and weighted fusion."""

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.rag.query import SearchPlan, plan_search
from app.rag.retrieval import reciprocal_rank_fusion
from scripts.benchmark_terminology import compare


def plan(question: str, advanced: bool = True) -> SearchPlan:
    return plan_search(question, advanced=advanced, candidate_limit=40, top_k=8, keyword_weight=1.5)


def test_code_normalization_and_bounded_pool() -> None:
    raw = "  ＳＯＰ‑ICU‑023  "
    assert plan(raw) == SearchPlan("SOP-ICU-023", (), 16, 1.5)
    assert plan(raw, False) == SearchPlan(raw, (), 40, 1.0)
    assert plan("Find SOP-ICU-023 document").variants[-1] == "SOP-ICU-023"
    assert plan("Find SOP-ICU-023 for training only").candidates == 40


def test_scoped_variants_do_not_drop_qualifiers() -> None:
    assert "chronic kidney disease screening?" in plan("Where can I find CKD screening?").variants
    assert "AKI monitoring" in plan("acute kidney injury monitoring").variants
    assert "kidney training" in plan("renal training").variants
    assert not plan("renal").variants
    assert not plan("MS MI DM XCKD").variants
    assert not plan("SOP-ICU-023").variants
    assert "SOP-ICU-023" not in plan("Find SOP-ICU-023 exceptions").variants
    assert len(plan("SOP CKD AKI HTN ICU ECG EKG").variants) <= 5


def test_weighted_rrf_keeps_original_ranks() -> None:
    first, second = uuid4(), uuid4()
    result = reciprocal_rank_fusion([first, second], [second, first], keyword_weight=1.5)
    assert result[0][0] == second
    assert result[0][1] == pytest.approx(1 / 62 + 1.5 / 61)
    assert result[0][2:] == (2, 1)
    for value in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            reciprocal_rank_fusion([], [], keyword_weight=value)


def test_postgres_terminology() -> None:
    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Needs isolated PostgreSQL")

    async def verify() -> None:
        engine = create_async_engine(url, hide_parameters=True)
        try:
            async with AsyncSession(engine) as session:
                result = await compare(session)
                assert result["advanced"]["top1"] > result["baseline"]["top1"]
                assert result["advanced"]["keyword_hits"] == result["advanced"]["total"]
        finally:
            await engine.dispose()

    asyncio.run(verify())
