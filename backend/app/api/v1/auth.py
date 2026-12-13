"""Invite-only authentication, session, and password recovery endpoints."""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.cookies import clear_auth_cookies, migrate_csrf_cookie, set_auth_cookies
from app.auth.dependencies import (
    CurrentPrincipal,
    get_current_principal,
    get_database_session,
    record_audit,
    require_database,
    set_actor_context,
    set_hospital_context,
    set_token_lookup_context,
    verify_csrf,
)
from app.auth.email import EmailDeliveryError
from app.auth.models import (
    ActionToken,
    Hospital,
    HospitalMembership,
    Invitation,
    MembershipPermissionGrant,
    MembershipRole,
    Permission,
    PlatformRole,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserSession,
)
from app.auth.rate_limit import enforce_rate_limit
from app.auth.schemas import (
    AcceptInvitationRequest,
    CurrentAccountResponse,
    EmailRequest,
    LoginRequest,
    MembershipSummary,
    PasswordResetRequest,
    SessionResponse,
)
from app.auth.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    ensure_utc,
    hash_opaque_token,
    hash_password,
    new_opaque_token,
    password_needs_rehash,
    verify_password,
)
from app.core.config import Settings

router = APIRouter(prefix="/auth", tags=["authentication"])
GENERIC_LOGIN_ERROR = "Email or password is incorrect, or the account is not active."
GENERIC_RESET_MESSAGE = (
    "If an active account matches that address, reset instructions will be sent."
)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _cookie_csrf_token() -> str:
    return secrets.token_urlsafe(24)


async def _deliver_password_reset(
    request: Request, user_id: UUID, email: str, reset_url: str
) -> None:
    """Deliver reset mail after the neutral HTTP response and audit delivery failures."""

    try:
        await request.app.state.email_sender.send(
            email,
            "Medical RAG password reset",
            "Use this single-use link within 30 minutes to reset your password:\n"
            f"{reset_url}\n\nIf you did not request this, ignore this message.",
        )
    except EmailDeliveryError:
        database = request.app.state.database
        if database is not None:
            async with database.session_factory() as audit_db:
                await set_actor_context(audit_db, user_id)
                await record_audit(
                    audit_db,
                    request,
                    "auth.password_reset.delivery_failed",
                    "error",
                    actor_user_id=user_id,
                    commit=True,
                )


def _create_session_tokens(request: Request, user: User, session_id: UUID) -> str:
    settings = _settings(request)
    return create_access_token(
        user.id,
        session_id,
        settings.auth_token_secret,
        timedelta(minutes=settings.auth_access_token_minutes),
    )


async def _new_session(
    db: AsyncSession, user: User, request: Request
) -> tuple[str, str, str, UUID]:
    settings = _settings(request)
    now = datetime.now(UTC)
    session_id = uuid4()
    refresh_raw = new_opaque_token()
    expires_at = now + timedelta(days=settings.auth_refresh_token_days)
    await set_actor_context(db, user.id)
    db.add(
        UserSession(
            id=session_id,
            user_id=user.id,
            user_agent=request.headers.get("user-agent", "")[:512] or None,
            expires_at=expires_at,
        )
    )
    # The refresh-token row has a database FK to this session. Persist the
    # parent first so login does not depend on ORM flush ordering.
    await db.flush()
    db.add(
        RefreshToken(
            session_id=session_id,
            user_id=user.id,
            token_hash=hash_opaque_token(refresh_raw),
            expires_at=expires_at,
        )
    )
    access = _create_session_tokens(request, user, session_id)
    csrf = _cookie_csrf_token()
    return access, refresh_raw, csrf, session_id


