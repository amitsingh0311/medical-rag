"""Contract tests for the synthetic evaluation dataset and metric denominators."""

import asyncio
import json
import os

import pytest

from scripts.rag_eval.__main__ import run
from scripts.rag_eval.compare import BASELINE, regressions, render
from scripts.rag_eval.dataset import Case, cases, reference
from scripts.rag_eval.metrics import score, summary


def test_split_has_no_shared_gold_passages() -> None:
    data = cases()
    assert len({c.key for c in data}) == len(data) == 144
    tuning = {i for c in data if c.split == "tune" for i in c.expected}
    held = {i for c in data if c.split == "holdout" for i in c.expected}
    assert tuning == set(range(12))
    assert held == set(range(12, 20))


def test_partial_recall_and_unsupported_room() -> None:
    case = Case("example", "tune", "multiple", "Which rooms?", (1, 2))
    row = score(case, [0, 2, 3, 4, 5, 1], [2, 3], [2, 3], "answered", {1, 2}, 7)
    for name in (
        "recall5",
        "mrr",
        "context_recall",
        "citation_precision",
        "citation_recall",
        "room_support",
    ):
        assert row[name] == 0.5
    assert row["room_exact"] == 1


def test_abstentions_do_not_inflate_precision() -> None:
    a = Case("a", "holdout", "direct", "Where?", (1,))
    b = Case("b", "holdout", "missing", "When?", (), "abstained")
    report = summary(
        [score(a, [], [], [], "abstained", set(), 1), score(b, [], [], [], "abstained", set(), 30)]
    )
    assert report["citation_precision"] is None
    assert report["recall5"] == report["false_answer"] == 0
    assert report["false_abstention"] == 1
    assert report["status_correct"] == 0.5
    assert report["p95_ms"] == 30


def test_never_fall_back_to_application_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEDICAL_RAG_TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="MEDICAL_RAG_TEST_DATABASE_URL"):
        asyncio.run(run(False, [0.5]))


def test_offline_evaluation_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    if not os.getenv("MEDICAL_RAG_TEST_DATABASE_URL"):
        pytest.skip("Needs a migrated isolated database")
    monkeypatch.setenv("RAG_RERANKER_DIR", "")
    monkeypatch.setenv("RAG_ADVANCED_RETRIEVAL", "false")
    monkeypatch.setenv("RAG_TOP_K", "8")
    monkeypatch.setenv("RAG_CANDIDATE_LIMIT", "40")
    monkeypatch.setenv("RAG_RRF_K", "60")
    monkeypatch.setenv("RAG_MIN_RRF_SCORE", "0.01")
    result = asyncio.run(run(False, [0.5]))
    assert result["mode"] == "offline"
    metrics = result["runs"][0]["splits"]
    assert metrics["safety"]["status_correct"] == 1
    assert metrics["holdout"]["recall5"] == 0.825
    assert metrics["holdout"]["false_answer"] == 0
    assert "offline-placeholder" not in json.dumps(result)


def test_extended_labels_and_splits() -> None:
    data = cases(extended=True)
    assert len({c.key for c in data}) == len(data) == 151
    for c in data:
        label = reference(c)
        if c.category in {"multiple", "same_document"}:
            assert len(label["expected_document_ids"]) == (2 if c.category == "multiple" else 1)
        assert all((i < 12) == (c.split == "tune") for i in c.expected)
        assert bool(label["expected_answer"]) == (c.status == "answered")


def test_supported_but_wrong_answer() -> None:
    case = cases()[0]
    row = score(case, [1, 0], [1, 0], [1], "answered", {1}, 1)
    assert row["precision5"] == 0.2
    assert row["context_precision"] == 0.5
    assert row["room_support"] == 1
    assert row["task_success"] == row["answer_precision"] == row["unsupported_fact_rate"] == 0
    metrics = summary([row])
    assert metrics["denominators"]["abstention_accuracy"] == 0
    entry = dict(rows=[row], cutoff=0.5, splits={"tune": metrics, "holdout": metrics})
    html = render([dict(advanced=False, runs=[entry])], [])
    assert case.question in html and "n/a" in html and "Standard 0.5" in html


def test_check_missing_and_degraded_metrics() -> None:
    baseline = dict(task_success=0.7, recall5=0.8, room_exact=0.6, abstention_accuracy=1)
    assert not regressions(baseline, baseline)
    assert regressions(baseline, dict(baseline, recall5=0.7, room_exact=None)) == [
        "recall5",
        "room_exact",
    ]


def test_offline_comparison_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    if not os.getenv("MEDICAL_RAG_TEST_DATABASE_URL"):
        pytest.skip("Needs a migrated isolated database")
    monkeypatch.setenv("RAG_TOP_K", "8")
    monkeypatch.setenv("RAG_CANDIDATE_LIMIT", "40")
    monkeypatch.setenv("RAG_RRF_K", "60")
    monkeypatch.setenv("RAG_MIN_RRF_SCORE", "0.01")
    result = asyncio.run(run(False, [0.5], comparison=True))
    assert result["dataset"] == "synthetic-rooms-v2"
    assert result["advanced"] and not result["reranker"]
    entry = result["runs"][0]
    assert len(entry["rows"]) == 151
    assert entry["categories"]["outdated"]["abstention_accuracy"] == 1
    assert not regressions(BASELINE, entry["splits"]["holdout"])
