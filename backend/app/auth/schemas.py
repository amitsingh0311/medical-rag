"""Validated request and response contracts for authentication and membership."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if normalized.count("@") != 1 or any(ch in normalized for ch in "\r\n\t "):
            raise ValueError("Enter a valid email address")
        local, domain = normalized.rsplit("@", 1)
        if not local or not domain or "." not in domain:
            raise ValueError("Enter a valid email address")
        return normalized


class LoginRequest(EmailRequest):
    password: str = Field(min_length=1, max_length=128)


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    password: str = Field(min_length=12, max_length=128)


class PasswordResetRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    password: str = Field(min_length=12, max_length=128)


class InviteUserRequest(EmailRequest):
    role: Literal["hospital_admin", "doctor", "hospital_staff"]


class UpdateMembershipRequest(BaseModel):
    status: Literal["active", "suspended", "revoked"] | None = None
    roles: list[Literal["hospital_admin", "doctor", "hospital_staff"]] | None = None
    permissions: list[Literal["chat.use", "knowledge_base.read", "document.read"]] | None = None


class HospitalCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    admin_email: str = Field(min_length=3, max_length=320)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Hospital name is required")
        return normalized

    @field_validator("admin_email")
    @classmethod
    def normalize_admin_email(cls, value: str) -> str:
        return EmailRequest.normalize_email(value)


class AccountStatusRequest(BaseModel):
    status: Literal["active", "suspended"]


class AccountSummary(BaseModel):
    id: UUID
    email: str
    status: str
    email_verified: bool


class MembershipSummary(BaseModel):
    hospital_id: UUID
    hospital_name: str
    status: str
    roles: list[str]
    permissions: list[str]


class CurrentAccountResponse(BaseModel):
    id: UUID
    email: str
    status: str
    memberships: list[MembershipSummary]


class InvitationCreatedResponse(BaseModel):
    id: UUID
    email: str
    role: str
    expires_at: datetime
    status: Literal["sent"] = "sent"


class InvitationSummary(BaseModel):
    id: UUID
    email: str
    role: str
    expires_at: datetime
    accepted: bool
    revoked: bool


class UserMembershipResponse(BaseModel):
    user_id: UUID
    email: str
    account_status: str
    membership_status: str
    roles: list[str]
    permissions: list[str]


class SessionResponse(BaseModel):
    id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    user_agent: str | None
    current: bool
