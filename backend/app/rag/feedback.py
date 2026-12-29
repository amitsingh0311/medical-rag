"""Issue short-lived, tenant-bound rating receipts without storing chat text."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.models import HospitalMembership
from app.core.config import Settings
from app.rag.generation import SYSTEM_PROMPT
from app.rag.safety import QuestionClass, blocked_reference, classify_question
from app.rag.schemas import ChatResponse

_development_key = secrets.token_bytes(32)


class Receipt(BaseModel):
    message_id: UUID
    membership_id: UUID
    hospital_id: UUID
    expires: int
    outcome: Literal["answered", "abstained"]
    model: str | None
    prompt_version: str
    retrieval_version: str


def signature(payload: str, settings: Settings) -> str:
    secret = settings.auth_token_secret.get_secret_value()
    key = (
        _development_key
        if secret == "development-only-change-before-deployment"
        else secret.encode()
    )
    return hmac.digest(
        key,
        b"feedback-v1:" + payload.encode(),
        "sha256",
    ).hex()


def issue(result: ChatResponse, member: HospitalMembership, settings: Settings) -> str | None:
    if result.safety.classification != "knowledge_lookup" or result.status == "emergency":
        return None
    config = {
        k: getattr(settings, k)
        for k in type(settings).model_fields
        if (k.startswith("rag_") and not k.startswith("rag_cache"))
        or k in ("embedding_model_name", "embedding_model_revision", "embedding_dimensions")
    }
    receipt = Receipt(
        message_id=result.message_id,
        hospital_id=member.hospital_id,
        membership_id=member.id,
        expires=int(time.time()) + 86400 * settings.conversation_retention_days,
        outcome=result.status,
        model=result.metadata.model,
        prompt_version=hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:16],
        retrieval_version=hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[
            :16
        ],
    )
    payload = base64.urlsafe_b64encode(receipt.model_dump_json().encode()).decode()
    return payload + "." + signature(payload, settings)


def validate(token: str, member: HospitalMembership, settings: Settings) -> Receipt:
    payload, _, mac = token.partition(".")
    if token.isascii() and hmac.compare_digest(signature(payload, settings), mac):
        try:
            data = Receipt.model_validate_json(base64.urlsafe_b64decode(payload))
            if (
                data.membership_id == member.id
                and data.hospital_id == member.hospital_id
                and data.expires > time.time()
            ):
                return data
        except ValueError:
            pass
    raise HTTPException(404, "Feedback invitation unavailable.")


def screen(value: str) -> str:
    if value and (
        blocked_reference(value)
        or classify_question(value).classification != QuestionClass.KNOWLEDGE_LOOKUP
    ):
        raise ValueError("Use only public or synthetic examples.")
    return value


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    token: str = Field(min_length=1, max_length=2048)
    category: Literal[
        "helpful",
        "not_helpful",
        "incorrect",
        "missing",
        "citation",
        "outdated",
        "irrelevant",
        "other",
    ]
    comment: str = Field(default="", max_length=500)
    _safe = field_validator("comment")(screen)


class RegressionCase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=5, max_length=300)
    expected_status: Literal["answered", "abstained"]
    expected_quote: str = Field(default="", max_length=500)
    _safe = field_validator("question", "expected_quote")(screen)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    resolution: str = Field(min_length=3, max_length=500)
    test_case: RegressionCase | None = None
    _safe = field_validator("resolution")(screen)
