"""Database, identity, membership, permission, and CSRF request dependencies."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import (
    AuditEvent,
    Hospital,
    HospitalMembership,
    MembershipPermissionGrant,
    MembershipRole,
    Permission,
    PlatformRole,
    Role,
    RolePermission,
    User,
    UserSession,
)
from app.auth.security import decode_access_token
from app.core.config import Settings
from app.db.session import Database


@dataclass(frozen=True)
class CurrentPrincipal:
    """Authenticated account and its revocable session."""

    user: User
    session_id: UUID


async def get_database_session(request: Request) -> AsyncIterator[AsyncSession | None]:
    """Yield a request session when the application has a configured database."""

    database: Database | None = request.app.state.database
    if database is None:
        yield None
        return
    async with database.session_factory() as session:
        yield session


def require_database(db: AsyncSession | None) -> AsyncSession:
    """Return the configured request session or a safe dependency error."""

    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return db


async def set_actor_context(db: AsyncSession, user_id: UUID) -> None:
    """Set the verified actor for transaction-local RLS policies."""

    if db.get_bind().dialect.name == "sqlite":
        return
    await db.execute(select(func.set_config("app.current_user_id", str(user_id), True)))


async def set_hospital_context(db: AsyncSession, hospital_id: UUID) -> None:
    """Set a hospital context only after confirming an active membership."""

    if db.get_bind().dialect.name == "sqlite":
        return
    await db.execute(select(func.set_config("app.current_hospital_id", str(hospital_id), True)))


async def set_token_lookup_context(db: AsyncSession, setting_name: str, token_hash: str) -> None:
    """Set one allowlisted token-hash selector for its RLS-protected lookup."""

    allowed = {
        "app.invitation_token_hash",
        "app.refresh_token_hash",
        "app.action_token_hash",
    }
    if setting_name not in allowed:
        raise ValueError("Unsupported RLS token lookup setting")
    if db.get_bind().dialect.name == "sqlite":
        return
    await db.execute(select(func.set_config(setting_name, token_hash, True)))


async def record_audit(
    db: AsyncSession | None,
    request: Request,
    event_code: str,
    outcome: str,
    *,
    actor_user_id: UUID | None = None,
    target_user_id: UUID | None = None,
    hospital_id: UUID | None = None,
    metadata: dict[str, str] | None = None,
    commit: bool = False,
) -> None:
    """Write a minimal security event without credentials or clinical payloads."""

    if db is None:
        return
    db.add(
        AuditEvent(
            # Supplying this timestamp avoids INSERT ... RETURNING occurred_at. Under RLS,
            # RETURNING also applies the SELECT policy, which intentionally hides anonymous
            # audit rows from callers without an actor or hospital context.
            occurred_at=datetime.now(UTC),
            hospital_id=hospital_id,
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            event_code=event_code,
            outcome=outcome,
            request_id=getattr(request.state, "request_id", None),
            metadata_json=metadata,
        )
    )
    if commit:
        await db.commit()
    else:
        await db.flush()


async def get_current_principal(
    request: Request,
    db: AsyncSession | None = Depends(get_database_session),
) -> CurrentPrincipal:
    """Validate the HttpOnly access cookie and current account/session state."""

    db = require_database(db) if request.cookies.get("access_token") else db
    raw_token = request.cookies.get("access_token")
    if not raw_token:
        await record_audit(db, request, "auth.access.denied", "denied", commit=db is not None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    settings: Settings = request.app.state.settings
    try:
        claims = decode_access_token(raw_token, settings.auth_token_secret)
        user_id = UUID(claims["sub"])
        session_id = UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        await record_audit(db, request, "auth.access.invalid_token", "denied", commit=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        ) from None

    await set_actor_context(db, user_id)
    row = (
        await db.execute(
            select(User, UserSession)
            .join(UserSession, UserSession.user_id == User.id)
            .where(
                User.id == user_id,
                UserSession.id == session_id,
                User.status == "active",
                User.email_verified_at.is_not(None),
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > datetime.now(UTC),
            )
        )
    ).first()
    if row is None:
        await record_audit(
            db, request, "auth.session.denied", "denied", actor_user_id=user_id, commit=True
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    user, session = row
    session.last_seen_at = datetime.now(UTC)
    await db.commit()
    await set_actor_context(db, user_id)
    return CurrentPrincipal(user=user, session_id=session.id)


async def get_current_membership(
    request: Request,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> HospitalMembership:
    """Resolve an active explicit membership for the requested hospital context."""

    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    selected_hospital_id: UUID | None = None
    raw_hospital = request.headers.get("X-Hospital-ID")
    if raw_hospital:
        try:
            selected_hospital_id = UUID(raw_hospital)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid hospital selection") from None

    query = (
        select(HospitalMembership, Hospital)
        .join(Hospital, Hospital.id == HospitalMembership.hospital_id)
        .where(HospitalMembership.user_id == principal.user.id)
    )
    if selected_hospital_id is not None:
        query = query.where(HospitalMembership.hospital_id == selected_hospital_id)
    rows = (await db.execute(query)).all()

    if selected_hospital_id is None and len(rows) > 1:
        raise HTTPException(status_code=400, detail="Select a hospital with X-Hospital-ID")
    if not rows:
        await record_audit(
            db,
            request,
            "hospital.membership.denied",
            "denied",
            actor_user_id=principal.user.id,
            hospital_id=selected_hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Hospital membership unavailable")

    membership, hospital = rows[0]
    if membership.status != "active" or hospital.status != "active":
        await record_audit(
            db,
            request,
            "hospital.membership.denied",
            "denied",
            actor_user_id=principal.user.id,
            hospital_id=membership.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=403, detail="Active hospital membership required")
    await set_hospital_context(db, membership.hospital_id)
    request.state.hospital_id = membership.hospital_id
    return membership


def require_permission(permission_code: str) -> Callable[..., HospitalMembership]:
    """Create an authorization dependency for a server-defined permission code."""

    async def dependency(
        request: Request,
        principal: CurrentPrincipal = Depends(get_current_principal),
        membership: HospitalMembership = Depends(get_current_membership),
        db: AsyncSession | None = Depends(get_database_session),
    ) -> HospitalMembership:
        db_session = require_database(db)
        role_permissions = (
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(Role, Role.id == RolePermission.role_id)
            .join(MembershipRole, MembershipRole.role_id == Role.id)
            .where(
                MembershipRole.hospital_id == membership.hospital_id,
                MembershipRole.membership_id == membership.id,
                Role.scope == "hospital",
            )
        )
        direct_permissions = (
            select(Permission.code)
            .join(
                MembershipPermissionGrant, MembershipPermissionGrant.permission_id == Permission.id
            )
            .where(
                MembershipPermissionGrant.hospital_id == membership.hospital_id,
                MembershipPermissionGrant.membership_id == membership.id,
                MembershipPermissionGrant.revoked_at.is_(None),
                (
                    MembershipPermissionGrant.expires_at.is_(None)
                    | (MembershipPermissionGrant.expires_at > datetime.now(UTC))
                ),
            )
        )
        codes = set((await db_session.scalars(role_permissions.union(direct_permissions))).all())
        if permission_code not in codes:
            await record_audit(
                db_session,
                request,
                "auth.permission.denied",
                "denied",
                actor_user_id=principal.user.id,
                hospital_id=membership.hospital_id,
                metadata={"permission": permission_code},
                commit=True,
            )
            raise HTTPException(status_code=403, detail="Permission required")
        return membership

    return dependency


async def get_platform_admin(
    request: Request,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> CurrentPrincipal:
    """Require the platform-scoped administrator role, independent of hospital IDs."""

    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    is_admin = await db.scalar(
        select(PlatformRole.user_id)
        .join(Role, Role.id == PlatformRole.role_id)
        .where(
            PlatformRole.user_id == principal.user.id,
            Role.scope == "platform",
            Role.name == "platform_admin",
        )
    )
    if is_admin is None:
        await record_audit(
            db,
            request,
            "platform.access.denied",
            "denied",
            actor_user_id=principal.user.id,
            commit=True,
        )
        raise HTTPException(status_code=403, detail="Platform administrator permission required")
    return principal


def verify_csrf(request: Request, *, require_token: bool = True) -> None:
    """Check double-submit CSRF cookie/header before cookie-authenticated writes."""

    origin = request.headers.get("origin")
    settings: Settings = request.app.state.settings
    if origin is not None and origin not in settings.cors_allowed_origins:
        raise HTTPException(status_code=403, detail="Request origin is not allowed")
    if not require_token:
        return
    cookie = request.cookies.get("csrf_token", "")
    header = request.headers.get("X-CSRF-Token", "")
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
