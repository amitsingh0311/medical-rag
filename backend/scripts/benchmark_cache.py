"""Isolated two-worker Redis experiment using synthetic questions and local adapters."""

import argparse
import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.cache.rag_cache import RagCache
from app.cache.redis_client import create_redis_client
from app.core.config import Settings
from app.core.telemetry import distribution
from app.rag.generation import GroundedModelOutput
from app.rag.schemas import ChatRequest
from app.rag.service import RagService
from scripts.rag_eval.__main__ import FirstPassage, WordVectors
from scripts.rag_eval.fixture import seed
from scripts.redis_health import snapshot


async def measure(db: AsyncSession, redis_url: str, delay_ms: int) -> dict[str, Any]:
    questions = [f"REF{i:02} room" for i in range(5)]
    settings = Settings(
        app_env="test",
        redis_url=SecretStr(redis_url),
        openrouter_api_key=SecretStr("offline"),
        embedding_model_name="binary-words",
        embedding_dimensions=len(WordVectors.vocab) + 1,
        rag_min_cosine_similarity=0.1,
        rag_reranker_dir="",
        rag_cache_questions=questions,
        rag_cache_shared_secret=SecretStr(secrets.token_hex(32)),
    )
    redis = create_redis_client(settings)
    calls = [0, 0]

    class Embeddings(WordVectors):
        def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
            if input_type == "query":
                calls[0] += 1
                if delay_ms:
                    time.sleep(delay_ms / 1000)
            return super().embed(texts, input_type=input_type)

    class Generator(FirstPassage):
        async def generate(
            self, *, question: str, locale: str, evidence: list[dict[str, str]]
        ) -> GroundedModelOutput:
            calls[1] += 1
            if delay_ms:
                await asyncio.sleep(delay_ms / 1000)
            return await super().generate(question=question, locale=locale, evidence=evidence)

    services = [
        RagService(settings, embedder=Embeddings(), generator=Generator()) for _ in range(2)
    ]
    try:
        hospital, member, kb, _, _ = await seed(db, services[0])
        before = await snapshot(redis)
        baseline = {}
        results = {}
        for mode in ("disabled", "process_local", "shared"):
            for service in services:
                config = (
                    settings.model_copy(update={"rag_cache_shared_secret": None})
                    if mode == "process_local"
                    else settings
                )
                service.cache = None if mode == "disabled" else RagCache(redis, config)
            calls[:] = [0, 0]
            latencies = []
            warm = []
            cold = []
            for i in range(50):
                q = questions[i % len(questions)]
                start = time.perf_counter()
                response = await services[i % 2].answer(
                    ChatRequest(question=q, knowledge_base_ids=[kb]),
                    session=db,
                    hospital_id=hospital,
                    membership_id=member,
                )
                ms = (time.perf_counter() - start) * 1000
                latencies.append(ms)
                (warm if response.metadata.cache_hit else cold).append(ms)
                value = (response.claims, response.citations)
                if (
                    response.status != "answered"
                    or not response.citations
                    or baseline.setdefault(q, value) != value
                ):
                    raise RuntimeError("Output mismatch; discard measurements")
            expected = {"disabled": 50, "process_local": 10, "shared": 5}[mode]
            if calls != [expected, expected] or len(cold) != expected:
                raise RuntimeError("Unexpected cache behavior")
            results[mode] = dict(
                embedding_calls=calls[0],
                generation_calls=calls[1],
                all=distribution(latencies),
                hits=distribution(warm),
                misses=distribution(cold),
            )
        after = await snapshot(redis)
        return dict(
            simulated_delay_ms_per_adapter=delay_ms,
            runs=results,
            redis_used_bytes_delta=after["used_bytes"] - before["used_bytes"],
            redis_evictions_delta=after["evictions"] - before["evictions"],
        )
    finally:
        for service in services:
            await service.close()
        await redis.aclose()


async def main() -> list[dict[str, Any]]:
    url = os.environ.get("MEDICAL_RAG_TEST_DATABASE_URL")
    redis_url = os.environ.get("MEDICAL_RAG_TEST_REDIS_URL")
    if not url or not redis_url or Settings().app_env not in {"development", "test"}:
        raise RuntimeError("Requires isolated test Redis and PostgreSQL in development/test")
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as db:
            if await db.scalar(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
            ):
                raise RuntimeError("Use the restricted runtime role")
            results = []
            for delay in (0, 25):
                results.append(await measure(db, redis_url, delay))
                await db.rollback()
            return results
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(asyncio.run(main()), indent=2) + "\n", encoding="utf8")
