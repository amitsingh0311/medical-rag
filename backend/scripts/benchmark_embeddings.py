"""Evaluate configured embeddings on approved, non-PHI JSONL judgments.

Corpus JSONL: {"id": "stable-id", "text": "approved reference passage"}
Queries JSONL: {"query": "...", "relevant_ids": ["stable-id"]}

Only aggregate metrics and model metadata are written; source text and queries are never emitted.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.documents.embeddings import LOCAL_MODEL, LocalEncoder, create_embedder
from app.documents.processing import OpenRouterEmbeddingAdapter

OPENROUTER_FREE_DAILY_REQUEST_LIMIT = 50


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {number}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"Expected JSON object on line {number}")
            rows.append(value)
    return rows


def validate(
    corpus: list[dict[str, Any]], queries: list[dict[str, Any]]
) -> tuple[list[str], list[str], list[tuple[str, list[str]]]]:
    ids: list[str] = []
    texts: list[str] = []
    for row in corpus:
        identifier, text = row.get("id"), row.get("text")
        if (
            not isinstance(identifier, str)
            or not identifier
            or not isinstance(text, str)
            or not text.strip()
        ):
            raise ValueError("Each corpus row requires nonempty string id and text fields")
        ids.append(identifier)
        texts.append(text)
    if len(set(ids)) != len(ids) or not ids:
        raise ValueError("Corpus IDs must be unique and corpus cannot be empty")
    query_texts: list[str] = []
    relevance: list[list[str]] = []
    id_set = set(ids)
    for row in queries:
        query = row.get("query")
        relevant = row.get("relevant_ids")
        if (
            not isinstance(query, str)
            or not query.strip()
            or not isinstance(relevant, list)
            or not relevant
        ):
            raise ValueError("Each query row requires a query and nonempty relevant_ids list")
        if any(not isinstance(item, str) or item not in id_set for item in relevant):
            raise ValueError("Every relevant ID must exist in the corpus")
        query_texts.append(query)
        relevance.append(relevant)
    if not query_texts:
        raise ValueError("Query judgments cannot be empty")
    return ids, texts, list(zip(query_texts, relevance, strict=True))


def keyword_scores(query: str, passages: list[str]) -> list[float]:
    tokens = set(re.findall(r"[\w-]+", query.casefold()))
    return [float(len(tokens & set(re.findall(r"[\w-]+", text.casefold())))) for text in passages]


def embedding_scores(
    adapter: LocalEncoder | OpenRouterEmbeddingAdapter, queries: list[str], passages: list[str]
) -> tuple[list[list[float]], str, int]:
    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Install backend[dev] to run model benchmarks") from exc

    query_vectors = adapter.embed(queries, input_type="query")
    passage_vectors = adapter.embed(passages, input_type="passage")
    if len(query_vectors) != len(queries) or len(passage_vectors) != len(passages):
        raise ValueError("Embedding response count does not match its inputs")
    if not query_vectors or not passage_vectors:
        raise ValueError("Embedding benchmark inputs cannot be empty")
    if any(len(vector) != adapter.dimensions for vector in [*query_vectors, *passage_vectors]):
        raise ValueError("Embedding dimensions do not match the configured model dimensions")

    query_matrix = np.asarray(query_vectors, dtype=np.float32)
    passage_matrix = np.asarray(passage_vectors, dtype=np.float32)
    query_norms = np.linalg.norm(query_matrix, axis=1, keepdims=True)
    passage_norms = np.linalg.norm(passage_matrix, axis=1, keepdims=True)
    if np.any(query_norms == 0) or np.any(passage_norms == 0):
        raise ValueError("Embedding model returned a zero vector")
    scores = (query_matrix / query_norms) @ (passage_matrix / passage_norms).T
    if not np.isfinite(scores).all():
        raise ValueError("Model returned non-finite scores")
    return scores.tolist(), adapter.resolved_model, adapter.dimensions


def metrics(
    scores: list[list[float]], ids: list[str], relevance: list[list[str]], ks: tuple[int, ...]
) -> dict[str, float]:
    recall = {k: 0.0 for k in ks}
    reciprocal_rank = 0.0
    for row, relevant in zip(scores, relevance, strict=True):
        order = sorted(range(len(ids)), key=lambda index: (-float(row[index]), ids[index]))
        relevant_set = set(relevant)
        for k in ks:
            recall[k] += len(relevant_set & {ids[index] for index in order[:k]}) / len(relevant_set)
        rank = next(
            (position for position, index in enumerate(order, 1) if ids[index] in relevant_set),
            None,
        )
        if rank is not None:
            reciprocal_rank += 1 / rank
    result = {f"recall_at_{k}": round(total / len(relevance), 6) for k, total in recall.items()}
    result["mrr"] = round(reciprocal_rank / len(relevance), 6)
    return result


def reciprocal_rank_fusion_scores(
    dense_scores: list[list[float]],
    keyword_score_rows: list[list[float]],
    ids: list[str],
    *,
    rrf_k: int = 60,
) -> list[list[float]]:
    """Build metric-compatible scores using dense and lexical candidate ranks.

    This offline benchmark approximates PostgreSQL full-text ranks with keyword overlap;
    the database integration test separately checks the production SQL path.
    """

    if rrf_k < 1 or len(dense_scores) != len(keyword_score_rows):
        raise ValueError("RRF requires matching score rows and a positive k")
    fused_rows: list[list[float]] = []
    for dense_row, keyword_row in zip(dense_scores, keyword_score_rows, strict=True):
        if len(dense_row) != len(ids) or len(keyword_row) != len(ids):
            raise ValueError("Every score row must match the corpus length")
        dense_order = sorted(range(len(ids)), key=lambda index: (-dense_row[index], ids[index]))
        keyword_order = sorted(range(len(ids)), key=lambda index: (-keyword_row[index], ids[index]))
        fused = [0.0] * len(ids)
        for rank, index in enumerate(dense_order, start=1):
            fused[index] += 1 / (rrf_k + rank)
        for rank, index in enumerate(keyword_order, start=1):
            fused[index] += 1 / (rrf_k + rank)
        fused_rows.append(fused)
    return fused_rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="Public/non-PHI corpus JSONL")
    parser.add_argument("--queries", type=Path, required=True, help="Reviewed judgments JSONL")
    parser.add_argument("--output", type=Path, help="Optional aggregate-only JSON report")
    args = parser.parse_args()
    adapter: LocalEncoder | OpenRouterEmbeddingAdapter | None = None
    try:
        ids, passages, pairs = validate(load_jsonl(args.corpus), load_jsonl(args.queries))
        query_texts = [query for query, _ in pairs]
        relevance = [relevant for _, relevant in pairs]
        settings = get_settings()
        request_count = (
            1
            + (len(query_texts) + settings.embedding_batch_size - 1)
            // settings.embedding_batch_size
        )
        request_count += (
            len(passages) + settings.embedding_batch_size - 1
        ) // settings.embedding_batch_size
        local = settings.embedding_model_name == LOCAL_MODEL
        if local:
            request_count = 0
        if request_count > OPENROUTER_FREE_DAILY_REQUEST_LIMIT:
            raise ValueError(
                "Benchmark exceeds the OpenRouter free endpoint daily request limit; "
                "use a smaller approved benchmark split"
            )
        adapter = (
            create_embedder(settings)
            if local
            else OpenRouterEmbeddingAdapter(
                model_name=settings.embedding_model_name,
                revision=settings.embedding_model_revision,
                api_key=settings.openrouter_api_key,
                base_url=settings.openrouter_base_url,
                dimensions=settings.embedding_dimensions,
                batch_size=settings.embedding_batch_size,
                min_request_interval_seconds=settings.embedding_min_request_interval_seconds,
                timeout_seconds=settings.embedding_request_timeout_seconds,
            )
        )

        # One public passage request serves as the live API smoke check before the full run.
        smoke_vectors = adapter.embed([passages[0]], input_type="passage")
        if len(smoke_vectors) != 1 or len(smoke_vectors[0]) != settings.embedding_dimensions:
            raise ValueError("OpenRouter smoke response does not match configured dimensions")

        embedding, resolved_model, dimensions = embedding_scores(adapter, query_texts, passages)
        lexical = [keyword_scores(query, passages) for query in query_texts]
        hybrid = reciprocal_rank_fusion_scores(embedding, lexical, ids, rrf_k=settings.rag_rrf_k)
        reports: dict[str, Any] = {
            "corpus_passages": len(ids),
            "judged_queries": len(query_texts),
            "api_requests": request_count,
            "metrics": {
                "keyword_overlap": metrics(lexical, ids, relevance, (1, 3)),
                ("local_embedding" if local else "openrouter_embedding"): metrics(
                    embedding, ids, relevance, (1, 3)
                ),
                "hybrid_rrf_approximation": metrics(hybrid, ids, relevance, (1, 3)),
            },
            "retrieval": {
                "fusion": "reciprocal_rank_fusion",
                "rrf_k": settings.rag_rrf_k,
                "lexical_ranker": "keyword_overlap_approximation",
                "note": "Offline lexical rankings approximate PostgreSQL full-text ranking.",
            },
            "model": {
                "provider": "local" if local else "openrouter",
                "requested_model": settings.embedding_model_name,
                "resolved_model": resolved_model,
                "revision": settings.embedding_model_revision,
                "dimensions": dimensions,
                "input_types": {"queries": "query", "passages": "passage"},
            },
        }
        rendered = json.dumps(reports, indent=2, sort_keys=True)
        if args.output:
            args.output.write_text(rendered + "\n", encoding="utf-8")
        print(rendered)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Benchmark could not run: {exc}", file=sys.stderr)
        return 2
    finally:
        if adapter is not None:
            adapter.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
