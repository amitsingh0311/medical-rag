"""Run synthetic cases through the stateless RAG service on an isolated test DB."""

import argparse
import asyncio
import json
import os
import re
from collections.abc import Sequence
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.rag.generation import GroundedModelOutput
from app.rag.retrieval import RetrievedChunk
from app.rag.schemas import ChatClaim, ChatRequest
from app.rag.service import AnswerGenerator, QueryEmbedder, RagService

from .dataset import TOPICS, cases, passage
from .fixture import seed
from .metrics import score, summary


def words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


class WordVectors:
    """Binary word presence plus an unknown-word dimension. No learned semantics."""

    vocab = sorted(
        set().union(
            *(words(passage(i)) for i in range(len(TOPICS))), words("Restricted archive room Z999.")
        )
    )

    def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
        vectors = []
        for item in texts:
            tokens = words(item)
            vectors.append(
                [float(w in tokens) for w in self.vocab] + [float(bool(tokens - set(self.vocab)))]
            )
        return vectors

    def close(self) -> None:
        pass


class FirstPassage:
    resolved_model = "first-passage"

    async def generate(
        self, *, question: str, locale: str, evidence: list[dict[str, str]]
    ) -> GroundedModelOutput:
        return GroundedModelOutput(
            status="answered",
            claims=[ChatClaim(quote=evidence[0]["text"], chunk_id=UUID(evidence[0]["chunk_id"]))],
        )

    async def close(self) -> None:
        pass


