"""Tune synthetic extractive coverage without changing application thresholds."""

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.config import Settings
from app.documents.processing import DocumentProcessingError, OpenRouterEmbeddingAdapter
from app.rag.generation import GroundedModelOutput
from app.rag.query import plan_search
from app.rag.schemas import ChatClaim

from .__main__ import run
from .dataset import cases

CUTOFFS = [0.2, 0.3, 0.4, 0.5, 0.6, 0.7]


class RoomSelector:
    """Synthetic format only. Match subjects from the supplied evidence without gold labels."""

    resolved_model = "room-coverage-v1"

    async def generate(
        self, *, question: str, locale: str, evidence: list[dict[str, str]]
    ) -> GroundedModelOutput:
        text = question.casefold().strip(" ?.!")
        text = re.sub(r"^(?:which rooms? hosts? (?:the )?|rooms for |where is the )", "", text)
        text = (
            re.sub(r" (?:held|room)$", "", text)
            if re.fullmatch(r"ref\d+ room|.+ held", text)
            else text
        )
        claims = []
        for subject in text.split(" and "):
            matches = []
            for item in evidence:
                line = re.fullmatch(r"(REF\d+) (.+?) meets in room (Z\d+)\.", item["text"], re.I)
                if line and subject in {line[1].casefold(), line[2].casefold()}:
                    matches.append(item)
            if not matches:
                return GroundedModelOutput(status="abstained", claims=[])
            if len({item["text"] for item in matches}) > 1:
                return GroundedModelOutput(status="conflict", claims=[])
            claims.append(
                ChatClaim(quote=matches[0]["text"], chunk_id=UUID(matches[0]["chunk_id"]))
            )
        return GroundedModelOutput(status="answered", claims=claims)

    async def close(self) -> None:
        pass


class FixtureEmbeddings:
    """Batch only fixed synthetic questions. Never cache application inputs or answers."""

    def __init__(self, settings: Settings) -> None:
        if (
            settings.app_env not in {"development", "test"}
            or settings.openrouter_base_url.rstrip("/") != "https://openrouter.ai/api/v1"
            or not settings.embedding_model_name.endswith(":free")
        ):
            raise ValueError("Requires a free OpenRouter embedding model in development/test")
        self.provider = OpenRouterEmbeddingAdapter(
            model_name=settings.embedding_model_name,
            revision=settings.embedding_model_revision,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            dimensions=settings.embedding_dimensions,
            batch_size=32,
            min_request_interval_seconds=settings.embedding_min_request_interval_seconds,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )
        self.queries = sorted(
            {
                plan_search(
                    c.question,
                    advanced=True,
                    candidate_limit=settings.rag_candidate_limit,
                    top_k=settings.rag_top_k,
                    keyword_weight=settings.rag_identifier_weight,
                ).text
                for c in cases(extended=True)
                if c.split != "safety"
            }
        )
        self.vectors: dict[str, list[float]] = {}

    def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
        if input_type == "passage":
            return self.provider.embed(texts, input_type="passage")
        if input_type != "query" or any(q not in self.queries for q in texts):
            raise ValueError("Unexpected fixture query")
        if not self.vectors:
            vectors = self.provider.embed(self.queries, input_type="query")
            self.vectors = dict(zip(self.queries, vectors, strict=True))
        return [self.vectors[q] for q in texts]

    def close(self) -> None:
        self.provider.close()
        self.vectors.clear()


def choose(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick highest tuning task success among runs with no unsupported answers."""
    eligible = [
        item
        for item in runs
        if item["splits"]["tune"]["false_answer"] == 0
        and item["splits"]["safety"]["status_correct"] == 1
    ]
    if not eligible:
        raise ValueError("No cutoff passed tuning safeguards")
    return max(eligible, key=lambda item: (item["splits"]["tune"]["task_success"], item["cutoff"]))


async def experiment(provider: bool) -> dict[str, Any]:
    embeddings = FixtureEmbeddings(Settings()) if provider else None
    try:
        result = await run(
            False, CUTOFFS, comparison=True, selector=RoomSelector(), embeddings=embeddings
        )
    finally:
        if embeddings:
            embeddings.close()
    best = choose(result["runs"])
    result["selected_cutoff"] = best["cutoff"]
    result["mode"] = "live-embeddings-local-selector" if provider else "offline"
    for item in result["runs"]:
        del item["rows"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-embeddings", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = asyncio.run(experiment(args.live_embeddings))
    except DocumentProcessingError as exc:
        raise SystemExit(exc.code) from None
    args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    print(report["mode"], report["selected_cutoff"])
