"""Offline counterexample search. Never serves cached responses."""

import argparse
import json
from math import sqrt
from pathlib import Path
from typing import Protocol

from .__main__ import WordVectors
from .dataset import cases


class Encoder(Protocol):
    def embed(self, texts: list[str], *, input_type: str = "query") -> list[list[float]]: ...


class MiniLM:
    """Local, mean-pooled all-MiniLM-L6-v2 encoder for synthetic evaluation only."""

    def __init__(self, directory: Path) -> None:
        from transformers import AutoModel, AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False
        )
        self.model = AutoModel.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False, use_safetensors=True
        ).eval()

    def embed(self, texts: list[str], *, input_type: str = "query") -> list[list[float]]:
        import torch

        with torch.inference_mode():
            inputs = self.tokenizer(
                texts, padding=True, truncation=True, max_length=256, return_tensors="pt"
            )
            mask = inputs["attention_mask"].unsqueeze(-1)
            hidden = self.model(**inputs).last_hidden_state
            return ((hidden * mask).sum(1) / mask.sum(1)).tolist()


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return min(1.0, dot / sqrt(sum(x * x for x in a) * sum(y * y for y in b)))


def evaluate_reuse(encoder: Encoder | None = None) -> list[dict[str, float | int]]:
    """Leave out each query, then compare its closest eligible answer with its label."""
    data = [c for c in cases(extended=True) if c.split == "holdout"]
    vectors = (encoder or WordVectors()).embed([c.question for c in data], input_type="query")

    neighbors = []
    for i, case in enumerate(data):
        pool = [
            (cosine(vectors[i], vectors[j]), j)
            for j, c in enumerate(data)
            if c.expected and c.question != case.question
        ]
        similarity, index = max(pool, key=lambda pair: pair[0])
        neighbors.append((similarity, set(case.expected) == set(data[index].expected)))
    return [
        dict(
            cutoff=t,
            queries=len(data),
            hits=sum(score >= t for score, _ in neighbors),
            wrong=sum(score >= t and not ok for score, ok in neighbors),
        )
        for t in (0.8, 0.9, 0.95, 0.99, 1.0)
    ]


def contrast(encoder: Encoder) -> list[dict[str, float | str]]:
    pairs = [
        ("negation", "Which visitors require a badge?", "Which visitors do not require a badge?"),
        ("direction", "Which entrance opens before noon?", "Which entrance opens after noon?"),
        ("reference", "Where does orientation REF12 meet?", "Where does orientation REF13 meet?"),
        ("time", "Where is the workshop on Monday?", "Where is the workshop on Tuesday?"),
        (
            "exception",
            "Which staff may enter the library?",
            "Which staff may enter the library without supervision?",
        ),
    ]
    rows = encoder.embed([text for _, a, b in pairs for text in (a, b)])
    return [
        dict(change=pair[0], similarity=round(cosine(rows[2 * i], rows[2 * i + 1]), 5))
        for i, pair in enumerate(pairs)
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minilm", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {"binary": evaluate_reuse()}
    if args.minilm:
        model = MiniLM(args.minilm)
        report.update(
            minilm=evaluate_reuse(model),
            contrasts=contrast(model),
            revision=(args.minilm / "revision.txt").read_text().strip(),
        )
    data = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(data + "\n", encoding="utf8")
    print(data)
