"""Optional CPU cross-encoder. Model initialization and scoring stay off the event loop."""

import asyncio
import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.rag.retrieval import RetrievedChunk


class PassageScorer(Protocol):
    def score(self, question: str, passages: list[str]) -> list[float]: ...


class LocalCrossEncoder:
    def __init__(self, directory: str) -> None:
        self.directory = Path(directory)
        self.lock = threading.Lock()
        self.model: Any = None
        self.tokenizer: Any = None

    def score(self, question: str, passages: list[str]) -> list[float]:
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("reranker_busy")
        try:
            if not self.directory.is_dir():
                raise RuntimeError("reranker_missing")
            import torch

            if self.model is None:
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                self.tokenizer = AutoTokenizer.from_pretrained(
                    self.directory, local_files_only=True, trust_remote_code=False
                )
                self.model = AutoModelForSequenceClassification.from_pretrained(
                    self.directory,
                    local_files_only=True,
                    trust_remote_code=False,
                    use_safetensors=True,
                ).eval()
            scores = []
            with torch.inference_mode():
                for offset in range(0, len(passages), 4):
                    batch = passages[offset : offset + 4]
                    inputs = self.tokenizer(
                        [question] * len(batch),
                        batch,
                        padding=True,
                        truncation=True,
                        max_length=512,
                        return_tensors="pt",
                    )
                    logits = self.model(**inputs).logits
                    if tuple(logits.shape) != (len(batch), 1):
                        raise ValueError("unexpected_reranker_shape")
                    scores.extend(logits[:, 0].tolist())
            return scores
        finally:
            self.lock.release()


async def rerank(
    scorer: PassageScorer,
    question: str,
    hits: Sequence[RetrievedChunk],
    timeout: float,
    minimum: float | None,
) -> list[RetrievedChunk]:
    """Only reorder/filter existing hits. Stable sorting retains fused order for ties."""
    scores = await asyncio.wait_for(
        asyncio.to_thread(scorer.score, question, [h.content for h in hits]), timeout=timeout
    )
    if len(scores) != len(hits) or not all(math.isfinite(s) for s in scores):
        raise ValueError("invalid_reranker_scores")
    ordered = sorted(zip(scores, hits, strict=True), key=lambda pair: pair[0], reverse=True)
    return [hit for score, hit in ordered if minimum is None or score >= minimum]
