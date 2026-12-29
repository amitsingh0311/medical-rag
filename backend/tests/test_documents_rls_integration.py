"""PostgreSQL tenant isolation checks for Stage 4 document rows."""

from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.auth.dependencies import set_actor_context, set_hospital_context
from app.auth.models import Hospital, User
from app.core.config import Settings
from app.db.session import Database
from app.documents.models import (
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
    KnowledgeBase,
)
from app.documents.storage import PrivateFilesystemStorage
from app.documents.worker import DocumentWorker


def test_stage4_document_rows_are_isolated_by_hospital_context() -> None:
    database_url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")

    async def verify_documents_are_isolated() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        hospital_a, hospital_b = uuid4(), uuid4()
        owner_a, owner_b = uuid4(), uuid4()
        kb_a, kb_b = uuid4(), uuid4()
        doc_a, doc_b = uuid4(), uuid4()
        version_a, version_b = uuid4(), uuid4()
        chunk_a, chunk_b = uuid4(), uuid4()
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                role = (
                    await connection.execute(
                        text(
                            "SELECT rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname = current_user"
                        )
                    )
                ).one()
                assert role == (False, False)
                await connection.execute(
                    text("INSERT INTO hospitals (id, name) VALUES (:id, :name)"),
                    [
                        {"id": hospital_a, "name": f"Document RLS A {hospital_a}"},
                        {"id": hospital_b, "name": f"Document RLS B {hospital_b}"},
                    ],
                )
                await connection.execute(
                    text("INSERT INTO users (id, email, status) VALUES (:id, :email, 'active')"),
                    [
                        {"id": owner_a, "email": f"{owner_a}@doc-rls.invalid"},
                        {"id": owner_b, "email": f"{owner_b}@doc-rls.invalid"},
                    ],
                )
                await _set_context(connection, hospital_a, owner_a)
                await connection.execute(
                    text("""
                        INSERT INTO knowledge_bases (id, hospital_id, name, created_by_user_id)
                        VALUES (:id, :hospital_id, :name, :owner_id)
                    """),
                    {
                        "id": kb_a,
                        "hospital_id": hospital_a,
                        "name": f"RLS corpus A {kb_a}",
                        "owner_id": owner_a,
                    },
                )
                await _insert_document_chain(
                    connection, hospital_a, owner_a, kb_a, doc_a, version_a, chunk_a
                )
                await _set_context(connection, hospital_b, owner_b)
                await connection.execute(
                    text("""
                        INSERT INTO knowledge_bases (id, hospital_id, name, created_by_user_id)
                        VALUES (:id, :hospital_id, :name, :owner_id)
                    """),
                    {
                        "id": kb_b,
                        "hospital_id": hospital_b,
                        "name": f"RLS corpus B {kb_b}",
                        "owner_id": owner_b,
                    },
                )
                await _insert_document_chain(
                    connection, hospital_b, owner_b, kb_b, doc_b, version_b, chunk_b
                )

                await _set_context(connection, hospital_a, owner_a)
                visible_chunks = (
                    (await connection.execute(text("SELECT id FROM document_chunks")))
                    .scalars()
                    .all()
                )
                assert visible_chunks == [chunk_a]
                visible_documents = (
                    (await connection.execute(text("SELECT id FROM documents"))).scalars().all()
                )
                assert visible_documents == [doc_a]

                try:
                    async with connection.begin_nested():
                        await connection.execute(
                            text("""
                                INSERT INTO documents (id, hospital_id, knowledge_base_id, title,
                                                       category, created_by_user_id)
                                VALUES (:id, :hospital_id, :kb_id, 'cross-tenant', 'test',
                                        :owner_id)
                            """),
                            {
                                "id": uuid4(),
                                "hospital_id": hospital_b,
                                "kb_id": kb_b,
                                "owner_id": owner_b,
                            },
                        )
                except DBAPIError:
                    pass
                else:
                    raise AssertionError("A cross-hospital document insert was accepted")
                await transaction.rollback()
        finally:
            await engine.dispose()

    asyncio.run(verify_documents_are_isolated())


