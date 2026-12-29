"""Temporary tenant and restricted control library in the caller's transaction."""

import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import set_actor_context, set_hospital_context
from app.rag.service import RagService

from .dataset import TOPICS, passage


async def seed(
    session: AsyncSession,
    service: RagService,
    references: list[str] | None = None,
    *,
    extended: bool = False,
    parents: list[str | None] | None = None,
) -> tuple[UUID, UUID, UUID, UUID, dict[UUID, int]]:
    connection = await session.connection()
    hospital_id, user_id, membership_id = uuid4(), uuid4(), uuid4()
    granted_kb, ungranted_kb = uuid4(), uuid4()
    granted_doc, denied_doc = uuid4(), uuid4()
    granted_version, denied_version = uuid4(), uuid4()
    await connection.execute(
        text("INSERT INTO hospitals (id, name) VALUES (:id, :name)"),
        {"id": hospital_id, "name": f"Retrieval test {hospital_id}"},
    )
    await connection.execute(
        text("INSERT INTO users (id, email, status) VALUES (:id, :email, 'active')"),
        {"id": user_id, "email": f"{user_id}@retrieval-test.invalid"},
    )
    await set_actor_context(session, user_id)
    await set_hospital_context(session, hospital_id)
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

    alternate, expired = uuid4(), uuid4()
    if extended:
        for version, title, retired in [
            (alternate, "Second reference", False),
            (expired, "Expired reference", True),
        ]:
            doc = uuid4()
            await connection.execute(
                text("""
                INSERT INTO documents (id,hospital_id,knowledge_base_id,title,
                    category,status,current_version,created_by_user_id)
                VALUES (:id,:hospital,:kb,:title,'test','ready',1,:actor)
            """),
                dict(id=doc, hospital=hospital_id, kb=granted_kb, title=title, actor=user_id),
            )
            await connection.execute(
                text("""
                INSERT INTO document_versions (id,hospital_id,document_id,
                    version_number,original_filename,
                    media_type,size_bytes,sha256,storage_key,approval_status,
                    uploaded_by_user_id,expires_at)
                VALUES (:id,:hospital,:doc,1,'source.txt','text/plain',5,
                    repeat('b',64),:storage,'approved',:actor,
                    CASE WHEN :expired THEN now() - interval '1 day' ELSE NULL END)
            """),
                dict(
                    id=version,
                    hospital=hospital_id,
                    doc=doc,
                    storage=f"{hospital_id.hex}/{version.hex}",
                    actor=user_id,
                    expired=retired,
                ),
            )

    granted = references if references is not None else [passage(i) for i in range(len(TOPICS))]
    passages = granted + ["Restricted archive room Z999."]
    versions = [alternate if extended and i % 2 else granted_version for i in range(len(granted))]
    versions.append(denied_version)
    if extended:
        passages.append("REF90 retired annex meets in room Z190.")
        versions.append(expired)
    vectors = service.embedder.embed(passages, input_type="passage")
    prefix = uuid4().int & ~0xFFFF
    ids = {UUID(int=prefix + i): i for i in range(len(passages))}
    await session.execute(
        text("""
        INSERT INTO document_chunks
        (id,hospital_id,document_version_id,chunk_index,content,parent_content,embedding,
                    embedding_model,embedding_revision)
        VALUES (:id,:hospital,:version,:i,:content,:parent,CAST(:vector AS vector),:model,:revision)
    """),
        [
            dict(
                id=key,
                hospital=hospital_id,
                version=versions[i],
                i=i,
                content=passages[i],
                parent=parents[i] if parents is not None and i < len(granted) else None,
                vector=json.dumps(vectors[i]),
                model=service.settings.embedding_model_name,
                revision=service.settings.embedding_model_revision,
            )
            for key, i in ids.items()
        ],
    )
    return hospital_id, membership_id, granted_kb, ungranted_kb, ids
