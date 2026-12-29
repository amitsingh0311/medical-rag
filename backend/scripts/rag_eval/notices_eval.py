"""Local-only notice retrieval calibration. Run against migrated disposable PostgreSQL."""

import asyncio
import json
import os
from itertools import product
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.minilm import LOCAL_MODEL, REVISION
from app.documents.chunking import structured_chunks
from app.documents.processing import TextBlock
from app.rag.query import plan_search
from app.rag.rerank import LocalCrossEncoder
from app.rag.retrieval import retrieve_authorized_chunks
from app.rag.safety import QuestionClass, classify_question
from app.rag.schemas import ChatRequest
from app.rag.service import RagService
from scripts.rag_eval.fixture import seed
from scripts.rag_eval.notices import HOLDOUT, TUNE, Fact

ROOT = Path(__file__).resolve().parents[3]
RERANK = ROOT / "var/rerank-models/minilm-233902d"


async def evaluate(
    db: AsyncSession,
    service: RagService,
    rows: list[Fact],
    topics: bool,
    scorer: LocalCrossEncoder,
    grid: list[tuple[float, float, bool]],
    answers: bool,
) -> list[dict[str, Any]]:
    blocks = [
        TextBlock("\n".join(r.text for r in rows[i : i + 4]), page_number=i // 4 + 1)
        for i in range(0, len(rows), 4)
    ]
    chunks = structured_chunks(blocks, topic_lines=topics)
    h, m, k, _, ids = await seed(
        db, service, [c.content for c in chunks], parents=[c.parent_content for c in chunks]
    )
    stats = [
        dict(
            topics=topics,
            weight=w,
            floor=f,
            rerank=r,
            screened=0,
            first=0,
            found=0,
            negative_hits=0,
            direct=0,
            paraphrase=0,
            correct_abstentions=0,
            wrong_answers=0,
        )
        for w, f, r in grid
    ]
    s = service.settings
    for row in rows:
        for kind, q in zip(("direct", "paraphrase", "missing"), row[1:], strict=True):
            plan = plan_search(q, advanced=True, candidate_limit=40, top_k=8, keyword_weight=1)
            if classify_question(plan.text).classification != QuestionClass.KNOWLEDGE_LOOKUP:
                for entry in stats:
                    entry["screened"] += 1
                if answers:
                    result = await service.answer(
                        ChatRequest(question=q, knowledge_base_ids=[k]),
                        session=db,
                        hospital_id=h,
                        membership_id=m,
                    )
                    assert result.status != "answered" and not result.citations
                continue
            vector = service.embedder.embed([plan.text], input_type="query")[0]
            rankings = {}
            scores = {}
            for entry in stats:
                w = entry["weight"]
                if w not in rankings:
                    rankings[w] = await retrieve_authorized_chunks(
                        db,
                        hospital_id=h,
                        membership_id=m,
                        knowledge_base_ids=[k],
                        query_text=plan.text,
                        keyword_variants=plan.variants,
                        keyword_weight=w,
                        query_embedding=vector,
                        embedding_model=LOCAL_MODEL,
                        embedding_revision=REVISION,
                        limit=20,
                        candidate_limit=40,
                        rrf_k=60,
                    )
                pool = rankings[w][: 20 if entry["rerank"] else 8]
                hits = [
                    x for x in pool if x.cosine_similarity >= entry["floor"] and x.rrf_score >= 0.01
                ]
                if entry["rerank"] and hits:
                    unseen = [x for x in hits if x.chunk_id not in scores]
                    if unseen:
                        scores.update(
                            zip(
                                (x.chunk_id for x in unseen),
                                scorer.score(q, [x.content for x in unseen]),
                                strict=True,
                            )
                        )
                    hits.sort(key=lambda x: -scores[x.chunk_id])
                if kind == "missing":
                    entry["negative_hits"] += bool(hits)
                else:
                    entry["first"] += int(bool(hits) and row.text in hits[0].content)
                    entry["found"] += any(row.text in x.content for x in hits[:8])
                if answers:
                    assert w == 1 and not entry["rerank"]
                    s.rag_min_cosine_similarity = 0.5
                    s.rag_notice_floor = entry["floor"] if topics else None
                    result = await service.answer(
                        ChatRequest(question=q, knowledge_base_ids=[k]),
                        session=db,
                        hospital_id=h,
                        membership_id=m,
                    )
                    if result.status == "answered":
                        if (
                            kind != "missing"
                            and result.answer == row.text
                            and len(result.citations) == 1
                            and ids[result.citations[0].chunk_id] < len(chunks)
                            and row.text in chunks[ids[result.citations[0].chunk_id]].content
                        ):
                            entry[kind] += 1
                        else:
                            entry["wrong_answers"] += 1
                    elif (
                        kind == "missing" and result.status == "abstained" and not result.citations
                    ):
                        entry["correct_abstentions"] += 1
    return stats


async def main() -> None:
    engine = create_async_engine(os.environ["MEDICAL_RAG_TEST_DATABASE_URL"])
    service = RagService(
        Settings(
            app_env="test",
            openrouter_api_key=None,
            rag_answer_mode="local",
            embedding_model_name=LOCAL_MODEL,
            embedding_dimensions=384,
            embedding_model_revision=REVISION,
            rag_advanced_retrieval=True,
            rag_reranker_dir="",
            rag_top_k=8,
            rag_candidate_limit=40,
            rag_min_rrf_score=0.01,
            rag_rrf_k=60,
        )
    )
    scorer = LocalCrossEncoder(str(RERANK))
    try:
        async with AsyncSession(engine) as db:
            grid = list(product([1.0, 0.5, 2.0], [0.5, 0.35, 0.6], [False, True]))
            tune = []
            for split in (False, True):
                tune += await evaluate(db, service, TUNE, split, scorer, grid, False)
            # General keyword weights and cross-encoder are diagnostic ablations only.
            eligible = [r for r in tune if r["weight"] == 1 and not r["rerank"]]
            best = max(
                eligible, key=lambda r: (r["found"] - r["negative_hits"], r["first"], r["floor"])
            )
            report = {
                "tuning": [
                    {
                        k: v
                        for k, v in r.items()
                        if k not in ("direct", "paraphrase", "correct_abstentions", "wrong_answers")
                    }
                    for r in tune
                ]
            }
            for name, split, floor in [
                ("baseline", False, 0.5),
                ("selected", best["topics"], best["floor"]),
            ]:
                report[name] = (
                    await evaluate(db, service, HOLDOUT, split, scorer, [(1.0, floor, False)], True)
                )[0]
                print(name, report[name])
            (ROOT / "docs/NOTICE_EVALUATION.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf8"
            )
    finally:
        await service.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
