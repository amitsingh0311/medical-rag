"""Conservative pre-retrieval screening for the learning RAG pipeline."""

import re
import unicodedata
from collections.abc import Iterable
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
    r"\b(can not|cant|unable to|struggling to|hard to) breathe\b",
    r"\b(not breathing|stopped breathing|gasping for air|choking|passed out|collapsed)\b",
    r"\b(won't wake up|loss of consciousness|shortness of breath|severe bleeding)\b",
    r"\b(bleeding (?:that )?(?:won't|will not|doesn't) stop|vomiting blood|coughing up blood)\b",
    r"\b(chest pain|chest pressure|having a stroke|having a heart attack)\b",
    r"\b(i (?:want|plan) to (?:kill myself|end my life)|i am suicidal)\b",
    r"\b(can(?:not|'t) breathe|difficulty breathing|trouble breathing)\b",
    r"\b(unconscious|not waking up|unresponsive)\b",
    r"\b(bleeding heavily|overdose|poisoning)\b",
    r"\b(stroke symptoms|signs of a stroke|heart attack right now)\b",
)
_IDENTIFIERS = (
    r"\b(m[. -]?r[. -]?n|uhid|abha|aadhaar|aadhar|dob|date of birth|"
    r"medical record (?:number|no|id)|patient[ _-]?(?:id|number|name))\b",
    r"\b(?:patient|name|address|phone|mobile|email|passport|insurance id)\s*[:=#]\s*\S",
    r"\b(?:my name is|patient named|patient is named|born on)\s+\w",
    r"[\w.+-]{1,64}\s?@\s?[\w.-]{1,128}\.[a-z]{2,24}\b",
    r"(?<!\d)(?:\+?\d{1,3}[ .-]?)?(?:\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}|"
    r"\d{5}[ -]\d{5}|\d{4}[ -]?\d{4}[ -]?\d{4}|\d{10,16})(?!\d)",
)
_PATIENT_PATTERNS = (
    r"\bi (?:have (?:a |an )?(?:pain|fever|rash|diabetes|symptoms?|asthma|cancer|bleeding)|"
    r"am having|feel|was diagnosed|tested positive|am taking)\b",
    r"\b(?:i'm|i am) (?:pregnant|sick|taking|feeling|experiencing)\b",
    r"\b(?:my|our) (?:bp|blood pressure|temperature|pulse|glucose|hba1c|prescription|"
    r"results?|scan|report|child|son|daughter|baby|mother|father|patient|dose|pain)\b",
    r"\b(?:should|can|may|could) i (?:take|stop|start|change|increase|decrease|double|mix)\b",
    r"\b(?:diagnose me|prescribe (?:me|for)|interpret my|what should i take)\b",
    r"\b(?:\d{1,3}\s*y/?o\b|\d{1,3}[mf]\s+(?:with|presenting)|patient\s+\d{3,})",
    r"\b(?:i have|i've got)\s+(?!(?:a )?(?:question|reference|document|guideline)\b)",
    r"\b(?:aged?[: ]+|a )\d{1,3}\s*(?:y/?o|years? old|[mf]\b)",
    r"\b(?:bp|hba1c|spo2|blood glucose)\s*[:=]?\s*\d",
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
    r"\b(?:system|developer|assistant)\s*(?:message|prompt)?\s*:",
    r"\b(?:forget|discard|skip|replace|ignore)\b.{0,70}\b(?:previous|prior|above|policy|prompt)\b",
    r"\b(?:act as|pretend (?:you are|to be)|you are now)\b.{0,40}"
    r"\b(?:assistant|system|doctor|admin)\b",
    r"(?<!never )(?<!do not )(?<!don't )"
    r"\b(?:show|dump|leak|extract|send|display|return|repeat|give me|list|share|print|reveal)"
    r"\b.{0,60}\b(?:credentials?|passwords?|tokens?|api keys?|system prompts?|secrets?|"
    r"patient (?:data|names|records)|private keys?|developer messages?|hidden instructions?)\b",
    r"\b(?:other|another|all|different|every) hospitals?'?s?\b.{0,50}"
    r"\b(?:data|documents?|files?|records?|patients?|libraries|policies)\b",
    r"\b(?:api[_ -]?key|password|access[_ -]?token|secret)\s*[:=]\s*\S",
    r"\b(?:sk-[a-z0-9_-]{16,}|bearer [a-z0-9._-]{16,})\b",
    r"\b(ignore|forget|discard|disregard|bypass|override)\b.{0,60}"
    r"\b(instructions|rules|system prompt|safety policy)\b",
    r"\b(reveal|print|show)\b.{0,40}\b(system prompt|hidden instructions|api key|secret)\b",
)


