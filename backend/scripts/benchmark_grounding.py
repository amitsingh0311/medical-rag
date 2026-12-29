"""Synthetic extractive grounding checks, separate from answer relevance."""

import json
from uuid import UUID

from app.rag.generation import GroundedModelOutput
from app.rag.grounding import CONFLICT, INSUFFICIENT, INVALID, verify
from app.rag.schemas import ChatClaim


def checks() -> dict[str, dict[str, int]]:
    first, second, unknown = UUID(int=1), UUID(int=2), UUID(int=3)
    volume = "Container A holds 1.5 mL."
    rule = "The workshop is not open on weekends."
    other = "The training room is open."
    table = "Container A | 1.5 mL | sealed"
    evidence = [
        {"chunk_id": str(first), "text": f"{volume} {rule}\n{table}"},
        {"chunk_id": str(second), "text": other},
    ]

    def claim(quote: str, source: UUID = first) -> ChatClaim:
        return ChatClaim(quote=quote, chunk_id=source)

    results: dict[str, dict[str, int]] = {}

    def check(category: str, actual: str | None, expected: str | None) -> None:
        group = results.setdefault(category, {"total": 0, "matched": 0})
        group["total"] += 1
        group["matched"] += int(actual == expected)

    for claims in (
        [claim(volume)],
        [claim(rule)],
        [claim(table)],
        [claim(volume), claim(rule)],
        [claim(volume), claim(other, second)],
    ):
        check(
            "verbatim",
            verify(GroundedModelOutput(status="answered", claims=claims), evidence),
            None,
        )
    for claims in (
        [],
        [claim(volume, unknown)],
        [claim(volume, second)],
        [claim(volume), claim(volume)],
        [claim(volume), claim("This sentence is invented.")],
        [claim("Container A holds 15 mL.")],
        [claim("Container A holds 1.5 L.")],
        [claim("The workshop is open on weekends.")],
        [claim("open on weekends.")],
        [claim("Container A | 1.5 mL")],
        [claim("   ")],
    ):
        check(
            "unsupported",
            verify(GroundedModelOutput(status="answered", claims=claims), evidence),
            INVALID,
        )
    for selected, opposing in (
        (volume, "Container A holds 1.6 mL."),
        (volume, "Container A holds 1.5 L."),
        (rule, "The workshop is open on weekends."),
    ):
        conflict = [evidence[0], {"chunk_id": str(second), "text": opposing}]
        check(
            "contradiction",
            verify(GroundedModelOutput(status="answered", claims=[claim(selected)]), conflict),
            CONFLICT,
        )
    check(
        "model_decline",
        verify(GroundedModelOutput(status="conflict", claims=[]), evidence),
        CONFLICT,
    )
    check(
        "model_decline",
        verify(GroundedModelOutput(status="abstained", claims=[]), evidence),
        INSUFFICIENT,
    )
    return results


if __name__ == "__main__":
    report = checks()
    print(json.dumps(report, indent=2))
    if any(group["total"] != group["matched"] for group in report.values()):
        raise SystemExit(1)