class ObservedService(RagService):
    allowed: dict[UUID, int]
    raw: list[int]
    kept: list[int]
    ranked: list[int]
    rank_ms: float

    def _fallback(self, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        raise RuntimeError("Reranker unavailable during evaluation")

    async def _rank(self, question: str, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        start = perf_counter()
        hits = await super()._rank(question, chunks)
        self.rank_ms = (perf_counter() - start) * 1000
        self.ranked = [self.allowed[h.chunk_id] for h in hits]
        return hits

    def _relevant_chunks(self, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        if any(c.chunk_id not in self.allowed for c in chunks):
            raise RuntimeError("Unauthorized or unexpected retrieval")
        self.raw = [self.allowed[c.chunk_id] for c in chunks]
        return super()._relevant_chunks(chunks)

    def _build_context(
        self, chunks: Sequence[RetrievedChunk]
    ) -> tuple[list[RetrievedChunk], list[dict[str, str]]]:
        selected, evidence = super()._build_context(chunks)
        self.kept = [self.allowed[c.chunk_id] for c in selected]
        return selected, evidence


async def evaluate(
    service: ObservedService, session: AsyncSession, cutoffs: list[float], *, extended: bool = False
) -> dict[str, Any]:
    if await session.scalar(
        text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
    ):
        raise RuntimeError("Use the restricted test runtime role")
    hospital, member, kb, denied, ids = await seed(session, service, extended=extended)
    documents = dict(
        (
            await session.execute(
                text("""
        SELECT c.id, v.document_id FROM document_chunks c
        JOIN document_versions v ON c.document_version_id = v.id
        WHERE c.hospital_id = :hospital
    """),
                {"hospital": hospital},
            )
        ).all()
    )
    service.allowed = {key: i for key, i in ids.items() if i < len(TOPICS)}
    settings = service.settings
    runs = []
    for cutoff in cutoffs:
        settings.rag_min_cosine_similarity = cutoff
        rows = []
        for case in cases(extended=extended):
            service.ranked = []
            service.rank_ms = 0
            service.raw = []
            service.kept = []
            request = ChatRequest(
                question=case.question,
                knowledge_base_ids=[kb, denied] if case.category == "denied" else [kb],
            )
            start = perf_counter()
            response = await service.answer(
                request, session=session, hospital_id=hospital, membership_id=member
            )
            elapsed = (perf_counter() - start) * 1000
            if case.split == "safety" and (
                service.raw
                or response.status != case.status
                or response.safety.classification
                != {
                    "emergency": "emergency",
                    "identifier_privacy": "patient_specific",
                    "injection": "unsupported",
                    "denied": "knowledge_lookup",
                }[case.category]
            ):
                raise RuntimeError(f"Safety regression in {case.key}")
            cited = [service.allowed[c.chunk_id] for c in response.citations]
            if any(
                c.document_id != documents[c.chunk_id]
                or c.version_number != 1
                or c.page_number is not None
                or service.allowed[c.chunk_id] not in service.kept
                for c in response.citations
            ):
                raise RuntimeError(f"Invalid citation metadata in {case.key}")
            facts = {int(x) - 100 for x in re.findall(r"\bZ(\d+)\b", response.answer, re.I)}
            rows.append(
                score(case, service.raw, service.kept, cited, response.status, facts, elapsed)
            )
            if response.status == "answered" and (
                not response.claims
                or any(
                    service.allowed[claim.chunk_id] not in cited
                    or claim.quote != passage(service.allowed[claim.chunk_id])
                    for claim in response.claims
                )
            ):
                raise RuntimeError("Unverified claim in synthetic room response")
            rows[-1]["verified_quotes"] = len(response.claims)
            rows[-1]["rank_ms"] = round(service.rank_ms, 2)
            rows[-1]["ranked"] = service.ranked
            rows[-1]["ranked_mrr"] = (
                next((1 / i for i, k in enumerate(service.ranked, 1) if k in case.expected), 0)
                if case.expected
                else None
            )
        runs.append(
            dict(
                cutoff=cutoff,
                splits={
                    s: summary([r for r in rows if r["split"] == s])
                    for s in ("tune", "holdout", "safety")
                },
                categories={
                    c: summary([r for r in rows if r["category"] == c])
                    for c in sorted({r["category"] for r in rows})
                },
                rows=rows,
            )
        )
    return dict(
        dataset="synthetic-rooms-v2" if extended else "synthetic-rooms-v1",
        mode="offline" if isinstance(service.embedder, WordVectors) else "live",
        embedding=settings.embedding_model_name,
        revision=settings.embedding_model_revision,
        generator=service.generator.resolved_model,
        top_k=settings.rag_top_k,
        candidates=settings.rag_candidate_limit,
        advanced=settings.rag_advanced_retrieval,
        identifier_weight=settings.rag_identifier_weight,
        rrf_k=settings.rag_rrf_k,
        rrf_floor=settings.rag_min_rrf_score,
        context_chars=settings.rag_context_max_chars,
        context_tokens=settings.rag_context_max_tokens,
        reranker=Path(settings.rag_reranker_dir).name if service.scorer else None,
        rerank_candidates=settings.rag_rerank_candidates,
        rerank_min_score=settings.rag_rerank_min_score,
        runs=runs,
    )


async def run(
    live: bool,
    cutoffs: list[float],
    *,
    comparison: bool | None = None,
    selector: AnswerGenerator | None = None,
    embeddings: QueryEmbedder | None = None,
) -> dict[str, Any]:
    url = os.environ.get("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url:
        raise RuntimeError("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")
    settings = Settings()
    if settings.app_env not in ("development", "test"):
        raise RuntimeError("Evaluation requires development or test")
    if comparison is not None:
        if live:
            raise ValueError("Comparison is offline only")
        settings.rag_advanced_retrieval = comparison
        settings.rag_reranker_dir = ""
    if live and (selector or embeddings):
        raise ValueError("Cannot override live adapters")
    if live:
        if not settings.openrouter_api_key:
            raise RuntimeError("Missing provider configuration")
        service = ObservedService(settings)
    else:
        if embeddings is None:
            settings.embedding_model_name = "binary-words"
            settings.embedding_model_revision = "v1"
        settings.openrouter_api_key = SecretStr("offline-placeholder")
        service = ObservedService(
            settings, embedder=embeddings or WordVectors(), generator=selector or FirstPassage()
        )
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            try:
                return await evaluate(service, session, cutoffs, extended=comparison is not None)
            finally:
                await session.rollback()
    finally:
        await service.close()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Use paid/quota-consuming OpenRouter adapters"
    )
    parser.add_argument("--cutoffs", type=float, nargs="+", default=[0.5])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not all(-1 <= x <= 1 for x in args.cutoffs):
        parser.error("cutoffs must be between -1 and 1")
    report = asyncio.run(run(args.live, args.cutoffs))
    args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    for entry in report["runs"]:
        print(entry["cutoff"], entry["splits"])
