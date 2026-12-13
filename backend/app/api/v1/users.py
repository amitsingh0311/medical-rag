"""Hospital-scoped member invitation and role administration."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    CurrentPrincipal,
    get_current_principal,
    get_database_session,
    record_audit,
    require_database,
    require_permission,
    set_actor_context,
    verify_csrf,
)
from app.auth.email import EmailDeliveryError
from app.auth.models import (
    HospitalMembership,
    Invitation,
    MembershipPermissionGrant,
    MembershipRole,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.auth.rate_limit import enforce_rate_limit
from app.auth.schemas import (
    InvitationCreatedResponse,
    InvitationSummary,
    InviteUserRequest,
    UpdateMembershipRequest,
    UserMembershipResponse,
)
from app.auth.security import hash_opaque_token, new_opaque_token

router = APIRouter(prefix="/users", tags=["hospital users"])
ASSIGNABLE_PERMISSIONS = {"chat.use", "knowledge_base.read", "document.read"}


async def _role_for_name(db: AsyncSession, role_name: str) -> Role:
    role = await db.scalar(select(Role).where(Role.name == role_name, Role.scope == "hospital"))
    if role is None:
        raise HTTPException(status_code=500, detail="Role configuration is unavailable")
    return role


async def _membership_roles(db: AsyncSession, hospital_id: UUID, membership_id: UUID) -> list[str]:
    values = await db.scalars(
        select(Role.name)
        .join(MembershipRole, MembershipRole.role_id == Role.id)
        .where(
            MembershipRole.hospital_id == hospital_id,
            MembershipRole.membership_id == membership_id,
            Role.scope == "hospital",
        )
        .order_by(Role.name)
    )
    return list(values.all())


async def _effective_permissions(
    db: AsyncSession, hospital_id: UUID, membership_id: UUID
) -> list[str]:
    role_codes = await db.scalars(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(Role, Role.id == RolePermission.role_id)
        .join(MembershipRole, MembershipRole.role_id == Role.id)
        .where(
            MembershipRole.hospital_id == hospital_id,
            MembershipRole.membership_id == membership_id,
            Role.scope == "hospital",
        )
    )
    grant_codes = await db.scalars(
        select(Permission.code)
        .join(MembershipPermissionGrant, MembershipPermissionGrant.permission_id == Permission.id)
        .where(
            MembershipPermissionGrant.hospital_id == hospital_id,
            MembershipPermissionGrant.membership_id == membership_id,
            MembershipPermissionGrant.revoked_at.is_(None),
            (
                MembershipPermissionGrant.expires_at.is_(None)
                | (MembershipPermissionGrant.expires_at > datetime.now(UTC))
            ),
        )
    )
    return sorted(set(role_codes.all()) | set(grant_codes.all()))


@router.get("", response_model=list[UserMembershipResponse])
async def list_members(
    membership: HospitalMembership = Depends(require_permission("membership.read")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[UserMembershipResponse]:
    """List members of only the authenticated user's selected hospital."""

    db = require_database(db)
    rows = (
        await db.execute(
            select(HospitalMembership, User)
            .join(User, User.id == HospitalMembership.user_id)
            .where(HospitalMembership.hospital_id == membership.hospital_id)
            .order_by(User.email)
            .limit(200)
        )
    ).all()
    response: list[UserMembershipResponse] = []
    for item, user in rows:
        response.append(
            UserMembershipResponse(
                user_id=user.id,
                email=user.email,
                account_status=user.status,
                membership_status=item.status,
                roles=await _membership_roles(db, item.hospital_id, item.id),
                permissions=await _effective_permissions(db, item.hospital_id, item.id),
            )
        )
    return response


