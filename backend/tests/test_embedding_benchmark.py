"""Metric and validation checks for the approved-corpus benchmark runner."""

import json
import sys

import pytest

from scripts import benchmark_embeddings
from scripts.benchmark_embeddings import metrics, reciprocal_rank_fusion_scores, validate


def test_benchmark_validates_judgments_and_computes_retrieval_metrics() -> None:
    corpus = [{"id": "a", "text": "approved passage"}, {"id": "b", "text": "another passage"}]
    queries = [{"query": "question", "relevant_ids": ["b"]}]
    ids, passages, pairs = validate(corpus, queries)
    assert ids == ["a", "b"]
    assert passages == ["approved passage", "another passage"]
    assert metrics([[0.2, 0.8]], ids, [["b"]], (1, 2)) == {
        "recall_at_1": 1.0,
        "recall_at_2": 1.0,
        "mrr": 1.0,
    }
    assert pairs == [("question", ["b"])]


def test_benchmark_rejects_unknown_relevant_id() -> None:
    with pytest.raises(ValueError, match="relevant ID"):
        validate(
            [{"id": "a", "text": "approved passage"}],
            [{"query": "question", "relevant_ids": ["b"]}],
        )


def test_hybrid_rrf_benchmark_fuses_dense_and_lexical_rankings() -> None:
    ids = ["dense-only", "shared", "lexical-only"]
    fused = reciprocal_rank_fusion_scores([[0.8, 0.9, 0.1]], [[0.0, 1.0, 0.9]], ids, rrf_k=1)
    # The shared result ranks highly in both lists and should lead the fused ranking.
    assert max(range(3), key=lambda index: fused[0][index]) == 1
    assert metrics(fused, ids, [["shared"]], (1,)) == {
        "recall_at_1": 1.0,
        "mrr": 1.0,
    }


def test_benchmark_report_records_resolved_model_dimensions(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus_path = tmp_path / "corpus.jsonl"
    corpus_path.write_text('{"id":"a","text":"approved passage"}\n', encoding="utf-8")
    queries_path = tmp_path / "queries.jsonl"
    queries_path.write_text('{"query":"question","relevant_ids":["a"]}\n', encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["benchmark_embeddings.py", "--corpus", str(corpus_path), "--queries", str(queries_path)],
    )

    class FakeAdapter:
        model_name = "nvidia/nemotron-3.5-embed-1b:free"
        revision = "20261021"
        resolved_model = "nvidia/nemotron-3.5-embed-1b:free"
        dimensions = 2

        def __init__(self, **_kwargs: object) -> None:
            pass

        def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        def close(self) -> None:
            pass

    monkeypatch.setattr(benchmark_embeddings, "OpenRouterEmbeddingAdapter", FakeAdapter)
    monkeypatch.setattr(
        benchmark_embeddings,
        "get_settings",
        lambda: type(
            "S",
            (),
            {
                "embedding_model_name": "nvidia/nemotron-3.5-embed-1b:free",
                "embedding_model_revision": "20261021",
                "openrouter_api_key": None,
                "openrouter_base_url": "https://openrouter.ai/api/v1",
                "embedding_dimensions": 2,
                "embedding_batch_size": 128,
                "embedding_min_request_interval_seconds": 3.25,
                "embedding_request_timeout_seconds": 60,
                "rag_rrf_k": 60,
            },
        )(),
    )
    assert benchmark_embeddings.main() == 0

    report = json.loads(capsys.readouterr().out)
    assert report["model"]["dimensions"] == 2
    assert report["model"]["requested_model"] == "nvidia/nemotron-3.5-embed-1b:free"
    assert report["metrics"]["openrouter_embedding"]["mrr"] == 1.0
    assert "hybrid_rrf_approximation" in report["metrics"]
