"""Multi-source coverage, contradiction handling and tuning isolation."""

import asyncio
import os
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.rag.generation import GroundedModelOutput
from app.rag.grounding import CONFLICT, INSUFFICIENT, verify
from app.rag.schemas import ChatClaim
from scripts.rag_eval.quality import FixtureEmbeddings, RoomSelector, choose, experiment


def source(line: str) -> dict[str, str]:
    return {"chunk_id": str(uuid4()), "text": line}


def claim(item: dict[str, str]) -> ChatClaim:
    return ChatClaim(chunk_id=UUID(item["chunk_id"]), quote=item["text"])


def test_compare_requires_both_codes() -> None:
    items = [source("SOP-42 lists two rooms."), source("SOP-43 lists three rooms.")]
    question = "Compare SOP-42 and sop-43."
    output = GroundedModelOutput(status="answered", claims=[claim(items[0])])
    assert verify(output, items, question=question) == INSUFFICIENT
    output.claims.append(claim(items[1]))
    assert verify(output, items, question=question) is None


@pytest.mark.parametrize("other", ["Z101", "A100"])
def test_location_conflict_even_if_model_picks_one(other: str) -> None:
    items = [source("Training meets in room Z100."), source(f"Training meets in room {other}.")]
    output = GroundedModelOutput(status="answered", claims=[claim(items[0])])
    assert verify(output, items) == CONFLICT
    assert verify(output, [items[0], source("Orientation meets in room Z101.")]) is None


def test_selector_needs_all_topics_and_rejects_conflicts() -> None:
    items = [
        source("REF40 writing meets in room Z101."),
        source("REF41 reading meets in room Z102."),
    ]

    def select(rows: list[dict[str, str]]) -> GroundedModelOutput:
        return asyncio.run(
            RoomSelector().generate(
                question="Rooms for reading and writing?", locale="en", evidence=rows
            )
        )

    assert select(items).claims == [claim(items[1]), claim(items[0])]
    assert select(items[:1]).status == "abstained"
    assert select(items + [source("REF41 reading meets in room Z104.")]).status == "conflict"


def test_tuning_ignores_holdout_and_requires_safety() -> None:
    def row(cutoff: float, success: float, errors: float = 0) -> dict:
        return dict(
            cutoff=cutoff,
            splits=dict(
                tune=dict(task_success=success, false_answer=errors),
                safety=dict(status_correct=1),
                holdout=dict(task_success=1 - success),
            ),
        )

    candidates = [row(0.1, 1, 0.1), row(0.2, 0.8), row(0.3, 0.7), row(0.4, 0.8)]
    assert choose(candidates)["cutoff"] == 0.4
    with pytest.raises(ValueError):
        choose(candidates[:1])


def test_batched_queries_restricted_to_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        app_env="test",
        embedding_model_name="fixture:free",
        openrouter_base_url="https://openrouter.ai/api/v1",
    )
    adapter = FixtureEmbeddings(settings)
    calls = []

    def fake(texts: list[str], *, input_type: str) -> list[list[float]]:
        calls.append(input_type)
        return [[float(i)] for i in range(len(texts))]

    monkeypatch.setattr(adapter.provider, "embed", fake)
    try:
        with pytest.raises(ValueError):
            adapter.embed(["non-fixture query"], input_type="query")
        assert not calls
        for _ in range(2):
            assert adapter.embed([adapter.queries[1]], input_type="query") == [[1.0]]
        assert calls == ["query"]
    finally:
        adapter.close()
    assert not adapter.vectors
    settings.embedding_model_name = "paid-model"
    with pytest.raises(ValueError):
        FixtureEmbeddings(settings)


def test_quality_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    if not os.getenv("MEDICAL_RAG_TEST_DATABASE_URL"):
        pytest.skip("Needs an isolated migrated database")
    monkeypatch.setenv("RAG_TOP_K", "8")
    monkeypatch.setenv("RAG_CANDIDATE_LIMIT", "40")
    monkeypatch.setenv("RAG_MIN_RRF_SCORE", "0.01")
    monkeypatch.setenv("RAG_RRF_K", "60")
    report = asyncio.run(experiment(False))
    best = next(row for row in report["runs"] if row["cutoff"] == report["selected_cutoff"])
    assert best["categories"]["multiple"]["room_exact"] == 1
    assert best["categories"]["same_document"]["room_exact"] == 1
    assert best["splits"]["holdout"]["task_success"] >= 0.8667
    assert best["splits"]["holdout"]["false_answer"] == 0