@pytest.mark.parametrize(("unsafe", "local"), [(False, False), (True, False), (False, True)])
def test_stage4_worker_processes_private_source_and_persists_chunks(
    tmp_path: Path, unsafe: bool, local: bool
) -> None:
    database_url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")

    from app.core.minilm import LOCAL_MODEL, REVISION

    if local and not any(
        path.is_file()
        for path in (
            Path("/models/minilm/model.onnx"),
            Path(__file__).resolve().parents[2] / ".local-models/minilm/model.onnx",
        )
    ):
        pytest.skip("Install MiniLM for the local encoder integration case")
    embedded: list[str] = []

    class DeterministicTestEmbedder:
        model_name = "integration-test-only"
        revision = "test"

        def embed(self, texts: list[str]) -> list[list[float]]:
            embedded.extend(texts)
            return [[0.1, 0.2, 0.3] for _ in texts]

    async def process_one() -> None:
        settings = Settings(
            app_env="test",
            database_url=database_url,
            private_object_storage_dir=tmp_path,
            embedding_model_name=LOCAL_MODEL,
            embedding_model_revision=REVISION,
            embedding_dimensions=384,
            openrouter_api_key=None,
        )
        database = Database(settings)
        hospital_id, owner_id = uuid4(), uuid4()
        kb_id, document_id, version_id = uuid4(), uuid4(), uuid4()
        job_id = uuid4()
        key = PrivateFilesystemStorage.make_key(hospital_id, version_id)
        source = (
            b"# Workflow\n\nA short reference passage for worker integration." + b" item" * 2500
        )
        if unsafe:
            source += b"\n\nPatient ID: SYNTHETIC-123"
        storage = PrivateFilesystemStorage(tmp_path)
        storage.put(key, source)
        try:
            async with database.session_factory() as session:
                session.add(
                    Hospital(
                        id=hospital_id,
                        name=f"Worker test {hospital_id}",
                        status="active",
                    )
                )
                session.add(
                    User(id=owner_id, email=f"{owner_id}@worker-test.invalid", status="active")
                )
                await session.flush()
                await set_actor_context(session, owner_id)
                await set_hospital_context(session, hospital_id)
                session.add(
                    KnowledgeBase(
                        id=kb_id,
                        hospital_id=hospital_id,
                        name=f"Worker corpus {kb_id}",
                        created_by_user_id=owner_id,
                    )
                )
                await session.flush()
                session.add(
                    Document(
                        id=document_id,
                        hospital_id=hospital_id,
                        knowledge_base_id=kb_id,
                        title="Worker source",
                        category="test",
                        created_by_user_id=owner_id,
                    )
                )
                await session.flush()
                session.add(
                    DocumentVersion(
                        id=version_id,
                        hospital_id=hospital_id,
                        document_id=document_id,
                        version_number=1,
                        original_filename="worker.txt",
                        media_type="text/plain",
                        size_bytes=len(source),
                        sha256=hashlib.sha256(source).hexdigest(),
                        storage_key=key,
                        uploaded_by_user_id=owner_id,
                    )
                )
                await session.flush()
                session.add(
                    DocumentProcessingJob(
                        id=job_id,
                        hospital_id=hospital_id,
                        document_version_id=version_id,
                        idempotency_key=hashlib.sha256(str(job_id).encode()).hexdigest(),
                    )
                )
                await session.commit()

            worker = DocumentWorker(settings, database)
            if not local:
                worker.embedder = DeterministicTestEmbedder()
            assert await worker.run_once() is True
            async with database.session_factory() as session:
                await set_actor_context(session, owner_id)
                await set_hospital_context(session, hospital_id)
                document = await session.scalar(select(Document).where(Document.id == document_id))
                job = await session.scalar(
                    select(DocumentProcessingJob).where(DocumentProcessingJob.id == job_id)
                )
                chunks = list(
                    (
                        await session.scalars(
                            select(DocumentChunk).where(
                                DocumentChunk.document_version_id == version_id
                            )
                        )
                    ).all()
                )
                if unsafe:
                    assert job is not None and job.status == "failed" and job.attempts == 1
                    assert job.safe_error_code == "content_safety_blocked"
                    assert document is not None and document.status == "failed"
                    assert not chunks and not embedded
                    return
                assert job is not None and job.status == "succeeded"
                assert document is not None and document.status == "review"
                assert len(chunks) == 4
                chunks.sort(key=lambda c: c.chunk_index)
                if local:
                    assert all(
                        len(c.embedding) == 384
                        and c.embedding_model == LOCAL_MODEL
                        and c.embedding_revision == REVISION
                        for c in chunks
                    )
                else:
                    assert len(embedded) == len(set(embedded)) == 3
                    assert chunks[0].embedding_model == "integration-test-only"
                assert chunks[0].parent_content == chunks[1].parent_content
                assert chunks[0].parent_content is not None
                assert "short reference passage" in chunks[0].content
                assert chunks[0].text_quality == 100
                assert chunks[0].token_count > 0
            stale_document_id, stale_version_id, stale_job_id = uuid4(), uuid4(), uuid4()
            async with database.session_factory() as session:
                await set_actor_context(session, owner_id)
                await set_hospital_context(session, hospital_id)
                session.add(
                    Document(
                        id=stale_document_id,
                        hospital_id=hospital_id,
                        knowledge_base_id=kb_id,
                        title="Expired worker lease",
                        category="test",
                        status="processing",
                        created_by_user_id=owner_id,
                    )
                )
                await session.flush()
                session.add(
                    DocumentVersion(
                        id=stale_version_id,
                        hospital_id=hospital_id,
                        document_id=stale_document_id,
                        version_number=1,
                        original_filename="stale.txt",
                        media_type="text/plain",
                        size_bytes=1,
                        sha256=hashlib.sha256(b"x").hexdigest(),
                        storage_key=PrivateFilesystemStorage.make_key(
                            hospital_id, stale_version_id
                        ),
                        uploaded_by_user_id=owner_id,
                    )
                )
                await session.flush()
                session.add(
                    DocumentProcessingJob(
                        id=stale_job_id,
                        hospital_id=hospital_id,
                        document_version_id=stale_version_id,
                        status="processing",
                        attempts=3,
                        max_attempts=3,
                        started_at=datetime.now(UTC) - timedelta(hours=4),
                        idempotency_key=hashlib.sha256(str(stale_job_id).encode()).hexdigest(),
                    )
                )
                await session.commit()
            assert await worker.run_once() is False
            async with database.session_factory() as session:
                await set_actor_context(session, owner_id)
                await set_hospital_context(session, hospital_id)
                stale_document = await session.get(Document, stale_document_id)
                stale_job = await session.get(DocumentProcessingJob, stale_job_id)
                assert stale_document is not None and stale_document.status == "failed"
                assert stale_job is not None and stale_job.status == "failed"
                # The integration database is isolated and discarded after the suite. The
                # runtime role intentionally has no document/job deletion privileges.
        finally:
            await database.close()

    asyncio.run(process_one())


