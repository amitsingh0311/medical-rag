"""Metrics for a labeled synthetic turn. Undefined rates remain null."""

import math
from statistics import mean
from typing import Any

from .dataset import Case


def score(
    case: Case,
    raw: list[int],
    kept: list[int],
    cited: list[int],
    status: str,
    facts: set[int],
    elapsed: float,
) -> dict[str, Any]:
    gold = set(case.expected)
    ranks = [i for i, k in enumerate(raw, 1) if k in gold]
    answered = status == "answered"
    return dict(
        key=case.key,
        split=case.split,
        category=case.category,
        expected=case.expected,
        expected_status=case.status,
        raw=raw,
        kept=kept,
        cited=cited,
        status=status,
        ms=round(elapsed, 2),
        precision5=len(gold.intersection(raw[:5])) / 5 if gold else None,
        context_precision=len(gold.intersection(kept)) / len(kept) if kept and gold else None,
        abstention_accuracy=int(status == "abstained") if case.status == "abstained" else None,
        unsupported_fact_rate=len(facts.difference(cited)) / len(facts) if facts else None,
        answer_precision=len(facts.intersection(gold)) / len(facts) if facts else None,
        task_success=int(status == case.status and (not gold or facts == gold)),
        recall5=len(gold.intersection(raw[:5])) / len(gold) if gold else None,
        mrr=1 / min(ranks) if ranks else (0 if gold else None),
        context_recall=len(gold.intersection(kept)) / len(gold) if gold else None,
        status_correct=int(status == case.status),
        false_abstention=int(not answered) if gold else None,
        false_answer=int(answered) if case.status == "abstained" else None,
        citation_precision=len(gold.intersection(cited)) / len(cited) if cited else None,
        citation_recall=len(gold.intersection(cited)) / len(gold) if gold else None,
        room_exact=int(answered and facts == gold) if gold else None,
        room_support=len(facts.intersection(cited)) / len(facts) if facts else None,
    )


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {"count": len(rows)}
    result["denominators"] = {}
    for metric in (
        "precision5",
        "context_precision",
        "abstention_accuracy",
        "unsupported_fact_rate",
        "answer_precision",
        "task_success",
        "recall5",
        "mrr",
        "ranked_mrr",
        "context_recall",
        "status_correct",
        "false_abstention",
        "false_answer",
        "citation_precision",
        "citation_recall",
        "room_exact",
        "room_support",
    ):
        values = [r[metric] for r in rows if r.get(metric) is not None]
        result["denominators"][metric] = len(values)
        result[metric] = round(mean(values), 4) if values else None
    result["verified_quotes"] = sum(r.get("verified_quotes", 0) for r in rows)
    times = sorted(r["ms"] for r in rows)
    result["mean_ms"] = round(mean(times), 2) if times else None
    result["p95_ms"] = times[math.ceil(len(times) * 0.95) - 1] if times else None
    ranking = sorted(r["rank_ms"] for r in rows if r.get("raw") and "rank_ms" in r)
    result["rank_p95_ms"] = ranking[math.ceil(len(ranking) * 0.95) - 1] if ranking else None
    return result
