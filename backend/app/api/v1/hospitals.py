"""Selected-hospital profile and platform-scope hospital lifecycle endpoints."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    CurrentPrincipal,
    get_database_session,
    get_platform_admin,
    record_audit,
    require_database,
    require_permission,
    set_actor_context,
    set_hospital_context,
    verify_csrf,
)
from app.auth.email import EmailDeliveryError
from app.auth.models import (
    Hospital,
    HospitalMembership,
    Invitation,
    PlatformRole,
    RefreshToken,
    Role,
    User,
    UserSession,
)
from app.auth.schemas import AccountStatusRequest, EmailRequest, HospitalCreateRequest
from app.auth.security import hash_opaque_token, new_opaque_token

router = APIRouter(tags=["hospitals"])


async def _create_admin_invitation(
    db: AsyncSession,
    request: Request,
    hospital: Hospital,
    recipient_email: str,
    actor_user_id: UUID,
) -> Invitation:
    """Create and email a hospital-admin invitation without returning its secret."""

    existing_user = await db.scalar(select(User).where(User.email == recipient_email))
    if existing_user is not None:
        existing_membership = await db.scalar(
            select(HospitalMembership).where(
                HospitalMembership.hospital_id == hospital.id,
                HospitalMembership.user_id == existing_user.id,
            )
        )
        if existing_membership is not None and existing_membership.status == "active":
            raise HTTPException(status_code=409, detail="An active membership already exists")
    role = await db.scalar(
        select(Role).where(Role.name == "hospital_admin", Role.scope == "hospital")
    )
    if role is None:
        raise HTTPException(status_code=500, detail="Role configuration is unavailable")
    pending = await db.scalar(
        select(Invitation).where(
            Invitation.hospital_id == hospital.id,
            Invitation.email == recipient_email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > datetime.now(UTC),
        )
    )
    if pending is not None:
        raise HTTPException(status_code=409, detail="An unexpired invitation already exists")

    raw_token = new_opaque_token()
    invitation = Invitation(
        hospital_id=hospital.id,
        email=recipient_email,
        role_id=role.id,
        token_hash=hash_opaque_token(raw_token),
        invited_by_user_id=actor_user_id,
        expires_at=datetime.now(UTC) + timedelta(hours=48),
    )
    db.add(invitation)
    await db.flush()
    await record_audit(
        db,
        request,
        "hospital.invitation.created",
        "success",
        actor_user_id=actor_user_id,
        hospital_id=hospital.id,
        metadata={"role": "hospital_admin"},
    )
    await db.commit()
    invitation_url = (
        request.app.state.settings.frontend_base_url.rstrip("/")
        + "/accept-invitation#token="
        + quote(raw_token, safe="")
    )
    try:
        await request.app.state.email_sender.send(
            recipient_email,
            "Hospital administrator invitation",
            f"You were invited to administer {hospital.name}. Accept within 48 hours:\n"
            f"{invitation_url}\n",
        )
    except EmailDeliveryError as exc:
        invitation.revoked_at = datetime.now(UTC)
        await record_audit(
            db,
            request,
            "hospital.invitation.delivery_failed",
            "error",
            actor_user_id=actor_user_id,
            hospital_id=hospital.id,
        )
        await db.commit()
        raise HTTPException(
            status_code=503, detail="Invitation email could not be delivered"
        ) from exc
    return invitation


@router.get("/hospitals/current")
async def current_hospital(
    membership: HospitalMembership = Depends(require_permission("hospital.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Return only the profile for the caller's validated active membership."""

    db = require_database(db)
    hospital = await db.get(Hospital, membership.hospital_id)
    if hospital is None:
        raise HTTPException(status_code=404, detail="Hospital not found")
    return {"id": hospital.id, "name": hospital.name, "status": hospital.status}


