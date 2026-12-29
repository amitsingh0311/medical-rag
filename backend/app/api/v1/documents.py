"""Hospital-scoped knowledge base and safe document upload endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    get_database_session,
    record_audit,
    require_database,
    require_permission,
    set_actor_context,
    set_hospital_context,
    verify_csrf,
)
from app.auth.models import HospitalMembership
from app.documents.models import (
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
    KnowledgeBase,
    KnowledgeBaseGrant,
)
from app.documents.safety import (
    MalwareDetected,
    ScannerUnavailable,
    UploadSafetyError,
    ValidatedUpload,
    scan_upload,
    validate_upload,
)
from app.documents.schemas import (
    DocumentApprovalRequest,
    DocumentResponse,
    DocumentVersionResponse,
    KnowledgeBaseCreate,
    KnowledgeBaseGrantRequest,
    KnowledgeBaseResponse,
)
from app.documents.storage import ObjectStorage

router = APIRouter(tags=["documents"])
logger = logging.getLogger("app.documents.api")


async def _has_knowledge_base_grant(
    db: AsyncSession, hospital_id: UUID, knowledge_base_id: UUID, membership_id: UUID
) -> bool:
    grant = await db.scalar(
        select(KnowledgeBaseGrant.knowledge_base_id).where(
            KnowledgeBaseGrant.hospital_id == hospital_id,
            KnowledgeBaseGrant.knowledge_base_id == knowledge_base_id,
            KnowledgeBaseGrant.membership_id == membership_id,
        )
    )
    return grant is not None


@router.post(
    "/knowledge-bases",
    response_model=KnowledgeBaseResponse,
    status_code=201,
    dependencies=[Depends(verify_csrf)],
)
async def create_knowledge_base(
    body: KnowledgeBaseCreate,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("knowledge_base.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> KnowledgeBase:
    """Create a corpus and explicitly grant access to its creator or active members."""

    db = require_database(db)
    hospital_id = membership.hospital_id
    knowledge_base = KnowledgeBase(
        hospital_id=hospital_id,
        name=body.name,
        description=body.description,
        access_classification=body.access_classification,
        created_by_user_id=membership.user_id,
    )
    db.add(knowledge_base)
    await db.flush()
    if body.access_classification == "hospital_shared":
        memberships = await db.scalars(
            select(HospitalMembership.id).where(
                HospitalMembership.hospital_id == hospital_id,
                HospitalMembership.status == "active",
            )
        )
        membership_ids = list(memberships.all())
    else:
        membership_ids = [membership.id]
    for membership_id in membership_ids:
        db.add(
            KnowledgeBaseGrant(
                hospital_id=hospital_id,
                knowledge_base_id=knowledge_base.id,
                membership_id=membership_id,
                granted_by_user_id=membership.user_id,
            )
        )
    await db.flush()
    await record_audit(
        db,
        request,
        "knowledge_base.created",
        "success",
        actor_user_id=membership.user_id,
        hospital_id=hospital_id,
        metadata={"knowledge_base_id": str(knowledge_base.id)},
    )
    await db.commit()
    return knowledge_base


@router.post(
    "/knowledge-bases/{knowledge_base_id}/grants",
    status_code=204,
    dependencies=[Depends(verify_csrf)],
)
async def grant_knowledge_base(
    knowledge_base_id: UUID,
    body: KnowledgeBaseGrantRequest,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("knowledge_base.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> None:
    """Grant a KB to an active membership in the currently selected hospital."""

    db = require_database(db)
    hospital_id = membership.hospital_id
    knowledge_base = await db.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.hospital_id == hospital_id,
            KnowledgeBase.status == "active",
        )
    )
    target = await db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.id == body.membership_id,
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.status == "active",
        )
    )
    if knowledge_base is None or target is None:
        raise HTTPException(status_code=404, detail="Knowledge base or membership not found")
    if not await _has_knowledge_base_grant(db, hospital_id, knowledge_base_id, target.id):
        db.add(
            KnowledgeBaseGrant(
                hospital_id=hospital_id,
                knowledge_base_id=knowledge_base_id,
                membership_id=target.id,
                granted_by_user_id=membership.user_id,
            )
        )
        await db.flush()
        knowledge_base.corpus_version += 1
        await record_audit(
            db,
            request,
            "knowledge_base.access_granted",
            "success",
            actor_user_id=membership.user_id,
            target_user_id=target.user_id,
            hospital_id=hospital_id,
            metadata={"knowledge_base_id": str(knowledge_base_id)},
        )
    await db.commit()


@router.delete(
    "/knowledge-bases/{knowledge_base_id}/grants/{membership_id}",
    status_code=204,
    dependencies=[Depends(verify_csrf)],
)
async def revoke_knowledge_base_grant(
    knowledge_base_id: UUID,
    membership_id: UUID,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("knowledge_base.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Revoke a member's KB access and advance its corpus version."""

    db = require_database(db)
    kb = await db.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.hospital_id == membership.hospital_id,
            KnowledgeBase.id == knowledge_base_id,
        )
    )
    grant = await db.scalar(
        select(KnowledgeBaseGrant).where(
            KnowledgeBaseGrant.hospital_id == membership.hospital_id,
            KnowledgeBaseGrant.knowledge_base_id == knowledge_base_id,
            KnowledgeBaseGrant.membership_id == membership_id,
        )
    )
    if kb is None or grant is None:
        raise HTTPException(status_code=404, detail="Knowledge base grant not found")
    await db.delete(grant)
    kb.corpus_version += 1
    await record_audit(
        db,
        request,
        "knowledge_base.access_revoked",
        "success",
        actor_user_id=membership.user_id,
        hospital_id=membership.hospital_id,
        metadata={
            "knowledge_base_id": str(knowledge_base_id),
            "membership_id": str(membership_id),
        },
    )
    await db.commit()
    return Response(status_code=204)


