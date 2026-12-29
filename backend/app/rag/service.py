"""Orchestration for screened, authorized, evidence-grounded chat turns."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID, uuid4

from app.cache.rag_cache import RagCache
from app.core.config import Settings
from app.core.telemetry import current, stage
from app.documents.chunking import is_notice_line, token_cost
from app.documents.embeddings import LocalEncoder, create_embedder
from app.documents.processing import DocumentProcessingError
from app.rag.budget import Budget
from app.rag.generation import (
    GenerationUnavailable,
    GroundedModelOutput,
    OpenRouterChatAdapter,
)
from app.rag.grounding import answer_text, verify
from app.rag.local_qa import LocalQA
from app.rag.query import plan_search
from app.rag.rerank import LocalCrossEncoder, PassageScorer, rerank
from app.rag.retrieval import (
    RetrievedChunk,
    authorized_knowledge_base_scope,
    resolve_citations,
    retrieve_authorized_chunks,
)
from app.rag.safety import QuestionClass, blocked_reference, classify_question
from app.rag.schemas import (
    ChatCitation,
    ChatClaim,
    ChatMetadata,
    ChatRequest,
    ChatResponse,
    ChatSafety,
)


class RagServiceUnavailable(RuntimeError):
    """A dependency failed without exposing its raw response or input data."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class QueryEmbedder(Protocol):
    """Embedding adapter operations needed by chat retrieval."""

    def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]: ...

    def close(self) -> None: ...


class AnswerGenerator(Protocol):
    """Generation adapter operations needed by chat orchestration."""

    resolved_model: str

    async def generate(
        self, *, question: str, locale: str, evidence: list[dict[str, str]]
    ) -> GroundedModelOutput: ...

    async def close(self) -> None: ...


