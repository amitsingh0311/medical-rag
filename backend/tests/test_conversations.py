"""Real service, database scope and history retention regression tests."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api.v1.chat import (
    HistorySearch,
    ask_question,
    delete_conversation,
    list_conversations,
    preview_source,
    read_conversation,
    search_conversations,
)
from app.auth.dependencies import set_actor_context, set_hospital_context
from app.auth.models import HospitalMembership
from app.core.config import Settings
from app.documents.models import DocumentVersion, KnowledgeBaseGrant
from app.rag.conversations import Conversation, History, Turn, contextualize
from app.rag.schemas import ChatRequest
from app.rag.service import RagService
from scripts.rag_eval.__main__ import FirstPassage, WordVectors
from scripts.rag_eval.fixture import seed


def test_context_is_bounded_and_new_topics_reset() -> None:
    now = datetime.now(UTC)
    questions = ["First topic?", "New topic?", "And adults?", "What about children?"]
    history = History(
        id=uuid4(),
        updated_at=now,
        expires_at=now,
        count=4,
        knowledge_base_ids=[],
        turns=[Turn(message_id=uuid4(), question=q, claims=[], citations=[]) for q in questions],
    )
    assert contextualize("Which document mentions that?", history) == (
        "New topic? What about children? Which document mentions that?"
    )
    assert contextualize("Where is the library?", history) == "Where is the library?"


def test_postgres_history() -> None:
    url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Needs isolated PostgreSQL")

    async def exercise() -> None:
        engine = create_async_engine(url, hide_parameters=True)
        settings = Settings(
            app_env="test",
            openrouter_api_key=SecretStr("offline"),
            rag_reranker_dir="",
            embedding_model_name="word-test",
            rag_min_cosine_similarity=0.1,
        )

        class Recorder(WordVectors):
            questions: list[str] = []

            def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
                if input_type == "query":
                    self.questions.extend(texts)
                return super().embed(texts, input_type=input_type)

        embedder = Recorder()
        service = RagService(settings, embedder=embedder, generator=FirstPassage())
        request = Request(
            {
                "type": "http",
                "app": SimpleNamespace(
                    state=SimpleNamespace(rag_service=service, settings=settings)
                ),
            }
        )
        try:
            async with engine.connect() as conn:
                outer = await conn.begin()
                async with AsyncSession(
                    bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
                ) as db:
                    hospital, mid, kb, denied, _ = await seed(db, service)
                    member = await db.get(HospitalMembership, mid)
                    assert member
                    actor = member.user_id
                    first = ChatRequest(question="REF00 room", knowledge_base_ids=[kb])
                    result = await ask_question(first, request, membership=member, db=db)
                    assert result.status == "answered" and result.conversation_id is None
                    assert not await list_conversations(Response(), membership=member, db=db)
                    first.save_history = True
                    result = await ask_question(first, request, membership=member, db=db)
                    key = result.conversation_id
                    assert key
                    path = select(Conversation.id).where(Conversation.id == key)
                    assert await db.scalar(path) == key
                    await set_actor_context(db, uuid4())
                    assert await db.scalar(path) is None
                    await set_actor_context(db, actor)
                    await set_hospital_context(db, uuid4())
                    assert await db.scalar(path) is None
                    await set_hospital_context(db, hospital)
                    follow = ChatRequest(
                        conversation_id=key,
                        question="What about the room?",
                        knowledge_base_ids=[kb],
                    )
                    await ask_question(follow, request, membership=member, db=db)
                    assert embedder.questions == [
                        "REF00 room",
                        "REF00 room",
                        "REF00 room What about the room?",
                    ]
                    saved = await read_conversation(key, Response(), membership=member, db=db)
                    assert saved.count == 2 and saved.turns[0].claims == result.claims
                    search = HistorySearch(query="ReF00")
                    matches = await search_conversations(search, membership=member, db=db)
                    assert [m.id for m in matches] == [key]
                    assert not await search_conversations(
                        HistorySearch(query="missing"), membership=member, db=db
                    )
                    chunk = result.citations[0].chunk_id
                    preview = await preview_source(chunk, membership=member, db=db)
                    assert result.claims[0].quote in preview.text
                    row = await db.get(Conversation, key)
                    assert row and result.answer not in str(row.turns)
                    blocked = follow.model_copy(update={"question": "MRN 12345"})
                    assert (
                        await ask_question(blocked, request, membership=member, db=db)
                    ).status == "abstained"
                    assert len(row.turns) == 2
                    with pytest.raises(HTTPException) as err:
                        await ask_question(
                            follow.model_copy(update={"knowledge_base_ids": [denied]}),
                            request,
                            membership=member,
                            db=db,
                        )
                    assert err.value.status_code == 404
                    version = await db.scalar(
                        select(DocumentVersion).where(
                            DocumentVersion.document_id == result.citations[0].document_id
                        )
                    )
                    assert version
                    version.expires_at = datetime.now(UTC) - timedelta(hours=1)
                    with pytest.raises(HTTPException):
                        await read_conversation(key, Response(), membership=member, db=db)
                    with pytest.raises(HTTPException):
                        await preview_source(chunk, membership=member, db=db)
                    version.expires_at = None
                    await db.execute(
                        delete(KnowledgeBaseGrant).where(KnowledgeBaseGrant.membership_id == mid)
                    )
                    with pytest.raises(HTTPException):
                        await ask_question(follow, request, membership=member, db=db)
                    assert not await search_conversations(search, membership=member, db=db)
                    with pytest.raises(HTTPException) as missing:
                        await preview_source(chunk, membership=member, db=db)
                    assert missing.value.status_code == 404
                    assert len(embedder.questions) == 3
                    await delete_conversation(key, membership=member, db=db)
                    assert await db.scalar(path) is None
                    expired = Conversation(
                        hospital_id=hospital,
                        membership_id=mid,
                        libraries=[],
                        turns=[],
                        updated_at=datetime.now(UTC),
                        expires_at=datetime.now(UTC) - timedelta(hours=1),
                    )
                    db.add(expired)
                    await db.flush()
                    assert not await list_conversations(Response(), membership=member, db=db)
                    assert (
                        await db.scalar(
                            select(Conversation.id).where(Conversation.id == expired.id)
                        )
                        is None
                    )
                await outer.rollback()
        finally:
            await service.close()
            await engine.dispose()

    asyncio.run(exercise())
