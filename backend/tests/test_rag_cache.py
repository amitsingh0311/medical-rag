"""Real Redis and pgvector checks. Only synthetic fixtures in disposable services."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.cache.rag_cache import RagCache
from app.cache.redis_client import create_redis_client
from app.core.config import Settings
from app.documents.models import DocumentVersion, KnowledgeBaseGrant
from app.rag.schemas import ChatRequest
from app.rag.service import RagService
from app.rag.usage import log_usage
from scripts.rag_eval.__main__ import FirstPassage, WordVectors
from scripts.rag_eval.fixture import seed


def test_usage_only_logs_numeric_fields(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        log_usage(
            {
                "usage": {
                    "prompt_tokens": 18,
                    "total_tokens": 23,
                    "cost": 0.01,
                    "completion_tokens": "private",
                },
                "prompt": "private",
            },
            "generation",
        )
    assert "cost=0.01" in caplog.text and "total_tokens=23" in caplog.text
    assert "private" not in caplog.text


def test_real_cache() -> None:
    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    redis_url = os.getenv("MEDICAL_RAG_TEST_REDIS_URL")
    if not url or not redis_url:
        pytest.skip("Needs disposable Redis and PostgreSQL")

    async def exercise() -> None:
        question = "REF00 room"
        settings = Settings(
            app_env="test",
            openrouter_api_key=SecretStr("offline"),
            rag_reranker_dir="",
            redis_url=SecretStr(redis_url),
            rag_cache_shared_secret=SecretStr("synthetic-test-cache-secret-only-123"),
            rag_cache_questions=[question],
            rag_min_cosine_similarity=0.1,
            embedding_model_name="binary-words",
            embedding_dimensions=len(WordVectors.vocab) + 1,
        )
        redis = create_redis_client(settings)
        engine = create_async_engine(url, hide_parameters=True)
        embed = Mock(wraps=WordVectors())
        generator = FirstPassage()
        generate = AsyncMock(wraps=generator.generate)
        service = RagService(settings, embedder=embed, generator=generator)
        service.cache = RagCache(redis, settings)
        try:
            async with AsyncSession(engine) as db:
                hospital, mid, kb, _, _ = await seed(db, service)
                embed.reset_mock()
                generator.generate = generate
                body = ChatRequest(question=question, knowledge_base_ids=[kb])
                args = dict(session=db, hospital_id=hospital, membership_id=mid)
                first = await service.answer(body, **args)
                assert not first.metadata.cache_hit
                # A separate worker shares only the dedicated deployment secret.
                first_scope = await service.cache.scope(db, hospital, mid, body)
                service.cache = RagCache(redis, settings)
                assert await service.cache.scope(db, hospital, mid, body) == first_scope
                different = settings.model_copy(
                    update={"rag_cache_shared_secret": SecretStr("z" * 40)}
                )
                assert (
                    await RagCache(redis, different).scope(db, hospital, mid, body) != first_scope
                )
                for _ in range(9):
                    again = await service.answer(body, **args)
                    assert again.metadata.cache_hit and again.citations == first.citations
                    assert again.message_id != first.message_id
                assert first.status == again.status == "answered" and first.claims == again.claims
                assert embed.embed.call_count == generate.await_count == 1
                scope = await service.cache.scope(db, hospital, mid, body)
                key = "rag:embedding:" + str(scope)
                assert 0 < await redis.ttl(key) <= settings.rag_cache_ttl_seconds
                await redis.set(key, "corrupt", ex=10)
                assert (await service.answer(body, **args)).status == "answered"
                assert embed.embed.call_count == 2 and generate.await_count == 1
                version = await db.scalar(
                    select(DocumentVersion).where(
                        DocumentVersion.document_id == first.citations[0].document_id
                    )
                )
                assert version
                version.expires_at = datetime.now(UTC) - timedelta(hours=1)
                await db.flush()
                expired = await service.answer(body, **args)
                assert expired.status == "abstained" and not expired.claims
                assert not expired.metadata.cache_hit
                version.expires_at = None
                await db.flush()
                assert (await service.answer(body, **args)).metadata.cache_hit
                await db.execute(
                    delete(KnowledgeBaseGrant).where(KnowledgeBaseGrant.membership_id == mid)
                )
                assert (await service.answer(body, **args)).status == "abstained"
                assert embed.embed.call_count == 2 and generate.await_count == 1
                await db.rollback()
        finally:
            await service.close()
            await redis.aclose()
            await engine.dispose()

    asyncio.run(exercise())


def test_similarity_alone_can_reuse_wrong_answer() -> None:
    from scripts.rag_eval.semantic import evaluate_reuse

    rows = evaluate_reuse()
    assert all(row["queries"] == 60 and row["hits"] >= row["wrong"] for row in rows)
    assert rows[0]["wrong"] > 0


def test_cache_secret_policy() -> None:
    from pydantic import ValidationError

    for key in ["short", "x" * 40]:
        with pytest.raises(ValidationError):
            Settings(auth_token_secret="x" * 40, rag_cache_shared_secret=key)
    assert "y" * 40 not in repr(Settings(rag_cache_shared_secret="y" * 40))


def test_saved_cost_uses_signed_original_usage() -> None:
    from uuid import uuid4

    from app.core.telemetry import Monitor, Trace, current

    async def run() -> None:
        redis = AsyncMock()
        settings = Settings(rag_cache_shared_secret=SecretStr("z" * 40), embedding_dimensions=2)
        cold = Trace(chat=True)
        token = current.set(cold)
        try:
            log_usage({"usage": {"total_tokens": 17, "cost": 0.00032}}, "embedding")
            await RagCache(redis, settings).write("rag:embedding:test", [1.0, 0.0])
            redis.get.return_value = redis.set.await_args.args[1]
            warm = Trace(chat=True)
            current.set(warm)
            assert await RagCache(redis, settings).vector("test") == [1.0, 0.0]
            monitor = Monitor()
            hospital = uuid4()
            monitor.record(hospital, warm)
            assert monitor.summary(hospital)["savings"] == dict(
                calls=1, cost_reports=1, token_reports=1, cost=0.00032, tokens=17
            )
            assert monitor.summary(hospital)["cost"] is None
        finally:
            current.reset(token)

    asyncio.run(run())