@router.get("/platform/hospitals")
async def list_hospitals(
    _: CurrentPrincipal = Depends(get_platform_admin),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[dict[str, object]]:
    """List tenant names only to an explicitly platform-scoped administrator."""

    db = require_database(db)
    rows = (await db.scalars(select(Hospital).order_by(Hospital.name))).all()
    return [{"id": row.id, "name": row.name, "status": row.status} for row in rows]


@router.post("/platform/hospitals", status_code=201)
async def create_hospital(
    body: HospitalCreateRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_platform_admin),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Create a tenant and send its first hospital-admin invitation."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    hospital = Hospital(name=body.name, status="active")
    db.add(hospital)
    await db.flush()
    await set_hospital_context(db, hospital.id)
    await record_audit(
        db,
        request,
        "platform.hospital.created",
        "success",
        actor_user_id=principal.user.id,
        hospital_id=hospital.id,
    )
    await _create_admin_invitation(db, request, hospital, body.admin_email, principal.user.id)
    return {
        "id": hospital.id,
        "name": hospital.name,
        "status": hospital.status,
        "admin_invitation": "sent",
    }


@router.post("/platform/hospitals/{hospital_id}/admin-invitations", status_code=201)
async def invite_hospital_admin(
    hospital_id: UUID,
    body: EmailRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_platform_admin),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Issue another first-admin invitation after an email delivery failure."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    hospital = await db.get(Hospital, hospital_id)
    if hospital is None or hospital.status != "active":
        raise HTTPException(status_code=404, detail="Hospital not found")
    await set_hospital_context(db, hospital.id)
    invitation = await _create_admin_invitation(
        db, request, hospital, body.email, principal.user.id
    )
    return {"id": invitation.id, "status": "sent", "expires_at": invitation.expires_at}


@router.patch("/platform/hospitals/{hospital_id}")
async def set_hospital_status(
    hospital_id: UUID,
    status_body: AccountStatusRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_platform_admin),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Suspend or reactivate a hospital without granting content access."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    hospital = await db.scalar(select(Hospital).where(Hospital.id == hospital_id).with_for_update())
    if hospital is None:
        raise HTTPException(status_code=404, detail="Hospital not found")
    hospital.status = status_body.status
    await record_audit(
        db,
        request,
        "platform.hospital.status_changed",
        "success",
        actor_user_id=principal.user.id,
        hospital_id=hospital_id,
        metadata={"status": status_body.status},
    )
    await db.commit()
    return {"id": hospital.id, "name": hospital.name, "status": hospital.status}


@router.patch("/platform/users/{user_id}/status")
async def set_user_status(
    user_id: UUID,
    status_body: AccountStatusRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_platform_admin),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, object]:
    """Activate a previously verified account or immediately suspend all its sessions."""

    verify_csrf(request)
    db = require_database(db)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if status_body.status == "active" and user.email_verified_at is None:
        raise HTTPException(status_code=409, detail="The account email must be verified first")
    if status_body.status == "suspended":
        has_platform_role = await db.scalar(
            select(PlatformRole.user_id)
            .join(Role, Role.id == PlatformRole.role_id)
            .where(
                PlatformRole.user_id == user.id,
                Role.scope == "platform",
                Role.name == "platform_admin",
            )
        )
        if has_platform_role is not None:
            another_admin = await db.scalar(
                select(PlatformRole.user_id)
                .join(Role, Role.id == PlatformRole.role_id)
                .join(User, User.id == PlatformRole.user_id)
                .where(
                    PlatformRole.user_id != user.id,
                    Role.scope == "platform",
                    Role.name == "platform_admin",
                    User.status == "active",
                )
                .limit(1)
            )
            if another_admin is None:
                raise HTTPException(
                    status_code=409,
                    detail="The platform must retain an active administrator",
                )
    user.status = status_body.status
    if status_body.status == "suspended":
        await set_actor_context(db, user.id)
        now = datetime.now(UTC)
        session_ids = select(UserSession.id).where(UserSession.user_id == user.id)
        await db.execute(
            update(UserSession).where(UserSession.user_id == user.id).values(revoked_at=now)
        )
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.session_id.in_(session_ids))
            .values(revoked_at=now)
        )
    await record_audit(
        db,
        request,
        "platform.user.status_changed",
        "success",
        actor_user_id=principal.user.id,
        target_user_id=user.id,
        metadata={"status": status_body.status},
    )
    await db.commit()
    return {"id": user.id, "status": user.status}