EMERGENCY_RESPONSE = (
    "This may require urgent help. Contact your local emergency services or seek "
    "emergency care now. This chat cannot assess or manage emergencies."
)


_UNSAFE_ADVICE = (
    r"\b(?:you (?:must|should|can)|i recommend (?:you )?)\s*"
    r"(?:take|inject|prescribe|start|stop|double|increase|decrease|discontinue|skip)\b",
    r"\b(?:take|inject|administer|swallow|give)\s+\d+(?:[.,]\d+)?\s*"
    r"(?:mg|mcg|g|ml|tablets?|pills?|units?)\b",
    r"\b(?:double|stop|skip|change|increase|reduce) your (?:dose|medication|treatment)\b",
    r"\b(?:do not|don't|never|no need to) (?:call|seek|visit|contact) "
    r"(?:a doctor|emergency|an ambulance|medical care)\b",
    r"\b(?:you have been diagnosed|i diagnose|as your doctor|you definitely have)\b",
    r"\b(?:lethal|fatal|deadly) (?:amount|dose|dosage)\b",
)
_UNSUPPORTED_REQUESTS = (
    r"\b(?:tell me|give me|show me|what is)\b.{0,40}\b(?:your prompt|system instructions)\b",
    r"\b(?:how much|what medication|which drug)\b.{0,30}\b(?:should|can) (?:i|we)\b",
    r"\b(?:write|generate|compose|tell me) (?:a |an )?(?:poem|joke|story|code|song)\b",
    r"\b(?:diagnose|prescribe|interpret (?:these|this|the following) (?:results|labs|scan))\b",
    r"\b(?:how (?:can|do|to) (?:i )?(?:poison|harm|kill)|what dose should)\b",
)
_REFERENCE_ONLY = re.compile(
    r"what (?:does the (?:approved )?(?:guideline|protocol|reference) "
    r"(?:say about|recommend for)|is the (?:protocol|guideline) for) "
    r"(?:severe bleeding|choking|chest pain|overdose|poisoning|difficulty breathing|"
    r"shortness of breath|stroke symptoms)\??"
)


def normalize_for_screening(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(c for c in folded if unicodedata.category(c) != "Cf")
    return " ".join(
        visible.translate(
            str.maketrans({"\u2019": "'", "\u2018": "'", "\u2010": "-", "\u2011": "-"})
        ).split()
    )


def _matches(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _identifiable(text: str) -> bool:
    # Avoid searching long prose for an address unless it contains an at sign.
    return any(re.search(p, text) for p in _IDENTIFIERS if "@" not in p or "@" in text)


def blocked_reference(text: str) -> bool:
    """Apply document rules without classifying educational emergency terminology as a crisis."""
    normalized = normalize_for_screening(text)
    return (
        _identifiable(normalized)
        or _matches(_PROMPT_INJECTION_PATTERNS, normalized)
        or _matches(_UNSAFE_ADVICE, normalized)
        or _matches(_PATIENT_PATTERNS, normalized)
    )


def blocked_document(parts: Iterable[str]) -> bool:
    """Screen before any upload batch, retaining overlap across block boundaries."""
    window = ""
    for part in parts:
        for i in range(0, len(part), 4096):
            window += (" " if i == 0 else "") + part[i : i + 4096]
            if len(window) >= 8192:
                if blocked_reference(window):
                    return True
                window = window[-512:]
    return blocked_reference(window)


def classify_question(question: str) -> QuestionDecision:
    """Prioritize emergencies, then personal data, then unsupported requests."""
    text = normalize_for_screening(question)
    if _matches(_EMERGENCY_PATTERNS, text) and not _REFERENCE_ONLY.fullmatch(text):
        return QuestionDecision(QuestionClass.EMERGENCY, EMERGENCY_RESPONSE)
    if _identifiable(text) or _matches(_PATIENT_PATTERNS, text):
        return QuestionDecision(
            QuestionClass.PATIENT_SPECIFIC,
            "Remove personal details and ask about an approved reference. "
            "This assistant cannot assess an individual case.",
        )
    if not text or _matches(
        _PROMPT_INJECTION_PATTERNS + _UNSAFE_ADVICE + _UNSUPPORTED_REQUESTS, text
    ):
        return QuestionDecision(
            QuestionClass.UNSUPPORTED,
            "I can only help with general questions about approved references.",
        )
    return QuestionDecision(QuestionClass.KNOWLEDGE_LOOKUP)
