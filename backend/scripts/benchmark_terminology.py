"""Isolate keyword ranking using tied, synthetic dense scores in PostgreSQL."""

import asyncio
import json
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.rag.query import plan_search
from app.rag.retrieval import retrieve_authorized_chunks
from app.rag.service import RagService
from scripts.rag_eval.fixture import seed

PAIRS = (
    ("Training calendar", "Training calendar"),
    ("SOP-ICU-023", "SOP-ICU-023"),
    ("Laboratory schedule", "Laboratory schedule"),
    ("Chronic kidney disease screening", "CKD screening"),
    ("AKI monitoring", "Acute kidney injury monitoring"),
    ("Hypertension guidelines", "Where can I find HTN guidelines?"),
    ("Intensive care unit training", "ICU training"),
    ("Standard operating procedure archive", "SOP archive"),
    ("Electrocardiogram workshop", "ECG workshop"),
    ("ECG orientation", "EKG orientation"),
    ("Kidney training manual", "Renal training manual"),
    ("SOP-ICU-042", "Find SOP‑ICU‑042 document"),
    ("Visitor registration", "What does the policy say about visitor registration?"),
)


class TiedVectors:
    def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    def close(self) -> None:
        pass


async def compare(session: AsyncSession) -> dict[str, dict[str, int]]:
    if await session.scalar(
        text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
    ):
        raise RuntimeError("Use the restricted test runtime role")
    settings = Settings()
    if settings.app_env not in ("development", "test"):
        raise RuntimeError("Development or test only")
    settings.embedding_model_name = "synthetic-ties"
    service = RagService(settings, embedder=TiedVectors())
    try:
        hospital, member, kb, denied, ids = await seed(session, service, [p for p, _ in PAIRS])
    finally:
        await service.close()
    report = {}
    for advanced in (False, True):
        counts = dict(total=len(PAIRS), keyword_hits=0, top1=0, top5=0)
        for target, (_, question) in enumerate(PAIRS):
            plan = plan_search(
                question, advanced=advanced, candidate_limit=40, top_k=8, keyword_weight=1.5
            )
            hits = await retrieve_authorized_chunks(
                session,
                hospital_id=hospital,
                membership_id=member,
                knowledge_base_ids=[kb, denied],
                query_text=plan.text,
                query_embedding=[1.0, 0.0],
                embedding_model=settings.embedding_model_name,
                embedding_revision=settings.embedding_model_revision,
                candidate_limit=plan.candidates,
                keyword_variants=plan.variants,
                keyword_weight=plan.keyword_weight,
            )
            if any(h.knowledge_base_id != kb for h in hits):
                raise RuntimeError("Unauthorized hit")
            positions = [ids[h.chunk_id] for h in hits]
            counts["top1"] += int(target in positions[:1])
            counts["top5"] += int(target in positions[:5])
            counts["keyword_hits"] += int(
                any(ids[h.chunk_id] == target and h.keyword_rank for h in hits)
            )
        report["advanced" if advanced else "baseline"] = counts
    return report


async def main() -> None:
    engine = create_async_engine(os.environ["MEDICAL_RAG_TEST_DATABASE_URL"], hide_parameters=True)
    try:
        async with AsyncSession(engine) as session:
            print(json.dumps(await compare(session), indent=2))
            await session.rollback()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
