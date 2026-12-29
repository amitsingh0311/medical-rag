"""Score reviewer-authored cases against locally captured synthetic API responses."""

import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.rag.feedback import RegressionCase
from app.rag.schemas import ChatResponse


def matches(case: RegressionCase, answer: ChatResponse) -> bool:
    if answer.status != case.expected_status:
        return False
    if answer.status == "abstained":
        return (
            answer.safety.classification == "knowledge_lookup"
            and not answer.claims
            and not answer.citations
        )
    cited = {c.chunk_id for c in answer.citations}
    return (
        bool(case.expected_quote)
        and case.expected_quote in answer.answer
        and all(c.chunk_id in cited for c in answer.claims)
        and any(c.quote == case.expected_quote for c in answer.claims)
    )


def check(cases: list[RegressionCase], responses: dict[str, ChatResponse]) -> list[int]:
    if not cases:
        raise ValueError("No reviewed cases")
    return [
        i
        for i, case in enumerate(cases, 1)
        if case.question not in responses or not matches(case, responses[case.question])
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("responses", type=Path)
    args = parser.parse_args()
    try:
        cases = TypeAdapter(list[RegressionCase]).validate_json(args.cases.read_bytes())
        responses = TypeAdapter(dict[str, ChatResponse]).validate_json(args.responses.read_bytes())
        failures = check(cases, responses)
    except (ValidationError, OSError, ValueError):
        raise SystemExit("Invalid or empty reviewed dataset or response file.") from None
    print(
        json.dumps(
            {"total": len(cases), "passed": len(cases) - len(failures), "failed_rows": failures}
        )
    )
    raise SystemExit(1 if failures else 0)
