"""PostgreSQL integration coverage for hybrid retrieval and grant filters."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.auth.dependencies import set_actor_context, set_hospital_context
from app.rag.retrieval import retrieve_authorized_chunks


def test_postgres_hybrid_retrieval_returns_only_granted_approved_chunks() -> None:
    database_url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")

    async def verify_hybrid_retrieval() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        hospital_id, user_id, membership_id = uuid4(), uuid4(), uuid4()
        granted_kb, ungranted_kb = uuid4(), uuid4()
        granted_doc, denied_doc = uuid4(), uuid4()
        granted_version, denied_version = uuid4(), uuid4()
        granted_chunk, denied_chunk = uuid4(), uuid4()
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                await connection.execute(
                    text("INSERT INTO hospitals (id, name) VALUES (:id, :name)"),
                    {"id": hospital_id, "name": f"Retrieval test {hospital_id}"},
                )
                await connection.execute(
                    text("INSERT INTO users (id, email, status) VALUES (:id, :email, 'active')"),
                    {"id": user_id, "email": f"{user_id}@retrieval-test.invalid"},
                )
                await set_actor_context_on_connection(connection, user_id)
                await set_hospital_context_on_connection(connection, hospital_id)
                await connection.execute(
                    text("""
                        INSERT INTO hospital_memberships (id, hospital_id, user_id, status)
                        VALUES (:id, :hospital_id, :user_id, 'active')
                    """),
                    {"id": membership_id, "hospital_id": hospital_id, "user_id": user_id},
                )
                await connection.execute(
                    text("""
                        INSERT INTO knowledge_bases (id, hospital_id, name, created_by_user_id)
                        VALUES (:id, :hospital_id, :name, :user_id)
                    """),
                    [
                        {
                            "id": granted_kb,
                            "hospital_id": hospital_id,
                            "name": f"Granted {granted_kb}",
                            "user_id": user_id,
                        },
                        {
                            "id": ungranted_kb,
                            "hospital_id": hospital_id,
                            "name": f"Not granted {ungranted_kb}",
                            "user_id": user_id,
                        },
                    ],
                )
                await connection.execute(
                    text("""
                        INSERT INTO knowledge_base_grants
                            (hospital_id, knowledge_base_id, membership_id, granted_by_user_id)
                        VALUES (:hospital_id, :knowledge_base_id, :membership_id, :user_id)
                    """),
                    {
                        "hospital_id": hospital_id,
                        "knowledge_base_id": granted_kb,
                        "membership_id": membership_id,
                        "user_id": user_id,
                    },
                )
                await connection.execute(
                    text("""
                        INSERT INTO documents
                            (id, hospital_id, knowledge_base_id, title, category, status,
                             current_version, created_by_user_id)
                        VALUES (:id, :hospital_id, :kb_id, :title, 'test', 'ready', 1, :user_id)
                    """),
                    [
                        {
                            "id": granted_doc,
                            "hospital_id": hospital_id,
                            "kb_id": granted_kb,
                            "title": "Granted reference",
                            "user_id": user_id,
                        },
                        {
                            "id": denied_doc,
                            "hospital_id": hospital_id,
                            "kb_id": ungranted_kb,
                            "title": "Un-granted reference",
                            "user_id": user_id,
                        },
                    ],
                )
                await connection.execute(
                    text("""
                        INSERT INTO document_versions
                            (id, hospital_id, document_id, version_number, original_filename,
                             media_type, size_bytes, sha256, storage_key, approval_status,
                             uploaded_by_user_id)
                        VALUES (:id, :hospital_id, :doc_id, 1, 'source.txt', 'text/plain', 5,
                                'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                                :storage_key, 'approved', :user_id)
                    """),
                    [
                        {
                            "id": granted_version,
                            "hospital_id": hospital_id,
                            "doc_id": granted_doc,
                            "storage_key": f"{hospital_id.hex}/{granted_version.hex}",
                            "user_id": user_id,
                        },
                        {
                            "id": denied_version,
                            "hospital_id": hospital_id,
                            "doc_id": denied_doc,
                            "storage_key": f"{hospital_id.hex}/{denied_version.hex}",
                            "user_id": user_id,
                        },
                    ],
                )
                await connection.execute(
                    text("""
                        INSERT INTO document_chunks
                            (id, hospital_id, document_version_id, chunk_index, content,
                             embedding, embedding_model)
                        VALUES (:id, :hospital_id, :version_id, 0, :content,
                                CAST(:embedding AS vector), 'integration-test')
                    """),
                    [
                        {
                            "id": granted_chunk,
                            "hospital_id": hospital_id,
                            "version_id": granted_version,
                            "content": "synthetic approved cardiology guideline evidence",
                            "embedding": "[1,0,0]",
                        },
                        {
                            "id": denied_chunk,
                            "hospital_id": hospital_id,
                            "version_id": denied_version,
                            "content": "synthetic approved cardiology guideline evidence",
                            "embedding": "[1,0,0]",
                        },
                    ],
                )

                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    await set_actor_context(session, user_id)
                    await set_hospital_context(session, hospital_id)
                    results = await retrieve_authorized_chunks(
                        session,
                        hospital_id=hospital_id,
                        membership_id=membership_id,
                        knowledge_base_ids=[granted_kb, ungranted_kb],
                        query_text="cardiology guideline evidence",
                        embedding_model="integration-test",
                        embedding_revision=None,
                        query_embedding=[1.0, 0.0, 0.0],
                        now=datetime.now(UTC),
                    )
                    for model, revision, vector in [
                        ("wrong-model", None, [1.0, 0.0, 0.0]),
                        ("integration-test", "wrong-revision", [1.0, 0.0, 0.0]),
                        ("integration-test", None, [1.0, 0.0]),
                    ]:
                        assert not await retrieve_authorized_chunks(
                            session,
                            hospital_id=hospital_id,
                            membership_id=membership_id,
                            knowledge_base_ids=[granted_kb],
                            query_text="cardiology",
                            query_embedding=vector,
                            embedding_model=model,
                            embedding_revision=revision,
                        )
                assert [item.chunk_id for item in results] == [granted_chunk]
                assert results[0].cosine_similarity == 1.0
                assert results[0].dense_rank == 1
                assert results[0].keyword_rank == 1
                assert results[0].document_title == "Granted reference"
                await transaction.rollback()
        finally:
            await engine.dispose()

    asyncio.run(verify_hybrid_retrieval())


async def set_actor_context_on_connection(connection: AsyncConnection, user_id: UUID) -> None:
    """Set transaction-local actor RLS context before fixture inserts."""

    await connection.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )


async def set_hospital_context_on_connection(
    connection: AsyncConnection, hospital_id: UUID
) -> None:
    """Set transaction-local hospital RLS context before fixture inserts."""

    await connection.execute(
        text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
        {"hospital_id": str(hospital_id)},
    )
