"""Database-queued document ingestion worker for the Stage 4 modular monolith."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import case, delete, select, update

from app.auth.dependencies import set_hospital_context
from app.auth.models import Hospital
from app.core.config import Settings, get_settings
from app.db.session import Database
from app.documents.chunking import structured_chunks
from app.documents.embeddings import LOCAL_MODEL, create_embedder, runtime
from app.documents.heartbeat import pulse
from app.documents.models import (
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
)
from app.documents.processing import (
    DocumentProcessingError,
    extract_document,
)
from app.documents.storage import ObjectStorage, create_object_storage
from app.rag.safety import blocked_document, blocked_reference

logger = logging.getLogger("app.documents.worker")
STALE_JOB_LEASE = timedelta(hours=3)


def validate_embedding_runtime(settings: Settings) -> None:
    """Restrict the free OpenRouter embedding provider to dev/test workers."""

    if settings.app_env not in {"development", "test"}:
        raise RuntimeError("OpenRouter free embeddings are restricted to development and test")
    if settings.embedding_model_name == LOCAL_MODEL:
        return
    if not settings.openrouter_api_key or not settings.openrouter_api_key.get_secret_value():
        raise RuntimeError("OPENROUTER_API_KEY is required by the development document worker")


class DocumentWorker:
    """Claim, process, and persist one tenant's jobs at a time."""

    def __init__(self, settings: Settings, database: Database) -> None:
        self.settings = settings
        self.database = database
        self.storage: ObjectStorage = create_object_storage(
            root=settings.private_object_storage_dir,
            bucket=settings.object_storage_bucket,
            endpoint_url=settings.object_storage_endpoint,
            region_name=settings.object_storage_region,
        )
        self.embedder = create_embedder(settings)

    async def run_forever(self) -> None:
        while True:
            worked = await self.run_once()
            pulse(self.settings.document_worker_poll_seconds + 45)
            if not worked:
                await asyncio.sleep(self.settings.document_worker_poll_seconds)

    async def run_once(self) -> bool:
        async with self.database.session_factory() as session:
            hospital_ids = list(
                (
                    await session.scalars(select(Hospital.id).where(Hospital.status == "active"))
                ).all()
            )
        for hospital_id in hospital_ids:
            claimed = await self._claim(hospital_id)
            if claimed is None:
                continue
            job_id, version_id, document_id = claimed
            pulse(self.settings.document_processing_timeout_seconds + 45)
            try:
                await asyncio.wait_for(
                    self._process(hospital_id, job_id, version_id, document_id),
                    timeout=self.settings.document_processing_timeout_seconds,
                )
            except TimeoutError:
                await self._fail(hospital_id, job_id, document_id, "processing_timeout")
            return True
        return False

    async def _claim(self, hospital_id: UUID) -> tuple[UUID, UUID, UUID] | None:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            await set_hospital_context(session, hospital_id)
            exhausted_stale_documents = (
                select(Document.id)
                .join(
                    DocumentVersion,
                    (DocumentVersion.hospital_id == Document.hospital_id)
                    & (DocumentVersion.document_id == Document.id)
                    & (DocumentVersion.version_number == Document.current_version),
                )
                .join(
                    DocumentProcessingJob,
                    (DocumentProcessingJob.hospital_id == DocumentVersion.hospital_id)
                    & (DocumentProcessingJob.document_version_id == DocumentVersion.id),
                )
                .where(
                    Document.hospital_id == hospital_id,
                    Document.status == "processing",
                    DocumentVersion.approval_status != "approved",
                    DocumentProcessingJob.status == "processing",
                    DocumentProcessingJob.started_at < now - STALE_JOB_LEASE,
                    DocumentProcessingJob.attempts >= DocumentProcessingJob.max_attempts,
                )
            )
            await session.execute(
                update(Document)
                .where(
                    Document.hospital_id == hospital_id, Document.id.in_(exhausted_stale_documents)
                )
                .values(status="failed")
            )
            await session.execute(
                update(DocumentProcessingJob)
                .where(
                    DocumentProcessingJob.hospital_id == hospital_id,
                    DocumentProcessingJob.status == "processing",
                    DocumentProcessingJob.started_at < now - STALE_JOB_LEASE,
                )
                .values(
                    status=case(
                        (
                            DocumentProcessingJob.attempts >= DocumentProcessingJob.max_attempts,
                            "failed",
                        ),
                        else_="queued",
                    ),
                    safe_error_code=case(
                        (
                            DocumentProcessingJob.attempts >= DocumentProcessingJob.max_attempts,
                            "worker_lease_expired",
                        ),
                        else_=DocumentProcessingJob.safe_error_code,
                    ),
                    completed_at=case(
                        (DocumentProcessingJob.attempts >= DocumentProcessingJob.max_attempts, now),
                        else_=None,
                    ),
                    started_at=None,
                )
            )
            job = await session.scalar(
                select(DocumentProcessingJob)
                .where(
                    DocumentProcessingJob.hospital_id == hospital_id,
                    DocumentProcessingJob.status == "queued",
                    DocumentProcessingJob.attempts < DocumentProcessingJob.max_attempts,
                )
                .order_by(DocumentProcessingJob.created_at, DocumentProcessingJob.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if job is None:
                await session.commit()
                return None
            version = await session.scalar(
                select(DocumentVersion).where(
                    DocumentVersion.hospital_id == hospital_id,
                    DocumentVersion.id == job.document_version_id,
                )
            )
            if version is None:
                job.status = "failed"
                job.safe_error_code = "document_version_missing"
                job.completed_at = now
                await session.commit()
                return None
            document = await session.scalar(
                select(Document).where(
                    Document.hospital_id == hospital_id,
                    Document.id == version.document_id,
                )
            )
            if document is None:
                job.status = "failed"
                job.safe_error_code = "document_missing"
                job.completed_at = now
                await session.commit()
                return None
            job.status = "processing"
            job.attempts += 1
            job.started_at = now
            if (
                version.version_number == document.current_version
                and version.approval_status != "approved"
            ):
                document.status = "processing"
            await session.commit()
            return job.id, version.id, document.id

    async def _process(
        self, hospital_id: UUID, job_id: UUID, version_id: UUID, document_id: UUID
    ) -> None:
        try:
            async with self.database.session_factory() as session:
                await set_hospital_context(session, hospital_id)
                version = await session.scalar(
                    select(DocumentVersion).where(
                        DocumentVersion.hospital_id == hospital_id,
                        DocumentVersion.id == version_id,
                    )
                )
                if version is None:
                    raise DocumentProcessingError("document_version_missing")
                storage_key = version.storage_key
                filename = version.original_filename
                await session.commit()

            content = await asyncio.to_thread(self.storage.read, storage_key)
            blocks = await asyncio.to_thread(extract_document, content, filename)
            if await asyncio.to_thread(blocked_document, (block.text for block in blocks)):
                raise DocumentProcessingError("content_safety_blocked")
            chunks = await asyncio.to_thread(
                structured_chunks,
                blocks,
                topic_lines=(
                    self.settings.rag_answer_mode == "local"
                    and self.settings.rag_notice_floor is not None
                    and self.settings.embedding_model_name == LOCAL_MODEL
                ),
            )
            unique = list(dict.fromkeys(chunk.content for chunk in chunks))
            if await asyncio.to_thread(any, (blocked_reference(item) for item in unique)):
                raise DocumentProcessingError("content_safety_blocked")
            vectors: list[list[float]] = []
            for offset in range(0, len(unique), 32):
                batch = unique[offset : offset + 32]
                vectors.extend(await asyncio.to_thread(self.embedder.embed, batch))
            if len(vectors) != len(unique):
                raise DocumentProcessingError("embedding_invalid_output")
            if vectors and (
                not vectors[0] or any(len(vector) != len(vectors[0]) for vector in vectors)
            ):
                raise DocumentProcessingError("embedding_invalid_dimensions")
            by_content = dict(zip(unique, vectors, strict=True))
            if [chunk.index for chunk in chunks] != list(range(len(chunks))):
                raise DocumentProcessingError("index_validation_failed")

            async with self.database.session_factory() as session:
                await set_hospital_context(session, hospital_id)
                current_job = await session.scalar(
                    select(DocumentProcessingJob)
                    .where(
                        DocumentProcessingJob.id == job_id,
                        DocumentProcessingJob.hospital_id == hospital_id,
                        DocumentProcessingJob.status == "processing",
                    )
                    .with_for_update()
                )
                if current_job is None:
                    await session.rollback()
                    return
                await session.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.hospital_id == hospital_id,
                        DocumentChunk.document_version_id == version_id,
                    )
                )
                session.add_all(
                    [
                        DocumentChunk(
                            hospital_id=hospital_id,
                            document_version_id=version_id,
                            chunk_index=chunk.index,
                            content=chunk.content,
                            page_number=chunk.page_number,
                            section_title=chunk.section_title,
                            embedding=by_content[chunk.content],
                            parent_content=chunk.parent_content,
                            token_count=chunk.token_count,
                            text_quality=chunk.text_quality,
                            embedding_model=self.embedder.model_name,
                            embedding_revision=self.embedder.revision,
                        )
                        for chunk in chunks
                    ]
                )
                await session.flush()
                chunk_indexes = list(
                    (
                        await session.scalars(
                            select(DocumentChunk.chunk_index)
                            .where(
                                DocumentChunk.hospital_id == hospital_id,
                                DocumentChunk.document_version_id == version_id,
                            )
                            .order_by(DocumentChunk.chunk_index)
                        )
                    ).all()
                )
                if chunk_indexes != list(range(len(chunks))) or len(chunk_indexes) != len(
                    set(chunk_indexes)
                ):
                    raise DocumentProcessingError("index_validation_failed")
                current_job.status = "succeeded"
                current_job.safe_error_code = None
                current_job.completed_at = datetime.now(UTC)
                document = await session.scalar(
                    select(Document).where(
                        Document.hospital_id == hospital_id, Document.id == document_id
                    )
                )
                if (
                    document is not None
                    and document.status != "archived"
                    and document.current_version == version.version_number
                    and version.approval_status != "approved"
                ):
                    document.status = "review"
                await session.commit()
        except DocumentProcessingError as exc:
            await self._fail(hospital_id, job_id, document_id, exc.code)
        except Exception:
            logger.exception("document_processing_failed", extra={"job_id": str(job_id)})
            await self._fail(hospital_id, job_id, document_id, "processing_failed")

    async def _fail(self, hospital_id: UUID, job_id: UUID, document_id: UUID, code: str) -> None:
        async with self.database.session_factory() as session:
            await set_hospital_context(session, hospital_id)
            job = await session.scalar(
                select(DocumentProcessingJob)
                .where(
                    DocumentProcessingJob.hospital_id == hospital_id,
                    DocumentProcessingJob.id == job_id,
                )
                .with_for_update()
            )
            if job is None:
                await session.rollback()
                return
            job.safe_error_code = code[:80]
            terminal = code == "content_safety_blocked" or job.attempts >= job.max_attempts
            job.completed_at = datetime.now(UTC) if terminal else None
            job.status = "failed" if terminal else "queued"
            if job.status == "failed":
                version = await session.scalar(
                    select(DocumentVersion).where(
                        DocumentVersion.hospital_id == hospital_id,
                        DocumentVersion.id == job.document_version_id,
                    )
                )
                document = await session.scalar(
                    select(Document).where(
                        Document.hospital_id == hospital_id, Document.id == document_id
                    )
                )
                if (
                    document is not None
                    and document.status != "archived"
                    and document.current_version == (version.version_number if version else None)
                    and version is not None
                    and version.approval_status != "approved"
                ):
                    document.status = "failed"
            await session.commit()


async def main() -> None:
    settings = get_settings()
    validate_embedding_runtime(settings)
    if settings.embedding_model_name == LOCAL_MODEL:
        runtime()
    database = Database(settings)
    worker = DocumentWorker(settings, database)
    try:
        await worker.run_forever()
    finally:
        worker.embedder.close()
        await database.close()


if __name__ == "__main__":
    asyncio.run(main())
