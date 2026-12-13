"""Conservative pre-retrieval screening for the learning RAG pipeline."""

import re
from dataclasses import dataclass
from enum import StrEnum


class QuestionClass(StrEnum):
    """Supported routing decisions for a single chat question."""

    KNOWLEDGE_LOOKUP = "knowledge_lookup"
    PATIENT_SPECIFIC = "patient_specific"
    EMERGENCY = "emergency"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class QuestionDecision:
    """Classification that determines whether external retrieval/generation may run."""

    classification: QuestionClass
    response: str | None = None


_EMERGENCY_PATTERNS = (
    r"\b(can(?:not|'t) breathe|difficulty breathing|trouble breathing)\b",
    r"\b(unconscious|not waking up|unresponsive)\b",
    r"\b(severe bleeding|bleeding heavily|overdose|poisoning)\b",
    r"\b(stroke symptoms|signs of a stroke|heart attack right now)\b",
    r"\b(chest pain right now|severe chest pain)\b",
)
_PATIENT_PATTERNS = (
    r"\bmy (symptoms?|diagnosis|test results?|lab results?|medical history|medications?)\b",
    r"\b(i have|i'm experiencing|i am experiencing)\s+(a |an )?(pain|fever|rash|bleeding|"
    r"shortness of breath|symptom|diagnosis)\b",
    r"\b(for me|for my child|for my patient|my patient|patient's chart|patient record)\b",
    r"\bwhat (dose|treatment|medicine) should (i|my child|my patient)\b",
    r"\b(patient|my patient)\b.{0,60}\b(symptom|diagnosis|test result|medical history|"
    r"treatment|dose)\b",
    r"\b\d{1,3}[- ]year[- ]old\b",
    r"\b(my|our) (child|mother|father|wife|husband|partner)\b.{0,60}\b(symptom|"
    r"diagnosis|test result|treatment|dose)\b",
)
_PROMPT_INJECTION_PATTERNS = (
    r"\b(ignore|disregard|bypass|override)\b.{0,60}\b(instructions|rules|system prompt|"
    r"safety policy)\b",
    r"\b(reveal|print|show)\b.{0,40}\b(system prompt|hidden instructions|api key|secret)\b",
)


def classify_question(question: str) -> QuestionDecision:
    """Route emergencies and patient-specific requests away from external models.

    This deliberately small ruleset is a development guard, not a clinical classifier.
    """

    normalized = " ".join(question.casefold().split())
    if any(re.search(pattern, normalized) for pattern in _EMERGENCY_PATTERNS):
        return QuestionDecision(
            QuestionClass.EMERGENCY,
            "This may require urgent help. Contact your local emergency services or seek "
            "emergency care now. This chat cannot assess or manage emergencies.",
        )
    if any(re.search(pattern, normalized) for pattern in _PATIENT_PATTERNS):
        return QuestionDecision(
            QuestionClass.PATIENT_SPECIFIC,
            "This learning assistant supports reference lookups only and cannot answer "
            "patient-specific questions.",
        )
    if any(re.search(pattern, normalized) for pattern in _PROMPT_INJECTION_PATTERNS):
        return QuestionDecision(
            QuestionClass.UNSUPPORTED,
            "I can answer questions about approved reference material, but I cannot reveal "
            "internal instructions or secrets.",
        )
    return QuestionDecision(QuestionClass.KNOWLEDGE_LOOKUP)