@router.post("/invite", response_model=InvitationCreatedResponse, status_code=201)
async def invite_member(
    body: InviteUserRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_current_principal),
    membership: HospitalMembership = Depends(require_permission("membership.invite")),
    db: AsyncSession | None = Depends(get_database_session),
) -> InvitationCreatedResponse:
    """Create a hospital-scoped invitation and deliver its secret only by email."""

    verify_csrf(request)
    db = require_database(db)
    await enforce_rate_limit(
        request,
        "invite-admin",
        str(principal.user.id),
        limit=30,
        window_seconds=3600,
    )
    existing_membership = await db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.hospital_id == membership.hospital_id,
            HospitalMembership.user_id
            == select(User.id).where(User.email == body.email).scalar_subquery(),
        )
    )
    if existing_membership is not None and existing_membership.status == "active":
        raise HTTPException(status_code=409, detail="An active membership already exists")
    pending = await db.scalar(
        select(Invitation).where(
            Invitation.hospital_id == membership.hospital_id,
            Invitation.email == body.email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > datetime.now(UTC),
        )
    )
    if pending is not None:
        raise HTTPException(status_code=409, detail="An unexpired invitation already exists")

    role = await _role_for_name(db, body.role)
    raw_token = new_opaque_token()
    expires_at = datetime.now(UTC) + timedelta(hours=48)
    invitation = Invitation(
        hospital_id=membership.hospital_id,
        email=body.email,
        role_id=role.id,
        token_hash=hash_opaque_token(raw_token),
        invited_by_user_id=principal.user.id,
        expires_at=expires_at,
    )
    db.add(invitation)
    await db.flush()
    await record_audit(
        db,
        request,
        "hospital.invitation.created",
        "success",
        actor_user_id=principal.user.id,
        hospital_id=membership.hospital_id,
        metadata={"role": body.role},
    )
    await db.commit()

    invitation_url = (
        request.app.state.settings.frontend_base_url.rstrip("/")
        + "/accept-invitation#token="
        + quote(raw_token, safe="")
    )
    try:
        await request.app.state.email_sender.send(
            body.email,
            "Invitation to Medical RAG",
            f"You were invited to join a hospital knowledge workspace as {body.role}. "
            f"Accept this invitation within 48 hours:\n{invitation_url}\n",
        )
    except EmailDeliveryError:
        invitation.revoked_at = datetime.now(UTC)
        await record_audit(
            db,
            request,
            "hospital.invitation.delivery_failed",
            "error",
            actor_user_id=principal.user.id,
            hospital_id=membership.hospital_id,
        )
        await db.commit()
        raise HTTPException(
            status_code=503, detail="Invitation email could not be delivered"
        ) from None

    return InvitationCreatedResponse(
        id=invitation.id,
        email=invitation.email,
        role=body.role,
        expires_at=invitation.expires_at,
    )