async def _set_context(connection: AsyncConnection, hospital_id: UUID, user_id: UUID) -> None:
    await connection.execute(
        text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
        {"hospital_id": str(hospital_id)},
    )
    await connection.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )


async def _insert_document_chain(
    connection: AsyncConnection,
    hospital_id: UUID,
    owner_id: UUID,
    kb_id: UUID,
    document_id: UUID,
    version_id: UUID,
    chunk_id: UUID,
) -> None:
    await connection.execute(
        text("""
            INSERT INTO documents
                (id, hospital_id, knowledge_base_id, title, category, created_by_user_id)
            VALUES (:id, :hospital_id, :kb_id, 'test source', 'test', :owner_id)
        """),
        {"id": document_id, "hospital_id": hospital_id, "kb_id": kb_id, "owner_id": owner_id},
    )
    await connection.execute(
        text("""
            INSERT INTO document_versions
                (id, hospital_id, document_id, version_number, original_filename, media_type,
                 size_bytes, sha256, storage_key, uploaded_by_user_id)
            VALUES (:id, :hospital_id, :document_id, 1, 'source.txt', 'text/plain', 5,
                    'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                    :storage_key, :owner_id)
        """),
        {
            "id": version_id,
            "hospital_id": hospital_id,
            "document_id": document_id,
            "storage_key": f"{hospital_id.hex}/{version_id.hex}",
            "owner_id": owner_id,
        },
    )
    await connection.execute(
        text("""
            INSERT INTO document_chunks
                (id, hospital_id, document_version_id, chunk_index, content, embedding,
                 embedding_model)
            VALUES (:id, :hospital_id, :version_id, 0, 'test passage', '[0.1,0.2,0.3]', 'test-only')
        """),
        {"id": chunk_id, "hospital_id": hospital_id, "version_id": version_id},
    )