@router.get("/knowledge-bases", response_model=list[KnowledgeBaseResponse])
async def list_knowledge_bases(
    membership: HospitalMembership = Depends(require_permission("knowledge_base.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[KnowledgeBase]:
    """Return only active knowledge bases explicitly granted to the current membership."""

    db = require_database(db)
    rows = await db.scalars(
        select(KnowledgeBase)
        .join(
            KnowledgeBaseGrant,
            (KnowledgeBaseGrant.hospital_id == KnowledgeBase.hospital_id)
            & (KnowledgeBaseGrant.knowledge_base_id == KnowledgeBase.id),
        )
        .where(
            KnowledgeBase.hospital_id == membership.hospital_id,
            KnowledgeBaseGrant.membership_id == membership.id,
            KnowledgeBase.status == "active",
        )
        .order_by(KnowledgeBase.name)
        .limit(200)
    )
    return list(rows.all())


@router.post(
    "/documents",
    response_model=DocumentResponse,
    status_code=202,
    dependencies=[Depends(verify_csrf)],
)
async def upload_document(
    request: Request,
    knowledge_base_id: UUID = Form(),
    title: str | None = Form(default=None, max_length=300),
    category: str = Form(min_length=1, max_length=80),
    description: str | None = Form(default=None, max_length=2000),
    source_organization: str | None = Form(default=None, max_length=300),
    author_department: str | None = Form(default=None, max_length=300),
    effective_date: datetime | None = Form(default=None),
    review_date: datetime | None = Form(default=None),
    expires_at: datetime | None = Form(default=None),
    file: UploadFile = File(),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> DocumentResponse:
    """Validate, scan and privately store a document, then persist a queued job."""

    db = require_database(db)
    settings = request.app.state.settings
    hospital_id = membership.hospital_id
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, hospital_id)
    knowledge_base = await db.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.hospital_id == hospital_id,
            KnowledgeBase.status == "active",
        )
    )
    if knowledge_base is None or not await _has_knowledge_base_grant(
        db, hospital_id, knowledge_base_id, membership.id
    ):
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    content = await file.read(settings.max_document_upload_bytes + 1)
    try:
        upload = validate_upload(file.filename or "", content, settings.max_document_upload_bytes)
    except UploadSafetyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    scanner = request.app.state.file_scanner
    try:
        await scan_upload(upload.content, scanner, allow_unscanned=settings.allow_unscanned_uploads)
    except MalwareDetected:
        raise HTTPException(
            status_code=422, detail="The uploaded file failed the safety scan."
        ) from None
    except ScannerUnavailable:
        raise HTTPException(
            status_code=503, detail="File safety scanning is unavailable."
        ) from None

    actual_title = (title or upload.filename.rsplit(".", 1)[0]).strip()
    if not actual_title:
        raise HTTPException(status_code=422, detail="A document title is required")
    if not category.strip():
        raise HTTPException(status_code=422, detail="A document category is required")
    if idempotency_key is not None and (not idempotency_key.strip() or len(idempotency_key) > 128):
        raise HTTPException(status_code=422, detail="The idempotency key is invalid")
    upload_hash = hashlib.sha256(upload.content).hexdigest()
    idempotency_material = (
        f"{hospital_id}:{knowledge_base_id}:{membership.user_id}:{idempotency_key or uuid4()}"
    )
    job_key = hashlib.sha256(idempotency_material.encode()).hexdigest()
    if idempotency_key is not None:
        existing = (
            await db.execute(
                select(Document, DocumentVersion, DocumentProcessingJob)
                .join(
                    DocumentVersion,
                    (DocumentVersion.hospital_id == Document.hospital_id)
                    & (DocumentVersion.document_id == Document.id),
                )
                .join(
                    DocumentProcessingJob,
                    (DocumentProcessingJob.hospital_id == DocumentVersion.hospital_id)
                    & (DocumentProcessingJob.document_version_id == DocumentVersion.id),
                )
                .where(
                    DocumentProcessingJob.hospital_id == hospital_id,
                    DocumentProcessingJob.idempotency_key == job_key,
                )
            )
        ).first()
        if existing is not None:
            document, version, job = existing
            if version.sha256 != upload_hash:
                raise HTTPException(
                    status_code=409, detail="The idempotency key was already used for another file."
                )
            return _document_response(document, version, job)

    document_id = uuid4()
    version_id = uuid4()
    storage: ObjectStorage = request.app.state.object_storage
    storage_key = storage.make_key(hospital_id, version_id)
    stored = False
    try:
        await asyncio.to_thread(storage.put, storage_key, upload.content)
        stored = True
        document = Document(
            id=document_id,
            hospital_id=hospital_id,
            knowledge_base_id=knowledge_base_id,
            title=actual_title,
            category=category.strip(),
            description=description,
            status="pending",
            current_version=1,
            created_by_user_id=membership.user_id,
        )
        db.add(document)
        await db.flush()
        version = DocumentVersion(
            id=version_id,
            hospital_id=hospital_id,
            document_id=document_id,
            version_number=1,
            original_filename=upload.filename,
            media_type=upload.media_type,
            size_bytes=len(upload.content),
            sha256=upload_hash,
            storage_key=storage_key,
            uploaded_by_user_id=membership.user_id,
            source_organization=source_organization,
            author_department=author_department,
            effective_date=effective_date,
            review_date=review_date,
            expires_at=expires_at,
        )
        db.add(version)
        await db.flush()
        job = DocumentProcessingJob(
            hospital_id=hospital_id,
            document_version_id=version_id,
            idempotency_key=job_key,
        )
        db.add(job)
        await db.flush()
        await record_audit(
            db,
            request,
            "document.uploaded",
            "accepted",
            actor_user_id=membership.user_id,
            hospital_id=hospital_id,
            metadata={
                "document_id": str(document_id),
                "document_version_id": str(version_id),
                "size_bytes": len(upload.content),
                "sha256": upload_hash,
            },
        )
        await db.commit()
        return DocumentResponse(
            id=document.id,
            knowledge_base_id=document.knowledge_base_id,
            title=document.title,
            category=document.category,
            description=document.description,
            status=document.status,
            current_version=document.current_version,
            created_at=document.created_at or datetime.now(UTC),
            processing_status=job.status,
            safe_error_code=job.safe_error_code,
            version=DocumentVersionResponse(
                version_number=version.version_number,
                original_filename=version.original_filename,
                media_type=version.media_type,
                size_bytes=version.size_bytes,
                sha256=version.sha256,
                approval_status=version.approval_status,
                source_organization=version.source_organization,
                author_department=version.author_department,
                effective_date=version.effective_date,
                review_date=version.review_date,
                expires_at=version.expires_at,
                uploaded_at=version.uploaded_at or datetime.now(UTC),
                processing_status=job.status,
                safe_error_code=job.safe_error_code,
            ),
        )
    except Exception:
        await db.rollback()
        if stored:
            await asyncio.to_thread(storage.delete, storage_key)
        raise


@router.get("/documents", response_model=list[DocumentResponse])
async def list_documents(
    request: Request,
    search: str | None = Query(default=None, max_length=160),
    knowledge_base_id: UUID | None = None,
    membership: HospitalMembership = Depends(require_permission("document.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[DocumentResponse]:
    """Search document metadata visible through explicit knowledge-base grants."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    query = (
        select(Document, DocumentVersion, DocumentProcessingJob)
        .join(
            KnowledgeBaseGrant,
            (KnowledgeBaseGrant.hospital_id == Document.hospital_id)
            & (KnowledgeBaseGrant.knowledge_base_id == Document.knowledge_base_id)
            & (KnowledgeBaseGrant.membership_id == membership.id),
        )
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
            Document.hospital_id == membership.hospital_id,
            Document.status != "archived",
        )
    )
    if knowledge_base_id:
        query = query.where(Document.knowledge_base_id == knowledge_base_id)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.where(
            Document.title.ilike(pattern)
            | Document.category.ilike(pattern)
            | Document.description.ilike(pattern)
        )
    rows = (await db.execute(query.order_by(Document.created_at.desc()).limit(100))).all()
    return [_document_response(document, version, job) for document, version, job in rows]


@router.get("/documents/archived", response_model=list[DocumentResponse])
async def list_archived_documents(
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[DocumentResponse]:
    """List archived documents for managers who may permanently purge them."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    rows = (
        await db.execute(
            select(Document, DocumentVersion, DocumentProcessingJob)
            .join(
                KnowledgeBaseGrant,
                (KnowledgeBaseGrant.hospital_id == Document.hospital_id)
                & (KnowledgeBaseGrant.knowledge_base_id == Document.knowledge_base_id)
                & (KnowledgeBaseGrant.membership_id == membership.id),
            )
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
                Document.hospital_id == membership.hospital_id,
                Document.status == "archived",
            )
            .order_by(Document.updated_at.desc())
            .limit(100)
        )
    ).all()
    return [_document_response(document, version, job) for document, version, job in rows]


@router.post(
    "/documents/{document_id}/versions",
    response_model=DocumentResponse,
    status_code=202,
    dependencies=[Depends(verify_csrf)],
)
async def upload_document_version(
    document_id: UUID,
    request: Request,
    file: UploadFile = File(),
    source_organization: str | None = Form(default=None, max_length=300),
    author_department: str | None = Form(default=None, max_length=300),
    effective_date: datetime | None = Form(default=None),
    review_date: datetime | None = Form(default=None),
    expires_at: datetime | None = Form(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> DocumentResponse:
    """Upload an immutable new version while retaining previously approved versions."""

    db = require_database(db)
    hospital_id = membership.hospital_id
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, hospital_id)
    document = await db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.hospital_id == hospital_id,
            Document.status != "archived",
        )
    )
    if document is None or not await _has_knowledge_base_grant(
        db, hospital_id, document.knowledge_base_id, membership.id
    ):
        raise HTTPException(status_code=404, detail="Document not found")
    upload = await _validate_and_scan(request, file)
    if idempotency_key is not None and (not idempotency_key.strip() or len(idempotency_key) > 128):
        raise HTTPException(status_code=422, detail="The idempotency key is invalid")
    digest = hashlib.sha256(upload.content).hexdigest()
    latest_number = await db.scalar(
        select(func.max(DocumentVersion.version_number)).where(
            DocumentVersion.hospital_id == hospital_id,
            DocumentVersion.document_id == document.id,
        )
    )
    version_number = (latest_number or 0) + 1
    version_id = uuid4()
    storage: ObjectStorage = request.app.state.object_storage
    storage_key = storage.make_key(hospital_id, version_id)
    idempotency_material = (
        f"{hospital_id}:{document_id}:{membership.user_id}:{idempotency_key or version_id}"
    )
    job_key = hashlib.sha256(idempotency_material.encode()).hexdigest()
    if idempotency_key is not None:
        existing = (
            await db.execute(
                select(DocumentVersion, DocumentProcessingJob)
                .join(
                    DocumentProcessingJob,
                    (DocumentProcessingJob.hospital_id == DocumentVersion.hospital_id)
                    & (DocumentProcessingJob.document_version_id == DocumentVersion.id),
                )
                .where(
                    DocumentVersion.hospital_id == hospital_id,
                    DocumentVersion.document_id == document.id,
                    DocumentProcessingJob.idempotency_key == job_key,
                )
            )
        ).first()
        if existing is not None:
            old_version, old_job = existing
            if old_version.sha256 != digest:
                raise HTTPException(
                    status_code=409, detail="The idempotency key was already used for another file."
                )
            return _document_response(document, old_version, old_job)
    stored = False
    try:
        await asyncio.to_thread(storage.put, storage_key, upload.content)
        stored = True
        version = DocumentVersion(
            id=version_id,
            hospital_id=hospital_id,
            document_id=document.id,
            version_number=version_number,
            original_filename=upload.filename,
            media_type=upload.media_type,
            size_bytes=len(upload.content),
            sha256=digest,
            storage_key=storage_key,
            uploaded_by_user_id=membership.user_id,
            source_organization=source_organization,
            author_department=author_department,
            effective_date=effective_date,
            review_date=review_date,
            expires_at=expires_at,
        )
        db.add(version)
        if document.status != "ready":
            document.status = "pending"
        await db.flush()
        job = DocumentProcessingJob(
            hospital_id=hospital_id,
            document_version_id=version_id,
            idempotency_key=job_key,
        )
        db.add(job)
        await db.flush()
        await record_audit(
            db,
            request,
            "document.version.uploaded",
            "accepted",
            actor_user_id=membership.user_id,
            hospital_id=hospital_id,
            metadata={
                "document_id": str(document.id),
                "document_version_id": str(version.id),
                "version_number": str(version_number),
            },
        )
        await db.commit()
        return _document_response(document, version, job)
    except Exception:
        await db.rollback()
        if stored:
            await asyncio.to_thread(storage.delete, storage_key)
        raise


@router.get("/documents/{document_id}/versions", response_model=list[DocumentVersionResponse])
async def list_document_versions(
    document_id: UUID,
    membership: HospitalMembership = Depends(require_permission("document.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[DocumentVersionResponse]:
    """Return version metadata only when the caller has explicit KB access."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    rows = (
        await db.execute(
            select(DocumentVersion, DocumentProcessingJob)
            .join(
                DocumentProcessingJob,
                (DocumentProcessingJob.hospital_id == DocumentVersion.hospital_id)
                & (DocumentProcessingJob.document_version_id == DocumentVersion.id),
            )
            .where(
                DocumentVersion.hospital_id == membership.hospital_id,
                DocumentVersion.document_id == document.id,
            )
            .order_by(
                DocumentVersion.version_number.desc(), DocumentProcessingJob.created_at.desc()
            )
        )
    ).all()
    seen: set[int] = set()
    result: list[DocumentVersionResponse] = []
    for version, job in rows:
        if version.version_number in seen:
            continue
        seen.add(version.version_number)
        result.append(_version_response(version, job))
    return result


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=DocumentResponse,
    status_code=202,
    dependencies=[Depends(verify_csrf)],
)
async def reprocess_document(
    document_id: UUID,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> DocumentResponse:
    """Queue an idempotent fresh processing attempt for the latest immutable version."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None or document.status == "archived":
        raise HTTPException(status_code=404, detail="Document not found")
    version, _job = await _latest_version_job(db, document)
    if version is None:
        raise HTTPException(status_code=409, detail="Document version is unavailable")
    if idempotency_key is not None and (not idempotency_key.strip() or len(idempotency_key) > 128):
        raise HTTPException(status_code=422, detail="The idempotency key is invalid")
    job_key = hashlib.sha256(
        f"{membership.hospital_id}:{document.id}:{version.id}:{idempotency_key or uuid4()}".encode()
    ).hexdigest()
    if idempotency_key is not None:
        existing_job = await db.scalar(
            select(DocumentProcessingJob).where(
                DocumentProcessingJob.hospital_id == membership.hospital_id,
                DocumentProcessingJob.document_version_id == version.id,
                DocumentProcessingJob.idempotency_key == job_key,
            )
        )
        if existing_job is not None:
            return _document_response(document, version, existing_job)
    job = DocumentProcessingJob(
        hospital_id=membership.hospital_id,
        document_version_id=version.id,
        idempotency_key=job_key,
    )
    db.add(job)
    current_version, _ = await _version_job(db, document, document.current_version)
    if current_version is None or current_version.approval_status != "approved":
        document.status = "pending"
    await record_audit(
        db,
        request,
        "document.reprocessing.queued",
        "accepted",
        actor_user_id=membership.user_id,
        hospital_id=membership.hospital_id,
        metadata={"document_id": str(document.id), "version_id": str(version.id)},
    )
    await db.commit()
    return _document_response(document, version, job)


@router.patch(
    "/documents/{document_id}/versions/{version_number}/approval",
    response_model=DocumentVersionResponse,
    dependencies=[Depends(verify_csrf)],
)
async def set_document_approval(
    document_id: UUID,
    version_number: int,
    body: DocumentApprovalRequest,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("document.approve")),
    db: AsyncSession | None = Depends(get_database_session),
) -> DocumentVersionResponse:
    """Approve or reject a fully indexed version using a separately granted permission."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None or document.status == "archived":
        raise HTTPException(status_code=404, detail="Document not found")
    version, job = await _version_job(db, document, version_number)
    if version is None or job is None:
        raise HTTPException(status_code=404, detail="Document version not found")
    if body.approval_status == "approved":
        if job.status != "succeeded":
            raise HTTPException(
                status_code=409, detail="Document processing must succeed before approval"
            )
        if (
            version.effective_date
            and version.expires_at
            and version.effective_date >= version.expires_at
        ):
            raise HTTPException(status_code=422, detail="Document validity dates are inconsistent")
        previous = await db.scalars(
            select(DocumentVersion).where(
                DocumentVersion.hospital_id == membership.hospital_id,
                DocumentVersion.document_id == document.id,
                DocumentVersion.approval_status == "approved",
                DocumentVersion.id != version.id,
            )
        )
        for old_version in previous:
            old_version.approval_status = "superseded"
        version.approval_status = "approved"
        document.current_version = version_number
        document.status = "ready"
    else:
        version.approval_status = "rejected"
        if document.current_version == version_number:
            document.status = "review"
    kb = await db.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.hospital_id == membership.hospital_id,
            KnowledgeBase.id == document.knowledge_base_id,
        )
    )
    if kb is not None:
        kb.corpus_version += 1
    await record_audit(
        db,
        request,
        f"document.version.{body.approval_status}",
        "success",
        actor_user_id=membership.user_id,
        hospital_id=membership.hospital_id,
        metadata={"document_id": str(document.id), "version_number": str(version_number)},
    )
    await db.commit()
    return _version_response(version, job)


@router.delete(
    "/documents/{document_id}",
    status_code=204,
    dependencies=[Depends(verify_csrf)],
)
async def archive_document(
    document_id: UUID,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Soft-delete a document, revoke approved versions, and remove derived chunks."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    document.status = "archived"
    versions = await db.scalars(
        select(DocumentVersion).where(
            DocumentVersion.hospital_id == membership.hospital_id,
            DocumentVersion.document_id == document.id,
        )
    )
    for version in versions:
        version.approval_status = "rejected"
    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.hospital_id == membership.hospital_id,
            DocumentChunk.document_version_id.in_(
                select(DocumentVersion.id).where(
                    DocumentVersion.hospital_id == membership.hospital_id,
                    DocumentVersion.document_id == document.id,
                )
            ),
        )
    )
    kb = await db.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.hospital_id == membership.hospital_id,
            KnowledgeBase.id == document.knowledge_base_id,
        )
    )
    if kb is not None:
        kb.corpus_version += 1
    await record_audit(
        db,
        request,
        "document.archived",
        "success",
        actor_user_id=membership.user_id,
        hospital_id=membership.hospital_id,
        metadata={"document_id": str(document.id)},
    )
    await db.commit()
    return Response(status_code=204)


@router.delete(
    "/documents/{document_id}/purge",
    status_code=204,
    dependencies=[Depends(verify_csrf)],
)
async def purge_document(
    document_id: UUID,
    request: Request,
    membership: HospitalMembership = Depends(require_permission("document.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Permanently remove an archived document and its private source objects."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None or document.status != "archived":
        raise HTTPException(
            status_code=409, detail="Archive the document before permanent deletion"
        )
    versions = list(
        (
            await db.scalars(
                select(DocumentVersion).where(
                    DocumentVersion.hospital_id == membership.hospital_id,
                    DocumentVersion.document_id == document.id,
                )
            )
        ).all()
    )
    version_ids = [version.id for version in versions]
    storage_keys = [version.storage_key for version in versions]
    if version_ids:
        await db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.hospital_id == membership.hospital_id,
                DocumentChunk.document_version_id.in_(version_ids),
            )
        )
        await db.execute(
            delete(DocumentProcessingJob).where(
                DocumentProcessingJob.hospital_id == membership.hospital_id,
                DocumentProcessingJob.document_version_id.in_(version_ids),
            )
        )
        await db.execute(
            delete(DocumentVersion).where(
                DocumentVersion.hospital_id == membership.hospital_id,
                DocumentVersion.id.in_(version_ids),
            )
        )
    await db.delete(document)
    await record_audit(
        db,
        request,
        "document.purged",
        "success",
        actor_user_id=membership.user_id,
        hospital_id=membership.hospital_id,
        metadata={"document_id": str(document_id), "version_count": str(len(versions))},
    )
    storage: ObjectStorage = request.app.state.object_storage
    for key in storage_keys:
        try:
            await asyncio.to_thread(storage.delete, key)
        except Exception:
            logger.exception(
                "document_source_cleanup_failed", extra={"document_id": str(document_id)}
            )
            await db.rollback()
            raise HTTPException(
                status_code=503,
                detail="Document source cleanup is temporarily unavailable; retry purge",
            ) from None
    await db.commit()
    return Response(status_code=204)


@router.get("/documents/{document_id}/versions/{version_number}/content")
async def download_document_version(
    request: Request,
    document_id: UUID,
    version_number: int,
    membership: HospitalMembership = Depends(require_permission("document.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> StreamingResponse:
    """Download a current approved original after membership and KB grant checks."""

    db = require_database(db)
    await set_actor_context(db, membership.user_id)
    await set_hospital_context(db, membership.hospital_id)
    document = await _granted_document(db, membership, document_id)
    if document is None or document.status != "ready" or document.current_version != version_number:
        raise HTTPException(status_code=404, detail="Document not found")
    now = datetime.now(UTC)
    version = await db.scalar(
        select(DocumentVersion)
        .join(
            KnowledgeBase,
            (KnowledgeBase.id == document.knowledge_base_id)
            & (KnowledgeBase.hospital_id == DocumentVersion.hospital_id),
        )
        .where(
            DocumentVersion.hospital_id == membership.hospital_id,
            DocumentVersion.document_id == document.id,
            DocumentVersion.version_number == version_number,
            DocumentVersion.approval_status == "approved",
            KnowledgeBase.status == "active",
            DocumentVersion.effective_date.is_(None) | (DocumentVersion.effective_date <= now),
            DocumentVersion.expires_at.is_(None) | (DocumentVersion.expires_at > now),
        )
    )
    if version is None:
        raise HTTPException(status_code=404, detail="Approved document version not found")
    storage: ObjectStorage = request.app.state.object_storage
    try:
        content = await asyncio.to_thread(storage.read, version.storage_key)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Document content unavailable") from None
    return StreamingResponse(
        iter([content]),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{version.id.hex}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


async def _validate_and_scan(request: Request, file: UploadFile) -> ValidatedUpload:
    """Validate upload bytes and require a successful malware scan."""

    content = await file.read(request.app.state.settings.max_document_upload_bytes + 1)
    try:
        upload = validate_upload(
            file.filename or "", content, request.app.state.settings.max_document_upload_bytes
        )
    except UploadSafetyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        await scan_upload(
            upload.content,
            request.app.state.file_scanner,
            allow_unscanned=request.app.state.settings.allow_unscanned_uploads,
        )
    except MalwareDetected:
        raise HTTPException(
            status_code=422, detail="The uploaded file failed the safety scan."
        ) from None
    except ScannerUnavailable:
        raise HTTPException(
            status_code=503, detail="File safety scanning is unavailable."
        ) from None
    return upload


async def _granted_document(
    db: AsyncSession, membership: HospitalMembership, document_id: UUID
) -> Document | None:
    document = await db.scalar(
        select(Document).where(
            Document.hospital_id == membership.hospital_id,
            Document.id == document_id,
        )
    )
    if document is None or not await _has_knowledge_base_grant(
        db, membership.hospital_id, document.knowledge_base_id, membership.id
    ):
        return None
    return document


async def _version_job(
    db: AsyncSession, document: Document, version_number: int
) -> tuple[DocumentVersion | None, DocumentProcessingJob | None]:
    version = await db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.hospital_id == document.hospital_id,
            DocumentVersion.document_id == document.id,
            DocumentVersion.version_number == version_number,
        )
    )
    if version is None:
        return None, None
    job = await db.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.hospital_id == document.hospital_id,
            DocumentProcessingJob.document_version_id == version.id,
        )
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(1)
    )
    return version, job


async def _latest_version_job(
    db: AsyncSession, document: Document
) -> tuple[DocumentVersion | None, DocumentProcessingJob | None]:
    latest_version_number = await db.scalar(
        select(func.max(DocumentVersion.version_number)).where(
            DocumentVersion.hospital_id == document.hospital_id,
            DocumentVersion.document_id == document.id,
        )
    )
    if latest_version_number is None:
        return None, None
    return await _version_job(db, document, latest_version_number)


def _document_response(
    document: Document, version: DocumentVersion, job: DocumentProcessingJob
) -> DocumentResponse:
    return DocumentResponse(
        id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        title=document.title,
        category=document.category,
        description=document.description,
        status=document.status,
        current_version=document.current_version,
        created_at=document.created_at,
        processing_status=job.status,
        safe_error_code=job.safe_error_code,
        version=DocumentVersionResponse(
            version_number=version.version_number,
            original_filename=version.original_filename,
            media_type=version.media_type,
            size_bytes=version.size_bytes,
            sha256=version.sha256,
            approval_status=version.approval_status,
            source_organization=version.source_organization,
            author_department=version.author_department,
            effective_date=version.effective_date,
            review_date=version.review_date,
            expires_at=version.expires_at,
            uploaded_at=version.uploaded_at,
            processing_status=job.status,
            safe_error_code=job.safe_error_code,
        ),
    )


def _version_response(
    version: DocumentVersion, job: DocumentProcessingJob
) -> DocumentVersionResponse:
    return DocumentVersionResponse(
        version_number=version.version_number,
        original_filename=version.original_filename,
        media_type=version.media_type,
        size_bytes=version.size_bytes,
        sha256=version.sha256,
        approval_status=version.approval_status,
        source_organization=version.source_organization,
        author_department=version.author_department,
        effective_date=version.effective_date,
        review_date=version.review_date,
        expires_at=version.expires_at,
        uploaded_at=version.uploaded_at,
        processing_status=job.status,
        safe_error_code=job.safe_error_code,
    )