@router.get("/invitations", response_model=list[InvitationSummary])
async def list_invitations(
    membership: HospitalMembership = Depends(require_permission("membership.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[InvitationSummary]:
    """List selected-hospital invitation metadata without exposing token hashes."""

    db = require_database(db)
    rows = (
        await db.execute(
            select(Invitation, Role.name)
            .join(Role, Role.id == Invitation.role_id)
            .where(Invitation.hospital_id == membership.hospital_id)
            .order_by(Invitation.created_at.desc())
            .limit(200)
        )
    ).all()
    return [
        InvitationSummary(
            id=invitation.id,
            email=invitation.email,
            role=role_name,
            expires_at=invitation.expires_at,
            accepted=invitation.accepted_at is not None,
            revoked=invitation.revoked_at is not None,
        )
        for invitation, role_name in rows
    ]


@router.patch("/{user_id}", response_model=UserMembershipResponse)
async def update_member(
    user_id: UUID,
    body: UpdateMembershipRequest,
    request: Request,
    principal: CurrentPrincipal = Depends(get_current_principal),
    membership: HospitalMembership = Depends(require_permission("membership.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> UserMembershipResponse:
    """Change one same-hospital membership's status, roles, or explicit grants."""

    verify_csrf(request)
    db = require_database(db)
    await set_actor_context(db, principal.user.id)
    target_membership = await db.scalar(
        select(HospitalMembership)
        .where(
            HospitalMembership.hospital_id == membership.hospital_id,
            HospitalMembership.user_id == user_id,
        )
        .with_for_update()
    )
    user = await db.get(User, user_id)
    if target_membership is None or user is None:
        await record_audit(
            db,
            request,
            "hospital.membership.denied",
            "denied",
            actor_user_id=principal.user.id,
            target_user_id=user_id,
            hospital_id=membership.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Member not found")
    current_roles = await _membership_roles(db, membership.hospital_id, target_membership.id)
    next_roles = sorted(set(body.roles)) if body.roles is not None else current_roles
    next_status = body.status if body.status is not None else target_membership.status
    if "hospital_admin" in current_roles and (
        "hospital_admin" not in next_roles or next_status != "active"
    ):
        other_admins = await db.scalar(
            select(HospitalMembership.id)
            .join(MembershipRole, MembershipRole.membership_id == HospitalMembership.id)
            .join(Role, Role.id == MembershipRole.role_id)
            .where(
                HospitalMembership.hospital_id == membership.hospital_id,
                HospitalMembership.status == "active",
                MembershipRole.hospital_id == membership.hospital_id,
                Role.scope == "hospital",
                Role.name == "hospital_admin",
                HospitalMembership.user_id != user_id,
            )
            .limit(1)
        )
        if other_admins is None:
            raise HTTPException(
                status_code=409, detail="A hospital must retain an active administrator"
            )

    if body.roles is not None:
        await db.execute(
            delete(MembershipRole).where(
                MembershipRole.hospital_id == membership.hospital_id,
                MembershipRole.membership_id == target_membership.id,
            )
        )
        for role_name in next_roles:
            role = await _role_for_name(db, role_name)
            db.add(
                MembershipRole(
                    hospital_id=membership.hospital_id,
                    membership_id=target_membership.id,
                    role_id=role.id,
                )
            )

    if body.permissions is not None:
        now = datetime.now(UTC)
        current_grants = (
            await db.scalars(
                select(MembershipPermissionGrant).where(
                    MembershipPermissionGrant.hospital_id == membership.hospital_id,
                    MembershipPermissionGrant.membership_id == target_membership.id,
                )
            )
        ).all()
        desired = set(body.permissions)
        for grant in current_grants:
            permission = await db.get(Permission, grant.permission_id)
            if permission is not None and permission.code in ASSIGNABLE_PERMISSIONS:
                grant.revoked_at = None if permission.code in desired else now
        for permission_code in desired:
            permission = await db.scalar(
                select(Permission).where(Permission.code == permission_code)
            )
            if permission is None:
                raise HTTPException(
                    status_code=500, detail="Permission configuration is unavailable"
                )
            grant = next(
                (value for value in current_grants if value.permission_id == permission.id),
                None,
            )
            if grant is None:
                db.add(
                    MembershipPermissionGrant(
                        hospital_id=membership.hospital_id,
                        membership_id=target_membership.id,
                        permission_id=permission.id,
                        granted_by_user_id=principal.user.id,
                    )
                )

    target_membership.status = next_status
    await record_audit(
        db,
        request,
        "hospital.membership.revoked"
        if next_status == "revoked"
        else "hospital.membership.updated",
        "success",
        actor_user_id=principal.user.id,
        target_user_id=user_id,
        hospital_id=membership.hospital_id,
        metadata={
            "status": next_status,
            "roles_changed": "true" if body.roles is not None else "false",
            "permissions_changed": "true" if body.permissions is not None else "false",
        },
    )
    next_role_codes = await _membership_roles(db, membership.hospital_id, target_membership.id)
    next_permission_codes = await _effective_permissions(
        db, membership.hospital_id, target_membership.id
    )
    result = UserMembershipResponse(
        user_id=user.id,
        email=user.email,
        account_status=user.status,
        membership_status=next_status,
        roles=next_role_codes,
        permissions=next_permission_codes,
    )
    await db.commit()
    return result


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_member(
    user_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    membership: HospitalMembership = Depends(require_permission("membership.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Revoke only the selected hospital membership, preserving other memberships."""

    verify_csrf(request)
    db = require_database(db)
    target = await db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.hospital_id == membership.hospital_id,
            HospitalMembership.user_id == user_id,
        )
    )
    if target is None:
        await record_audit(
            db,
            request,
            "hospital.membership.denied",
            "denied",
            actor_user_id=principal.user.id,
            target_user_id=user_id,
            hospital_id=membership.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Member not found")
    request_data = UpdateMembershipRequest(status="revoked")
    await update_member(
        user_id=user_id,
        body=request_data,
        request=request,
        principal=principal,
        membership=membership,
        db=db,
    )
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    invitation_id: UUID,
    request: Request,
    response: Response,
    principal: CurrentPrincipal = Depends(get_current_principal),
    membership: HospitalMembership = Depends(require_permission("membership.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    """Revoke a pending invitation within the currently selected hospital."""

    verify_csrf(request)
    db = require_database(db)
    invitation = await db.scalar(
        select(Invitation).where(
            Invitation.id == invitation_id,
            Invitation.hospital_id == membership.hospital_id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    )
    if invitation is None:
        await record_audit(
            db,
            request,
            "hospital.invitation.denied",
            "denied",
            actor_user_id=principal.user.id,
            hospital_id=membership.hospital_id,
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Invitation not found")
    invitation.revoked_at = datetime.now(UTC)
    await record_audit(
        db,
        request,
        "hospital.invitation.revoked",
        "success",
        actor_user_id=principal.user.id,
        hospital_id=membership.hospital_id,
    )
    await db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
