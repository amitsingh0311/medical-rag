"""Password hashing and signed access-token helpers."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from pydantic import SecretStr

PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
DUMMY_PASSWORD_HASH = PASSWORD_HASHER.hash("constant-time-invalid-account-placeholder")
TOKEN_ISSUER = "medical-rag-api"
TOKEN_AUDIENCE = "medical-rag-client"


def ensure_utc(value: datetime) -> datetime:
    """Normalize a database datetime for comparisons across dialects."""

    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def hash_password(password: str) -> str:
    """Hash a password with Argon2id using explicit, resource-bounded parameters."""

    return PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify an Argon2id hash without surfacing malformed hashes to callers."""

    try:
        return PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Identify hashes that should be upgraded after a successful login."""

    try:
        return PASSWORD_HASHER.check_needs_rehash(password_hash)
    except (InvalidHashError, VerificationError):
        return True


def hash_opaque_token(token: str) -> str:
    """Hash high-entropy opaque tokens before database storage or lookup."""

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_opaque_token() -> str:
    """Create a 256-bit URL-safe one-time or refresh token."""

    return secrets.token_urlsafe(32)


def create_access_token(
    user_id: UUID, session_id: UUID, secret: SecretStr, lifetime: timedelta
) -> str:
    """Sign a short-lived access token bound to one revocable server-side session."""

    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "sid": str(session_id),
            "iat": now,
            "nbf": now,
            "exp": now + lifetime,
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "jti": secrets.token_urlsafe(16),
        },
        secret.get_secret_value(),
        algorithm="HS256",
    )


def decode_access_token(token: str, secret: SecretStr) -> dict[str, Any]:
    """Validate signature, issuer, audience, expiry, and required token claims."""

    claims = jwt.decode(
        token,
        secret.get_secret_value(),
        algorithms=["HS256"],
        issuer=TOKEN_ISSUER,
        audience=TOKEN_AUDIENCE,
        options={"require": ["sub", "sid", "iat", "nbf", "exp", "iss", "aud", "jti"]},
    )
    UUID(claims["sub"])
    UUID(claims["sid"])
    return claims
