"""Exercise real local QA with no key or network calls."""

import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.minilm import LOCAL_MODEL, REVISION
from app.rag.local_qa import ROOT, LocalQA
from app.rag.schemas import ChatRequest
from app.rag.service import RagService
from scripts.rag_eval.fixture import seed


def test_local_unsupported_shapes() -> None:
    for q, locale in [("When and where?", "en"), ("Where?", "fr"), ("Is this advised?", "en")]:
        result = asyncio.run(LocalQA().generate(question=q, locale=locale, evidence=[]))
        assert result.status == "abstained" and not result.claims


def test_local_qa_postgres() -> None:
    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url or not (ROOT / "model.onnx").is_file():
        pytest.skip("Requires disposable PostgreSQL and local QA model")

    async def run() -> None:
        service = RagService(
            Settings(
                app_env="test",
                rag_answer_mode="local",
                embedding_model_name=LOCAL_MODEL,
                embedding_model_revision=REVISION,
                embedding_dimensions=384,
                openrouter_api_key=None,
            )
        )
        engine = create_async_engine(url)
        source = "General visiting hours are 4 PM to 6 PM."
        try:
            async with AsyncSession(engine) as db:
                h, m, k, denied, ids = await seed(db, service, [source])
                for question, library, expected in [
                    ("What are general visiting hours?", k, "answered"),
                    ("How much does a general visiting hours pass cost?", k, "abstained"),
                    ("Where is the restricted archive?", denied, "abstained"),
                ]:
                    result = await service.answer(
                        ChatRequest(question=question, knowledge_base_ids=[library]),
                        session=db,
                        hospital_id=h,
                        membership_id=m,
                    )
                    assert result.status == expected
                    if expected == "answered":
                        assert result.answer == source and len(result.citations) == 1
                        assert ids[result.citations[0].chunk_id] == 0
                    else:
                        assert not result.citations and "Z999" not in result.answer
        finally:
            await service.close()
            await engine.dispose()

    asyncio.run(run())


def test_local_visitor_notice() -> None:
    from pathlib import Path

    from app.documents.chunking import structured_chunks
    from app.documents.processing import extract_document

    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    path = Path(__file__).resolve().parents[2] / "docs/synthetic-visitor-policy.txt"
    if not url or not (ROOT / "model.onnx").is_file() or not path.is_file():
        pytest.skip("Requires isolated PostgreSQL, visitor policy and local models")

    async def run() -> None:
        service = RagService(
            Settings(
                app_env="test",
                rag_answer_mode="local",
                rag_notice_floor=0.35,
                embedding_model_name=LOCAL_MODEL,
                embedding_model_revision=REVISION,
                embedding_dimensions=384,
                openrouter_api_key=None,
            )
        )
        engine = create_async_engine(url)
        chunks = structured_chunks(extract_document(path.read_bytes(), path.name), topic_lines=True)
        assert len(chunks) == 4
        try:
            async with AsyncSession(engine) as db:
                h, m, k, _, ids = await seed(
                    db,
                    service,
                    [c.content for c in chunks],
                    parents=[c.parent_content for c in chunks],
                )
                for question, expected in [
                    ("What are general visiting hours?", "4 PM to 6 PM"),
                    ("Where is the cafeteria?", "third floor"),
                    ("How many visitors may enter at a time?", "two visitors"),
                    ("When is the pharmacy open?", "around the clock"),
                    ("What are the parking fees?", None),
                    ("How much does a general visiting hours pass cost?", None),
                    ("What is the cafeteria menu?", None),
                    ("Where is the restricted archive?", None),
                ]:
                    result = await service.answer(
                        ChatRequest(question=question, knowledge_base_ids=[k]),
                        session=db,
                        hospital_id=h,
                        membership_id=m,
                    )
                    if expected:
                        assert result.status == "answered" and expected in result.answer, question
                        assert len(result.citations) == 1
                        assert result.answer in chunks[ids[result.citations[0].chunk_id]].content
                    else:
                        assert result.status == "abstained" and not result.citations, question
        finally:
            await service.close()
            await engine.dispose()

    asyncio.run(run())
