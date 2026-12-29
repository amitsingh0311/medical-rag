"""Deterministic search variants for approved English reference lookups."""

import re
import unicodedata
from dataclasses import dataclass

# Deliberately omit ambiguous abbreviations such as MS, MI and DM.
_PAIRS = (
    ("CKD", "chronic kidney disease"),
    ("AKI", "acute kidney injury"),
    ("HTN", "hypertension"),
    ("ICU", "intensive care unit"),
    ("SOP", "standard operating procedure"),
    ("ECG", "electrocardiogram"),
    ("EKG", "electrocardiogram"),
)
_REFERENCE = re.compile(
    r"\b(?:guidelines?|protocols?|polic(?:y|ies)|screening|monitoring|training|"
    r"procedures?|orientation|workshops?|courses?|manuals?|references?)\b",
    re.I,
)
_IDENTIFIER = re.compile(r"(?<!\w)[A-Z]{2,10}(?:[-/][A-Z]{1,10})*[-/]?\d{2,8}(?!\w)", re.I)
_LEAD = re.compile(
    r"^(?:what (?:does|do) (?:the )?(?:approved )?(?:guidelines?|protocols?|policy|manual) "
    r"(?:say|recommend) (?:about|for)|where (?:can i find|is|are)|"
    r"please (?:find|show)|find|show me)\s+",
    re.I,
)


def reference_ids(text: str) -> set[str]:
    """Collect explicit reference codes using the same boundaries as search."""
    return {match[0].casefold() for match in _IDENTIFIER.finditer(text)}


@dataclass(frozen=True)
class SearchPlan:
    text: str
    variants: tuple[str, ...]
    candidates: int
    keyword_weight: float


def plan_search(
    question: str, *, advanced: bool, candidate_limit: int, top_k: int, keyword_weight: float
) -> SearchPlan:
    if not advanced:
        return SearchPlan(question, (), candidate_limit, 1.0)
    text = " ".join(
        unicodedata.normalize("NFKC", question)
        .translate(str.maketrans({"‐": "-", "‑": "-", "–": "-", "’": "'"}))
        .split()
    )
    identifier = _IDENTIFIER.search(text)
    focus = _LEAD.sub("", text).strip()
    if not focus:
        focus = text
    variants = [focus]
    if identifier and re.fullmatch(
        r"(?:the )?" + re.escape(identifier[0]) + r"(?: document| policy| protocol)?[?.]?",
        focus,
        re.I,
    ):
        variants.append(identifier[0])
    # Expand full words only, never parts of an SOP identifier.
    for short, long in _PAIRS:
        for source, target in ((short, long), (long, short)):
            pattern = rf"(?<![\w/-]){source}(?![\w/-])"
            if re.search(pattern, focus, re.I):
                variants.append(re.sub(pattern, target, focus, flags=re.I))
    if _REFERENCE.search(text):
        for source, target in (
            ("renal", "kidney"),
            ("kidney", "renal"),
            ("electrocardiogram", "EKG"),
            ("ECG", "EKG"),
            ("EKG", "ECG"),
        ):
            if re.search(rf"(?<![\w/-]){source}(?![\w/-])", focus, re.I):
                variants.append(
                    re.sub(rf"(?<![\w/-]){source}(?![\w/-])", target, focus, flags=re.I)
                )
    unique = tuple(dict.fromkeys(v for v in variants if v and v != text))[:5]
    # Keep the full pool for longer questions and cap narrow code lookups.
    narrow = bool(identifier and len(text.split()) <= 4)
    size = min(candidate_limit, max(top_k * 2, 10)) if narrow else candidate_limit
    return SearchPlan(text, unique, size, keyword_weight if identifier else 1.0)
