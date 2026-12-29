"""Extractive verification against the exact packed evidence, before serialization."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.rag.generation import GroundedModelOutput
from app.rag.query import reference_ids
from app.rag.safety import blocked_reference
from app.rag.schemas import ChatClaim

INSUFFICIENT = "The selected passages did not directly support an answer."
CONFLICT = "The selected evidence may disagree. Review the approved sources before proceeding."
INVALID = "One or more claims could not be verified against the selected evidence."

_BOUNDARY = re.compile(r"(?<=[.!?])\s+")
_VALUE = re.compile(
    r"(?:(?<=\broom )|(?<=\bbuilding )|(?<=\bsuite ))[a-z]+\d+\b|"
    r"(?<!\w)[+-]?\d+(?:[.,]\d+)?(?:\s*(?:mg|mcg|µg|μg|kg|g|ml|l|mmol|hours?|days?|minutes?)\b|%)?",
    re.I,
)
_NEGATION = re.compile(r"\b(?:not|never)\s+", re.I)


def statements(text: str) -> list[str]:
    """Retain intact rows and separate prose at simple sentence boundaries."""
    return [
        part.strip()
        for line in text.splitlines()
        for part in ([line] if "|" in line else _BOUNDARY.split(line))
        if part.strip()
    ]


def _signature(statement: str) -> tuple[str, tuple[str, ...], bool]:
    # Only compare statements with the same wording around values and polarity.
    normalized = " ".join(statement.split()).rstrip(".!?")
    values = tuple(m[0] for m in _VALUE.finditer(normalized))
    template = _NEGATION.sub("", _VALUE.sub("#", normalized)).casefold()
    return template, values, bool(_NEGATION.search(normalized))


def verify(
    output: GroundedModelOutput, evidence: Sequence[dict[str, str]], *, question: str = ""
) -> str | None:
    """Return a safe abstention reason, or None only for a fully matched selection."""
    if output.status == "conflict":
        return CONFLICT
    if output.status == "abstained":
        return INSUFFICIENT
    if not output.claims or len(answer_text(output.claims)) > 6000:
        return INVALID
    if blocked_reference(answer_text(output.claims)):
        return INVALID
    by_id = {item["chunk_id"]: statements(item["text"]) for item in evidence}
    signatures = {_signature(s) for lines in by_id.values() for s in lines}
    seen = set()
    for claim in output.claims:
        pair = (claim.chunk_id, claim.quote)
        lines = by_id.get(str(claim.chunk_id), [])
        if pair in seen or claim.quote not in lines or not any(c.isalnum() for c in claim.quote):
            return INVALID
        if claim.quote.startswith("#") or blocked_reference(claim.quote):
            return INVALID
        seen.add(pair)
        key, values, negated = _signature(claim.quote)
        if any(
            other == key and (numbers != values or polarity != negated)
            for other, numbers, polarity in signatures
        ):
            return CONFLICT
    requested = reference_ids(question)
    if len(requested) > 1 and not requested.issubset(reference_ids(answer_text(output.claims))):
        return INSUFFICIENT
    return None


def answer_text(claims: Sequence[ChatClaim]) -> str:
    return "\n\n".join(c.quote for c in claims)
