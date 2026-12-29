"""Budget limits must survive app rollback and parallel callers."""

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth.dependencies import set_hospital_context
from app.core.config import Settings
from app.db.base import Base
from app.rag.budget import Budget, BudgetExceeded, Charge, summary


def test_budget_settlement_and_limits() -> None:
    async def run() -> None:
        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        settings = Settings(rag_daily_tokens=100, rag_monthly_tokens=120, rag_request_tokens=80)
        h, m = uuid4(), uuid4()
        b = Budget(engine, settings, h, m)
        with pytest.raises(BudgetExceeded, match="request_token_limit"):
            await b.reserve(81)
        key = await b.reserve(80)
        await b.settle(key, {"total_tokens": True})
        with pytest.raises(BudgetExceeded):
            await b.reserve(21)
        await b.settle(key, {"total_tokens": 20})
        await b.settle(key, {"total_tokens": 1})
        await b.reserve(80)
        async with AsyncSession(engine) as db:
            report = await summary(db, h, settings)
            assert report["members"] == {str(m): 100}
            assert report["unconfirmed"] == 80
            assert (await summary(db, uuid4(), settings))["monthly"] == 0
        settings.rag_daily_tokens = 200
        with pytest.raises(BudgetExceeded):
            await Budget(engine, settings, uuid4(), uuid4()).reserve(21)
        await engine.dispose()

    asyncio.run(run())


def test_parallel_reservations_and_rls() -> None:
    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")

    async def run() -> None:
        engine = create_async_engine(url)
        settings = Settings(rag_daily_tokens=100, rag_monthly_tokens=100, rag_request_tokens=100)
        h = uuid4()
        b = Budget(engine, settings, h, uuid4())
        try:
            results = await asyncio.gather(
                *(b.reserve(60) for _ in range(4)), return_exceptions=True
            )
            assert sum(isinstance(r, BudgetExceeded) for r in results) == 3
            async with AsyncSession(engine) as db:
                await set_hospital_context(db, h)
                assert (await summary(db, h, settings))["daily"] == 60
                await set_hospital_context(db, uuid4())
                assert await db.scalar(select(Charge.id).where(Charge.hospital_id == h)) is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_guarded_chat_with_local_retrieval() -> None:
    """A malformed answer is billed, a verified one is cited, a blocked one never leaves."""
    import json
    from pathlib import Path

    import httpx

    from app.core.minilm import LOCAL_MODEL, REVISION
    from app.rag.schemas import ChatRequest
    from app.rag.service import RagService, RagServiceUnavailable
    from scripts.rag_eval.fixture import seed

    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url or not any(
        p.is_file()
        for p in (
            Path("/models/minilm/model.onnx"),
            Path(__file__).resolve().parents[2] / ".local-models/minilm/model.onnx",
        )
    ):
        pytest.skip("Requires disposable PostgreSQL and MiniLM")

    async def run() -> None:
        engine = create_async_engine(url)
        settings = Settings(
            app_env="test",
            openrouter_api_key="mock",
            rag_answer_mode="openrouter",
            openrouter_base_url="https://mock.invalid",
            embedding_model_name=LOCAL_MODEL,
            embedding_model_revision=REVISION,
            embedding_dimensions=384,
            rag_daily_tokens=20000,
            rag_monthly_tokens=300000,
            rag_request_tokens=8000,
        )
        service = RagService(settings)
        await service.generator.close()
        calls = 0
        passage = "General visiting hours are 4 PM to 6 PM."

        def provider(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            evidence = json.loads(json.loads(request.content)["messages"][1]["content"])["evidence"]
            assert len(evidence) == 1 and evidence[0]["text"] == passage
            content = (
                "invalid"
                if calls == 1
                else json.dumps(
                    {
                        "status": "answered",
                        "selections": [1],
                    }
                )
            )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"total_tokens": 503},
                },
            )

        try:
            async with (
                httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client,
                AsyncSession(engine) as db,
            ):
                service.generator._client = client
                h, m, k, _, ids = await seed(db, service, [passage])

                async def ask():
                    return await service.answer(
                        ChatRequest(
                            question="What are general visiting hours?", knowledge_base_ids=[k]
                        ),
                        session=db,
                        hospital_id=h,
                        membership_id=m,
                    )

                with pytest.raises(RagServiceUnavailable, match="generation_invalid_output"):
                    await ask()
                result = await ask()
                assert result.status == "answered" and passage in result.answer
                assert len(result.citations) == 1 and ids[result.citations[0].chunk_id] == 0
                settings.rag_daily_tokens = 0
                with pytest.raises(RagServiceUnavailable, match="generation_budget_exhausted"):
                    await ask()
                settings.rag_request_tokens = 1
                with pytest.raises(RagServiceUnavailable, match="request_token_limit"):
                    await ask()
                assert calls == 2
                assert (await summary(db, h, settings))["members"] == {str(m): 1006}
        finally:
            await service.close()
            await engine.dispose()

    asyncio.run(run())