async def _emit_auth_cookies(
    response: Response, settings: Settings, access: str, refresh: str, csrf: str
) -> None:
    set_auth_cookies(response, settings, access, refresh, csrf)


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Authenticate active verified accounts and establish HttpOnly cookies."""

    db = require_database(db)
    if request.headers.get("origin") is not None:
        verify_csrf(request, require_token=False)
    await enforce_rate_limit(
        request,
        "login-ip",
        request.client.host if request.client else "unknown",
        limit=20,
        window_seconds=300,
    )
    await enforce_rate_limit(request, "login-email", body.email, limit=10, window_seconds=900)
    user = await db.scalar(select(User).where(User.email == body.email).with_for_update())
    stored_hash = user.password_hash if user and user.password_hash else DUMMY_PASSWORD_HASH
    password_valid = await asyncio.to_thread(verify_password, stored_hash, body.password)
    now = datetime.now(UTC)
    unlocked = user is not None and (
        user.locked_until is None or ensure_utc(user.locked_until) <= now
    )
    eligible = bool(
        user
        and user.status == "active"
        and user.email_verified_at is not None
        and user.password_hash
        and unlocked
    )
    if eligible and user is not None:
        await set_actor_context(db, user.id)
        has_hospital_membership = await db.scalar(
            select(HospitalMembership.id)
            .join(Hospital, Hospital.id == HospitalMembership.hospital_id)
            .where(
                HospitalMembership.user_id == user.id,
                HospitalMembership.status == "active",
                Hospital.status == "active",
            )
            .limit(1)
        )
        has_platform_role = await db.scalar(
            select(PlatformRole.user_id)
            .join(Role, Role.id == PlatformRole.role_id)
            .where(
                PlatformRole.user_id == user.id,
                Role.scope == "platform",
                Role.name == "platform_admin",
            )
            .limit(1)
        )
        eligible = has_hospital_membership is not None or has_platform_role is not None
    if not password_valid or not eligible:
        if user and user.password_hash:
            user.failed_login_count += 1
            if user.failed_login_count >= 5:
                user.failed_login_count = 0
                user.locked_until = now + timedelta(minutes=15)
        await record_audit(
            db,
            request,
            "auth.login.failed",
            "denied",
            actor_user_id=user.id if user else None,
            commit=True,
        )
        raise HTTPException(status_code=401, detail=GENERIC_LOGIN_ERROR)

    assert user is not None and user.password_hash is not None
    if password_needs_rehash(user.password_hash):
        user.password_hash = await asyncio.to_thread(hash_password, body.password)
    user.failed_login_count = 0
    user.locked_until = None
    access, refresh, csrf, session_id = await _new_session(db, user, request)
    await record_audit(db, request, "auth.login.succeeded", "success", actor_user_id=user.id)
    await db.commit()
    await _emit_auth_cookies(response, _settings(request), access, refresh, csrf)
    return {"status": "authenticated", "session_id": session_id}


@router.post("/accept-invitation", status_code=status.HTTP_201_CREATED)
async def accept_invitation(
    body: AcceptInvitationRequest,
    request: Request,
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Accept a single-use email invitation and activate a verified membership."""

    db = require_database(db)
    await enforce_rate_limit(
        request,
        "invite-accept-ip",
        request.client.host if request.client else "unknown",
        limit=10,
        window_seconds=3600,
    )
    invitation_hash = hash_opaque_token(body.token)
    await set_token_lookup_context(db, "app.invitation_token_hash", invitation_hash)
    invitation = await db.scalar(
        select(Invitation).where(Invitation.token_hash == invitation_hash).with_for_update()
    )
    now = datetime.now(UTC)
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or ensure_utc(invitation.expires_at) <= now
    ):
        await record_audit(db, request, "auth.invitation.accept.failed", "denied", commit=True)
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")

    await set_hospital_context(db, invitation.hospital_id)
    hospital = await db.get(Hospital, invitation.hospital_id)
    if hospital is None or hospital.status != "active":
        await record_audit(
            db,
            request,
            "auth.invitation.accept.failed",
            "denied",
            hospital_id=invitation.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")

    user = await db.scalar(select(User).where(User.email == invitation.email).with_for_update())
    if user is not None and user.status == "suspended":
        await record_audit(
            db,
            request,
            "auth.invitation.accept.failed",
            "denied",
            actor_user_id=user.id,
            hospital_id=invitation.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=403, detail="Suspended accounts cannot accept invitations")

    if user is None:
        user = User(
            email=invitation.email,
            password_hash=await asyncio.to_thread(hash_password, body.password),
            status="active",
            email_verified_at=now,
        )
        db.add(user)
        await db.flush()
    elif user.status == "invited":
        if user.password_hash is None:
            user.password_hash = await asyncio.to_thread(hash_password, body.password)
        elif not await asyncio.to_thread(verify_password, user.password_hash, body.password):
            await record_audit(
                db,
                request,
                "auth.invitation.accept.failed",
                "denied",
                actor_user_id=user.id,
                hospital_id=invitation.hospital_id,
                commit=True,
            )
            raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
        user.status = "active"
        user.email_verified_at = now
    elif user.status == "active" and user.email_verified_at is not None:
        if user.password_hash is None or not await asyncio.to_thread(
            verify_password, user.password_hash, body.password
        ):
            await record_audit(
                db,
                request,
                "auth.invitation.accept.failed",
                "denied",
                actor_user_id=user.id,
                hospital_id=invitation.hospital_id,
                commit=True,
            )
            raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
    elif user.status != "active" or user.email_verified_at is None:
        raise HTTPException(status_code=403, detail="Account cannot accept this invitation")

    await set_actor_context(db, user.id)
    membership = await db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.hospital_id == invitation.hospital_id,
            HospitalMembership.user_id == user.id,
        )
    )
    if membership is not None and membership.status == "active":
        await record_audit(
            db,
            request,
            "auth.invitation.accept.failed",
            "denied",
            actor_user_id=user.id,
            hospital_id=invitation.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=409, detail="An account already exists for this membership")

    if membership is None:
        membership = HospitalMembership(
            hospital_id=invitation.hospital_id, user_id=user.id, status="active"
        )
        db.add(membership)
        await db.flush()
    else:
        membership.status = "active"
        await db.execute(
            delete(MembershipRole).where(
                MembershipRole.hospital_id == invitation.hospital_id,
                MembershipRole.membership_id == membership.id,
            )
        )
        await db.execute(
            update(MembershipPermissionGrant)
            .where(
                MembershipPermissionGrant.hospital_id == invitation.hospital_id,
                MembershipPermissionGrant.membership_id == membership.id,
                MembershipPermissionGrant.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
    db.add(
        MembershipRole(
            hospital_id=invitation.hospital_id,
            membership_id=membership.id,
            role_id=invitation.role_id,
        )
    )
    invitation.accepted_at = now
    await record_audit(
        db,
        request,
        "auth.invitation.accepted",
        "success",
        actor_user_id=user.id,
        target_user_id=user.id,
        hospital_id=invitation.hospital_id,
    )
    await db.commit()
    return {"status": "account_activated", "message": "Invitation accepted. You can now sign in."}


@router.post("/refresh")
async def refresh_session(
    request: Request,
    response: Response,
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Rotate a single-use refresh token and revoke a family on replay."""

    verify_csrf(request)
    db = require_database(db)
    raw_token = request.cookies.get("refresh_token")
    if not raw_token:
        await record_audit(db, request, "auth.refresh.missing", "denied", commit=True)
        clear_auth_cookies(response, _settings(request))
        raise HTTPException(status_code=401, detail="Authentication required")
    await enforce_rate_limit(
        request,
        "refresh-ip",
        request.client.host if request.client else "unknown",
        limit=60,
        window_seconds=300,
    )
    token_hash = hash_opaque_token(raw_token)
    await set_token_lookup_context(db, "app.refresh_token_hash", token_hash)
    token = await db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    if token is None:
        await record_audit(db, request, "auth.refresh.invalid", "denied", commit=True)
        clear_auth_cookies(response, _settings(request))
        raise HTTPException(status_code=401, detail="Authentication required")

    await set_actor_context(db, token.user_id)
    session = await db.scalar(
        select(UserSession).where(UserSession.id == token.session_id).with_for_update()
    )
    user = await db.get(User, token.user_id)
    now = datetime.now(UTC)
    if token.consumed_at is not None:
        if session is not None and session.revoked_at is None:
            session.revoked_at = now
            await db.execute(
                update(RefreshToken)
                .where(RefreshToken.session_id == session.id)
                .values(revoked_at=now)
            )
        await record_audit(
            db,
            request,
            "auth.refresh.reuse_detected",
            "denied",
            actor_user_id=token.user_id,
            commit=True,
        )
        clear_auth_cookies(response, _settings(request))
        raise HTTPException(status_code=401, detail="Authentication required")
    if (
        token.revoked_at is not None
        or ensure_utc(token.expires_at) <= now
        or session is None
        or session.revoked_at is not None
        or ensure_utc(session.expires_at) <= now
        or user is None
        or user.status != "active"
        or user.email_verified_at is None
    ):
        await record_audit(
            db, request, "auth.refresh.denied", "denied", actor_user_id=token.user_id, commit=True
        )
        clear_auth_cookies(response, _settings(request))
        raise HTTPException(status_code=401, detail="Authentication required")

    new_raw = new_opaque_token()
    rotated = RefreshToken(
        session_id=session.id,
        user_id=user.id,
        token_hash=hash_opaque_token(new_raw),
        expires_at=session.expires_at,
    )
    db.add(rotated)
    await db.flush()
    token.consumed_at = now
    token.replaced_by_id = rotated.id
    session.last_seen_at = now
    access = _create_session_tokens(request, user, session.id)
    csrf = _cookie_csrf_token()
    await record_audit(db, request, "auth.refresh.rotated", "success", actor_user_id=user.id)
    await db.commit()
    set_auth_cookies(response, _settings(request), access, new_raw, csrf)
    return {"status": "refreshed"}


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Revoke the current server-side session and clear cookies."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    now = datetime.now(UTC)
    session = await db.get(UserSession, principal.session_id)
    if session is not None:
        session.revoked_at = now
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.session_id == principal.session_id)
            .values(revoked_at=now)
        )
    await record_audit(db, request, "auth.logout", "success", actor_user_id=principal.user.id)
    await db.commit()
    clear_auth_cookies(response, _settings(request))
    return {"status": "logged_out"}


@router.post("/logout-all")
async def logout_all(
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Revoke every session for the authenticated account."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    now = datetime.now(UTC)
    session_ids = select(UserSession.id).where(UserSession.user_id == principal.user.id)
    await db.execute(
        update(UserSession).where(UserSession.user_id == principal.user.id).values(revoked_at=now)
    )
    await db.execute(
        update(RefreshToken).where(RefreshToken.session_id.in_(session_ids)).values(revoked_at=now)
    )
    await record_audit(db, request, "auth.logout_all", "success", actor_user_id=principal.user.id)
    await db.commit()
    clear_auth_cookies(response, _settings(request))
    return {"status": "logged_out_all"}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    body: EmailRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Queue a non-enumerating, single-use password reset email."""

    db = require_database(db)
    ip = request.client.host if request.client else "unknown"
    await enforce_rate_limit(request, "reset-request-ip", ip, limit=10, window_seconds=3600)
    await enforce_rate_limit(
        request, "reset-request-email", body.email, limit=3, window_seconds=3600
    )
    user = await db.scalar(select(User).where(User.email == body.email))
    if user is not None and user.status == "active" and user.email_verified_at is not None:
        await set_actor_context(db, user.id)
        now = datetime.now(UTC)
        await db.execute(
            update(ActionToken)
            .where(
                ActionToken.user_id == user.id,
                ActionToken.purpose == "password_reset",
                ActionToken.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        raw_token = new_opaque_token()
        action = ActionToken(
            user_id=user.id,
            purpose="password_reset",
            token_hash=hash_opaque_token(raw_token),
            expires_at=now + timedelta(minutes=30),
        )
        db.add(action)
        await record_audit(
            db, request, "auth.password_reset.requested", "accepted", actor_user_id=user.id
        )
        await db.commit()
        reset_url = (
            _settings(request).frontend_base_url.rstrip("/")
            + "/reset-password#token="
            + quote(raw_token, safe="")
        )
        background_tasks.add_task(_deliver_password_reset, request, user.id, user.email, reset_url)
    else:
        await record_audit(db, request, "auth.password_reset.requested", "accepted", commit=True)
    return {"message": GENERIC_RESET_MESSAGE}


@router.post("/reset-password")
async def reset_password(
    body: PasswordResetRequest,
    request: Request,
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, str]:
    """Consume a valid single-use reset and revoke all previously issued sessions."""

    db = require_database(db)
    await enforce_rate_limit(
        request,
        "reset-complete-ip",
        request.client.host if request.client else "unknown",
        limit=8,
        window_seconds=3600,
    )
    token_hash = hash_opaque_token(body.token)
    await set_token_lookup_context(db, "app.action_token_hash", token_hash)
    action = await db.scalar(
        select(ActionToken)
        .where(ActionToken.token_hash == token_hash, ActionToken.purpose == "password_reset")
        .with_for_update()
    )
    now = datetime.now(UTC)
    if action is None or action.consumed_at is not None or ensure_utc(action.expires_at) <= now:
        await record_audit(db, request, "auth.password_reset.failed", "denied", commit=True)
        raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
    await set_actor_context(db, action.user_id)
    user = await db.get(User, action.user_id)
    if user is None or user.status != "active":
        await record_audit(
            db,
            request,
            "auth.password_reset.failed",
            "denied",
            actor_user_id=action.user_id,
            commit=True,
        )
        raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
    user.password_hash = await asyncio.to_thread(hash_password, body.password)
    user.failed_login_count = 0
    user.locked_until = None
    action.consumed_at = now
    session_ids = select(UserSession.id).where(UserSession.user_id == user.id)
    await db.execute(
        update(UserSession).where(UserSession.user_id == user.id).values(revoked_at=now)
    )
    await db.execute(
        update(RefreshToken).where(RefreshToken.session_id.in_(session_ids)).values(revoked_at=now)
    )
    await record_audit(
        db, request, "auth.password_reset.completed", "success", actor_user_id=user.id
    )
    await db.commit()
    return {"status": "password_reset"}


@router.get("/me", response_model=CurrentAccountResponse)
async def current_account(
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> CurrentAccountResponse:
    """Return the account's explicit memberships without revealing other users."""

    db = require_database(db)
    migrate_csrf_cookie(request, response, _settings(request))
    await set_actor_context(db, principal.user.id)
    rows = (
        await db.execute(
            select(HospitalMembership, Hospital)
            .join(Hospital, Hospital.id == HospitalMembership.hospital_id)
            .where(
                HospitalMembership.user_id == principal.user.id,
                HospitalMembership.status == "active",
                Hospital.status == "active",
            )
            .order_by(Hospital.name)
        )
    ).all()
    memberships: list[MembershipSummary] = []
    for membership, hospital in rows:
        await set_hospital_context(db, hospital.id)
        roles = (
            await db.scalars(
                select(Role.name)
                .join(MembershipRole, MembershipRole.role_id == Role.id)
                .where(
                    MembershipRole.hospital_id == hospital.id,
                    MembershipRole.membership_id == membership.id,
                )
            )
        ).all()
        permission_codes = (
            await db.scalars(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .join(Role, Role.id == RolePermission.role_id)
                .join(MembershipRole, MembershipRole.role_id == Role.id)
                .where(
                    MembershipRole.hospital_id == hospital.id,
                    MembershipRole.membership_id == membership.id,
                )
            )
        ).all()
        memberships.append(
            MembershipSummary(
                hospital_id=hospital.id,
                hospital_name=hospital.name,
                status=membership.status,
                roles=sorted(set(roles)),
                permissions=sorted(set(permission_codes)),
            )
        )
    return CurrentAccountResponse(
        id=principal.user.id,
        email=principal.user.email,
        status=principal.user.status,
        memberships=memberships,
    )


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[SessionResponse]:
    """List only the authenticated user's active and revoked session metadata."""

    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    rows = (
        await db.scalars(
            select(UserSession)
            .where(UserSession.user_id == principal.user.id)
            .order_by(UserSession.created_at.desc())
            .limit(50)
        )
    ).all()
    return [
        SessionResponse(
            id=row.id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            expires_at=row.expires_at,
            user_agent=row.user_agent,
            current=row.id == principal.session_id,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Revoke one session owned by the current user; unknown IDs are not disclosed."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    session = await db.scalar(
        select(UserSession).where(
            UserSession.id == session_id, UserSession.user_id == principal.user.id
        )
    )
    if session is None:
        await record_audit(
            db,
            request,
            "auth.session.revoke_denied",
            "denied",
            actor_user_id=principal.user.id,
            target_user_id=principal.user.id,
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Session not found")
    now = datetime.now(UTC)
    session.revoked_at = now
    await db.execute(
        update(RefreshToken).where(RefreshToken.session_id == session_id).values(revoked_at=now)
    )
    await record_audit(
        db,
        request,
        "auth.session.revoked",
        "success",
        actor_user_id=principal.user.id,
        target_user_id=principal.user.id,
    )
    await db.commit()
    if session_id == principal.session_id:
        clear_auth_cookies(response, _settings(request))
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