class RagService:
    """Run an independently authorized retrieval for each prepared question."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: QueryEmbedder | None = None,
        generator: AnswerGenerator | None = None,
        scorer: PassageScorer | None = None,
    ) -> None:
        self.cache: RagCache | None = None
        self.settings = settings
        self.scorer = scorer
        if scorer is None and settings.rag_reranker_dir.strip():
            self.scorer = LocalCrossEncoder(settings.rag_reranker_dir)
        self.embedder = embedder or create_embedder(settings)
        if generator is None and settings.rag_answer_mode == "local":
            generator = LocalQA()
        self.generator = generator or OpenRouterChatAdapter(
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            model=settings.openrouter_chat_model,
            max_tokens=settings.rag_generation_max_tokens,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )

    async def answer(
        self,
        request: ChatRequest,
        *,
        session,
        hospital_id: UUID,
        membership_id: UUID,
    ) -> ChatResponse:
        """Classify first, retrieve only authorized evidence, then validate citations."""

        started = time.perf_counter()
        decision = classify_question(request.question)
        if decision.classification != QuestionClass.KNOWLEDGE_LOOKUP:
            status = (
                "emergency" if decision.classification == QuestionClass.EMERGENCY else "abstained"
            )
            classification = decision.classification.value
            warning = (
                "Emergency requests bypass retrieval and external model calls."
                if status == "emergency"
                else "Patient-specific and unsupported requests are not sent to the model."
            )
            return self._response(
                status=status,
                answer=decision.response or "This request is outside the supported scope.",
                citations=[],
                limitations=[],
                classification=classification,
                warnings=[warning],
                model=None,
                retrieved_count=0,
                started=started,
            )

        if not await authorized_knowledge_base_scope(
            session,
            hospital_id=hospital_id,
            membership_id=membership_id,
            knowledge_base_ids=request.knowledge_base_ids,
        ):
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="The selected libraries are unavailable for this membership.",
                retrieved_count=0,
            )

        if self.settings.app_env not in {"development", "test"}:
            raise RagServiceUnavailable("development_provider_only")
        if not isinstance(self.generator, LocalQA) and (
            not self.settings.openrouter_api_key
            or not self.settings.openrouter_api_key.get_secret_value()
        ):
            raise RagServiceUnavailable("model_provider_not_configured")

        plan = plan_search(
            request.question,
            advanced=self.settings.rag_advanced_retrieval,
            candidate_limit=self.settings.rag_candidate_limit,
            top_k=self.settings.rag_top_k,
            keyword_weight=self.settings.rag_identifier_weight,
        )
        cache = self.cache
        scope = await cache.scope(session, hospital_id, membership_id, request) if cache else None
        vector = await cache.vector(scope) if cache and scope else None
        if vector is None:
            try:
                with stage("embedding", provider=not isinstance(self.embedder, LocalEncoder)):
                    query_vectors = await asyncio.to_thread(
                        self.embedder.embed, [plan.text], input_type="query"
                    )
            except DocumentProcessingError as exc:
                raise RagServiceUnavailable(exc.code) from None
            if len(query_vectors) != 1:
                raise RagServiceUnavailable("embedding_invalid_output")
            vector = query_vectors[0]
            if cache and scope and len(vector) == self.settings.embedding_dimensions:
                await cache.write("rag:embedding:" + scope, vector)

        with stage("retrieval"):
            chunks = await retrieve_authorized_chunks(
                session,
                hospital_id=hospital_id,
                membership_id=membership_id,
                knowledge_base_ids=request.knowledge_base_ids,
                query_text=plan.text,
                keyword_variants=plan.variants,
                keyword_weight=plan.keyword_weight,
                query_embedding=vector,
                embedding_model=self.settings.embedding_model_name,
                embedding_revision=self.settings.embedding_model_revision,
                limit=max(self.settings.rag_top_k, self.settings.rag_rerank_candidates)
                if self.scorer is not None
                else self.settings.rag_top_k,
                candidate_limit=plan.candidates,
                rrf_k=self.settings.rag_rrf_k,
            )
        trace = current.get()
        if trace is not None:
            trace.chunks = len(chunks)
        # Older indexes may predate screening. Do not route unsafe hits to any scorer.
        if any(
            blocked_reference(value)
            for hit in chunks
            for value in (hit.content, hit.parent_content, hit.document_title, hit.section_title)
            if value
        ):
            return self._abstention(
                started=started,
                classification=QuestionClass.UNSUPPORTED.value,
                reason="The selected sources did not pass the content safety checks.",
                retrieved_count=len(chunks),
            )
        relevant = await self._rank(plan.text, chunks)
        if not relevant:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="No sufficiently relevant approved evidence was found in the selected "
                "knowledge bases.",
                retrieved_count=len(chunks),
            )

        with stage("context"):
            selected, evidence = self._build_context(relevant)
        if not selected:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="The available evidence could not be assembled within the context limit.",
                retrieved_count=len(chunks),
            )

        key = cache.answer_key(scope, evidence) if cache and scope else None
        cached = await cache.restore(key, evidence) if cache and key else None
        if cached:
            output, model = cached
        else:
            try:
                with stage(
                    "generation",
                    provider=not isinstance(self.generator, (OpenRouterChatAdapter, LocalQA)),
                ):
                    if isinstance(self.generator, OpenRouterChatAdapter):
                        output = await self.generator.generate(
                            budget=Budget(session.bind, self.settings, hospital_id, membership_id),
                            question=request.question,
                            locale=request.locale,
                            evidence=evidence,
                        )
                    else:
                        output = await self.generator.generate(
                            question=request.question,
                            locale=request.locale,
                            evidence=evidence,
                        )
            except GenerationUnavailable as exc:
                raise RagServiceUnavailable(exc.code) from None
            model = self.generator.resolved_model

        with stage("verification"):
            reason = verify(output, evidence, question=request.question)
        if reason is not None:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason=reason,
                retrieved_count=len(selected),
                model=model,
            )
        ids = list(dict.fromkeys(c.chunk_id for c in output.claims))
        citations = resolve_citations(selected, ids)
        if citations is None:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="The generated response did not contain verifiable citations.",
                retrieved_count=len(selected),
                model=model,
            )
        if cached and trace is not None:
            trace.saved["answer"] = trace.candidate_usage.get("answer", {})
        if cache and key and not cached:
            await cache.remember(key, evidence, output, model)
        return self._response(
            status="answered",
            cache_hit=cached is not None,
            answer=answer_text(output.claims),
            claims=output.claims,
            citations=[
                ChatCitation(
                    chunk_id=citation.chunk_id,
                    document_id=citation.document_id,
                    document_title=citation.document_title,
                    version_number=citation.version_number,
                    page_number=citation.page_number,
                    section_title=citation.section_title,
                )
                for citation in citations
            ],
            limitations=[],
            classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
            warnings=[
                "Learning response only; not clinically validated or a substitute for "
                "professional judgment."
            ],
            model=model,
            retrieved_count=len(selected),
            started=started,
        )

    async def _rank(self, question: str, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        relevant = self._relevant_chunks(chunks)
        if self.scorer is None or not relevant:
            return relevant
        try:
            with stage("reranking"):
                return await rerank(
                    self.scorer,
                    question,
                    relevant,
                    self.settings.rag_rerank_timeout_seconds,
                    self.settings.rag_rerank_min_score,
                )
        except Exception:
            if (trace := current.get()) is not None:
                trace.fallback = True
            # Do not log provider errors or request data. Restore the original shortlist.
            logging.getLogger(__name__).warning("rag_reranker_fallback")
            return self._fallback(chunks)

    def _fallback(self, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        return self._relevant_chunks(chunks[: self.settings.rag_top_k])

    def _cosine_floor(self, hit: RetrievedChunk) -> float:
        if (
            self.settings.rag_notice_floor is not None
            and isinstance(self.generator, LocalQA)
            and isinstance(self.embedder, LocalEncoder)
            and is_notice_line(hit.content, hit.parent_content, hit.section_title)
        ):
            return self.settings.rag_notice_floor
        return self.settings.rag_min_cosine_similarity

    def _relevant_chunks(self, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        return [
            hit
            for hit in chunks
            if hit.rrf_score >= self.settings.rag_min_rrf_score
            and self._cosine_floor(hit) <= hit.cosine_similarity <= 1.000001
        ]

    def _build_context(
        self, chunks: Sequence[RetrievedChunk]
    ) -> tuple[list[RetrievedChunk], list[dict[str, str]]]:
        selected: list[RetrievedChunk] = []
        evidence: list[dict[str, str]] = []
        remaining = self.settings.rag_context_max_chars
        tokens = self.settings.rag_context_max_tokens
        seen: set[tuple[UUID, str]] = set()
        for chunk in chunks:
            if remaining <= 0 or tokens <= 0 or len(selected) >= self.settings.rag_top_k:
                break
            parent = chunk.parent_content
            if parent and (chunk.document_version_id, " ".join(parent.split())) in seen:
                continue
            if (
                parent
                and (len(parent) > remaining or token_cost(parent) > tokens)
                and is_notice_line(chunk.content, parent, chunk.section_title)
            ):
                continue
            text = (
                parent
                if parent and len(parent) <= remaining and token_cost(parent) <= tokens
                else chunk.content
            )
            cost = token_cost(text)
            if cost > tokens:
                continue
            key = (chunk.document_version_id, " ".join(text.split()))
            if key in seen:
                continue
            if len(text) > remaining or not text.strip():
                continue
            seen.add(key)
            selected.append(chunk)
            evidence.append({"chunk_id": str(chunk.chunk_id), "text": text})
            remaining -= len(text)
            tokens -= cost
        return selected, evidence

    def _abstention(
        self,
        *,
        started: float,
        classification: str,
        reason: str,
        retrieved_count: int,
        model: str | None = None,
    ) -> ChatResponse:
        return self._response(
            status="abstained",
            answer="I could not find enough approved evidence to answer that question.",
            citations=[],
            limitations=[reason],
            classification=classification,
            warnings=["No unsupported answer was generated."],
            model=model,
            retrieved_count=retrieved_count,
            started=started,
        )

    @staticmethod
    def _response(
        *,
        status: str,
        answer: str,
        cache_hit: bool = False,
        claims: list[ChatClaim] | None = None,
        citations: list[ChatCitation],
        limitations: list[str],
        classification: str,
        warnings: list[str],
        model: str | None,
        retrieved_count: int,
        started: float,
    ) -> ChatResponse:
        return ChatResponse(
            message_id=uuid4(),
            claims=claims or [],
            status=status,
            answer=answer,
            citations=citations,
            limitations=limitations,
            safety=ChatSafety(
                classification=classification,
                warnings=warnings,
                requires_professional_review=True,
            ),
            metadata=ChatMetadata(
                cache_hit=cache_hit,
                model=model,
                retrieved_count=retrieved_count,
                latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
            ),
        )

    async def close(self) -> None:
        """Release model adapter clients during application shutdown."""

        self.embedder.close()
        await self.generator.close()
