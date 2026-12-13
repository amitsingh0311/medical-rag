"""Orchestration for screened, authorized, evidence-grounded chat turns."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID, uuid4

from app.core.config import Settings
from app.documents.processing import DocumentProcessingError, OpenRouterEmbeddingAdapter
from app.rag.generation import (
    GenerationUnavailable,
    GroundedModelOutput,
    OpenRouterChatAdapter,
)
from app.rag.retrieval import (
    RetrievedChunk,
    authorized_knowledge_base_scope,
    resolve_citations,
    retrieve_authorized_chunks,
)
from app.rag.safety import QuestionClass, classify_question
from app.rag.schemas import ChatCitation, ChatMetadata, ChatRequest, ChatResponse, ChatSafety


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
    """One-turn RAG orchestration; chat history/cache are deliberately out of scope."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: QueryEmbedder | None = None,
        generator: AnswerGenerator | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder or OpenRouterEmbeddingAdapter(
            model_name=settings.embedding_model_name,
            revision=settings.embedding_model_revision,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            dimensions=settings.embedding_dimensions,
            batch_size=1,
            min_request_interval_seconds=settings.embedding_min_request_interval_seconds,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )
        self.generator = generator or OpenRouterChatAdapter(
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            model=settings.openrouter_chat_model,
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
        if (
            not self.settings.openrouter_api_key
            or not self.settings.openrouter_api_key.get_secret_value()
        ):
            raise RagServiceUnavailable("model_provider_not_configured")

        try:
            query_vectors = await asyncio.to_thread(
                self.embedder.embed, [request.question], input_type="query"
            )
        except DocumentProcessingError as exc:
            raise RagServiceUnavailable(exc.code) from None
        if len(query_vectors) != 1:
            raise RagServiceUnavailable("embedding_invalid_output")

        chunks = await retrieve_authorized_chunks(
            session,
            hospital_id=hospital_id,
            membership_id=membership_id,
            knowledge_base_ids=request.knowledge_base_ids,
            query_text=request.question,
            query_embedding=query_vectors[0],
            limit=self.settings.rag_top_k,
            candidate_limit=self.settings.rag_candidate_limit,
            rrf_k=self.settings.rag_rrf_k,
        )
        if not chunks or chunks[0].rrf_score < self.settings.rag_min_rrf_score:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="No sufficiently relevant approved evidence was found in the selected "
                "knowledge bases.",
                retrieved_count=len(chunks),
            )

        selected, evidence = self._build_context(chunks)
        if not selected:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="The available evidence could not be assembled within the context limit.",
                retrieved_count=len(chunks),
            )

        try:
            output = await self.generator.generate(
                question=request.question,
                locale=request.locale,
                evidence=evidence,
            )
        except GenerationUnavailable as exc:
            raise RagServiceUnavailable(exc.code) from None

        citations = resolve_citations(selected, output.citation_chunk_ids)
        if citations is None:
            return self._abstention(
                started=started,
                classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
                reason="The generated response did not contain verifiable citations.",
                retrieved_count=len(selected),
                model=self.generator.resolved_model,
            )
        return self._response(
            status="answered",
            answer=output.answer,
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
            limitations=output.limitations,
            classification=QuestionClass.KNOWLEDGE_LOOKUP.value,
            warnings=[
                "Learning response only; not clinically validated or a substitute for "
                "professional judgment."
            ],
            model=self.generator.resolved_model,
            retrieved_count=len(selected),
            started=started,
        )

    def _build_context(
        self, chunks: Sequence[RetrievedChunk]
    ) -> tuple[list[RetrievedChunk], list[dict[str, str]]]:
        selected: list[RetrievedChunk] = []
        evidence: list[dict[str, str]] = []
        remaining = self.settings.rag_context_max_chars
        for chunk in chunks:
            if remaining <= 0:
                break
            text = chunk.content[:remaining]
            if not text.strip():
                continue
            selected.append(chunk)
            evidence.append({"chunk_id": str(chunk.chunk_id), "text": text})
            remaining -= len(text)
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
                model=model,
                retrieved_count=retrieved_count,
                latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
            ),
        )

    async def close(self) -> None:
        """Release model adapter clients during application shutdown."""

        self.embedder.close()
        await self.generator.close()
