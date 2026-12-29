"""Stage 2 auth and authorization integration tests using isolated SQLite state."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.dependencies import require_permission
from app.auth.models import (
    AuditEvent,
    Hospital,
    HospitalMembership,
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
from app.auth.security import hash_password, verify_password
from app.core.config import Settings
from app.db.base import Base
from app.documents.models import (
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
    KnowledgeBaseGrant,
)
from app.documents.storage import PrivateFilesystemStorage
from app.main import create_app
from app.rag.schemas import ChatMetadata, ChatResponse, ChatSafety

ROLE_PERMISSIONS = {
    "platform_admin": ["platform.hospital.manage"],
    "hospital_admin": [
        "hospital.read",
        "hospital.settings.manage",
        "membership.invite",
        "membership.read",
        "membership.manage",
        "knowledge_base.manage",
        "knowledge_base.read",
        "document.manage",
        "document.read",
        "document.approve",
    ],
    "doctor": ["hospital.read", "chat.use", "knowledge_base.read", "document.read"],
    "hospital_staff": ["hospital.read"],
}
PERMISSION_DESCRIPTIONS = {
    "platform.hospital.manage": "Create and suspend hospitals",
    "hospital.read": "Read the selected hospital profile",
    "hospital.settings.manage": "Manage own hospital settings",
    "membership.invite": "Invite users to own hospital",
    "membership.read": "List own hospital memberships",
    "membership.manage": "Manage own hospital memberships",
    "chat.use": "Use medical knowledge chat",
    "knowledge_base.read": "Read assigned knowledge bases",
    "document.read": "Read assigned documents",
    "knowledge_base.manage": "Create knowledge bases and manage membership access",
    "document.manage": "Upload and manage hospital documents",
    "document.approve": "Approve or revoke document versions",
}


class RedisStub:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def eval(self, _script: str, _keys: int, key: str, ttl: int) -> list[int]:
        count = self.counts.get(key, 0) + 1
        self.counts[key] = count
        return [count, ttl]


class EmailStub:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str, str]] = []

    async def send(self, recipient: str, subject: str, body: str) -> None:
        self.messages.append((recipient, subject, body))


@dataclass
class AuthHarness:
    app: object
    engine: object
    session_factory: object
    redis: RedisStub
    email: EmailStub
    platform_user_id: UUID
    hospital_admin_id: UUID
    doctor_id: UUID
    hospital_a_id: UUID
    hospital_b_id: UUID

    @contextmanager
    def open_client(self) -> Iterator[TestClient]:
        with TestClient(self.app) as client:
            client.app.state.database = SimpleNamespace(session_factory=self.session_factory)
            client.app.state.redis = self.redis
            client.app.state.email_sender = self.email
            yield client

    async def events(self) -> list[AuditEvent]:
        async with self.session_factory() as session:
            return list((await session.scalars(select(AuditEvent))).all())


@pytest.fixture
def auth_harness(tmp_path) -> Iterator[AuthHarness]:
    db_path = tmp_path / "auth-tests.sqlite3"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    ids = {
        "platform_admin": uuid4(),
        "hospital_admin": uuid4(),
        "doctor": uuid4(),
        "hospital_staff": uuid4(),
    }
    permissions = {
        code: Permission(id=uuid4(), code=code, description=desc)
        for code, desc in PERMISSION_DESCRIPTIONS.items()
    }
    role_rows = {
        name: Role(
            id=role_id,
            name=name,
            scope="platform" if name == "platform_admin" else "hospital",
        )
        for name, role_id in ids.items()
    }
    hospital_a_id, hospital_b_id = uuid4(), uuid4()
    platform_user_id, hospital_admin_id, doctor_id = uuid4(), uuid4(), uuid4()

    async def initialize() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            session.add_all([*permissions.values(), *role_rows.values()])
            await session.flush()
            for role_name, codes in ROLE_PERMISSIONS.items():
                for code in codes:
                    session.add(
                        RolePermission(
                            role_id=role_rows[role_name].id,
                            permission_id=permissions[code].id,
                        )
                    )
            session.add_all(
                [
                    Hospital(id=hospital_a_id, name="Hospital A"),
                    Hospital(id=hospital_b_id, name="Hospital B"),
                ]
            )
            platform_user = User(
                id=platform_user_id,
                email="platform@example.test",
                password_hash=hash_password("platform-admin-password"),
                status="active",
                email_verified_at=datetime.now(UTC),
            )
            hospital_admin = User(
                id=hospital_admin_id,
                email="admin-a@example.test",
                password_hash=hash_password("hospital-admin-password"),
                status="active",
                email_verified_at=datetime.now(UTC),
            )
            doctor = User(
                id=doctor_id,
                email="doctor-a@example.test",
                password_hash=hash_password("doctor-account-password"),
                status="active",
                email_verified_at=datetime.now(UTC),
            )
            session.add_all([platform_user, hospital_admin, doctor])
            await session.flush()
            admin_membership = HospitalMembership(
                id=uuid4(), hospital_id=hospital_a_id, user_id=hospital_admin.id, status="active"
            )
            doctor_membership = HospitalMembership(
                id=uuid4(), hospital_id=hospital_a_id, user_id=doctor.id, status="active"
            )
            session.add_all([admin_membership, doctor_membership])
            await session.flush()
            session.add_all(
                [
                    PlatformRole(user_id=platform_user.id, role_id=role_rows["platform_admin"].id),
                    MembershipRole(
                        hospital_id=hospital_a_id,
                        membership_id=admin_membership.id,
                        role_id=role_rows["hospital_admin"].id,
                    ),
                    MembershipRole(
                        hospital_id=hospital_a_id,
                        membership_id=doctor_membership.id,
                        role_id=role_rows["doctor"].id,
                    ),
                ]
            )
            await session.commit()
        await engine.dispose()

    asyncio.run(initialize())
    settings = Settings(
        app_env="test",
        auth_token_secret="test-only-secret-with-at-least-32-bytes",
        database_url=None,
        redis_url=None,
        cors_allowed_origins=["http://localhost:5173"],
    )
    app = create_app(settings)
    harness = AuthHarness(
        app=app,
        engine=engine,
        session_factory=session_factory,
        redis=RedisStub(),
        email=EmailStub(),
        platform_user_id=platform_user_id,
        hospital_admin_id=hospital_admin_id,
        doctor_id=doctor_id,
        hospital_a_id=hospital_a_id,
        hospital_b_id=hospital_b_id,
    )
    yield harness
    asyncio.run(engine.dispose())


def login(client: TestClient, email: str, password: str) -> None:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text


def csrf_headers(client: TestClient, hospital_id: UUID | None = None) -> dict[str, str]:
    headers = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
    if hospital_id is not None:
        headers["X-Hospital-ID"] = str(hospital_id)
    return headers


def invitation_token(body: str) -> str:
    match = re.search(r"[?#&]token=([^\s]+)", body)
    assert match is not None
    return match.group(1)


def test_anonymous_user_cannot_access_current_account(auth_harness: AuthHarness) -> None:
    with auth_harness.open_client() as client:
        response = client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_chat_permission_is_checked_before_rag_service(auth_harness: AuthHarness) -> None:
    class MustNotRunRagService:
        called = False

        async def answer(self, *_args, **_kwargs):
            self.called = True
            raise AssertionError("RAG service must not run for a member without chat.use")

    with auth_harness.open_client() as client:
        login(client, "admin-a@example.test", "hospital-admin-password")
        service = MustNotRunRagService()
        client.app.state.rag_service = service
        response = client.post(
            "/api/v1/chat",
            json={
                "question": "What does an approved source say?",
                "knowledge_base_ids": [str(uuid4())],
            },
            headers=csrf_headers(client, auth_harness.hospital_a_id),
        )

    assert response.status_code == 403
    assert service.called is False


def test_authorized_chat_request_is_scoped_to_selected_hospital(auth_harness: AuthHarness) -> None:
    class CapturingRagService:
        call = None

        async def answer(self, body, *, session, hospital_id, membership_id):
            self.call = (body, session, hospital_id, membership_id)
            return ChatResponse(
                message_id=uuid4(),
                status="abstained",
                answer="No approved evidence was found.",
                citations=[],
                limitations=["No matching approved passage."],
                safety=ChatSafety(classification="knowledge_lookup"),
                metadata=ChatMetadata(retrieved_count=0, latency_ms=1),
            )

    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        service = CapturingRagService()
        client.app.state.rag_service = service
        selected_kb = uuid4()
        response = client.post(
            "/api/v1/chat",
            json={
                "question": "What does the synthetic reference say?",
                "knowledge_base_ids": [str(selected_kb)],
            },
            headers=csrf_headers(client, auth_harness.hospital_a_id),
        )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["status"] == "abstained"
    assert service.call is not None
    body, _session, hospital_id, _membership_id = service.call
    assert body.knowledge_base_ids == [selected_kb]
    assert hospital_id == auth_harness.hospital_a_id


def test_password_hash_is_argon2id_and_verifies_only_matching_secret() -> None:
    password_hash = hash_password("a-strong-medical-rag-password")

    assert password_hash.startswith("$argon2id$")
    assert verify_password(password_hash, "a-strong-medical-rag-password")
    assert not verify_password(password_hash, "a-different-password")


def test_login_uses_http_only_cookie_and_logout_all_revokes_session(
    auth_harness: AuthHarness,
) -> None:
    with auth_harness.open_client() as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "doctor-a@example.test", "password": "doctor-account-password"},
        )
        assert response.status_code == 200
        set_cookie = response.headers.get_list("set-cookie")
        assert any("access_token=" in item and "HttpOnly" in item for item in set_cookie)
        assert any("refresh_token=" in item and "HttpOnly" in item for item in set_cookie)
        assert any(
            "csrf_token=" in item and "Path=/;" in item and "SameSite=strict" in item
            for item in set_cookie
        )
        assert client.get("/api/v1/auth/sessions").json()[0]["current"] is True

        async def assert_refresh_token_has_session() -> None:
            async with auth_harness.session_factory() as db:
                session = await db.scalar(select(UserSession))
                refresh_token = await db.scalar(select(RefreshToken))
                assert session is not None
                assert refresh_token is not None
                assert refresh_token.session_id == session.id

        asyncio.run(assert_refresh_token_has_session())

        missing_csrf = client.post("/api/v1/auth/logout-all")
        assert missing_csrf.status_code == 403
        logout = client.post("/api/v1/auth/logout-all", headers=csrf_headers(client))
        assert logout.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401


def test_current_account_migrates_legacy_csrf_cookie_to_frontend_path(
    auth_harness: AuthHarness,
) -> None:
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        access_token = client.cookies.get("access_token")
        response = client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"access_token={access_token}; csrf_token=legacy-token"},
        )

    assert response.status_code == 200
    set_cookies = response.headers.get_list("set-cookie")
    assert any("csrf_token=legacy-token" in item and "Path=/;" in item for item in set_cookies)
    assert any("Path=/api/v1;" in item and "Max-Age=0" in item for item in set_cookies)


def test_invitation_staff_denial_cross_hospital_scope_and_audit(
    auth_harness: AuthHarness,
) -> None:
    with auth_harness.open_client() as client:
        login(client, "admin-a@example.test", "hospital-admin-password")
        invited = client.post(
            "/api/v1/users/invite",
            headers=csrf_headers(client, auth_harness.hospital_a_id),
            json={"email": "staff-a@example.test", "role": "hospital_staff"},
        )
        assert invited.status_code == 201
        invite_token = invitation_token(auth_harness.email.messages[-1][2])
        accepted = client.post(
            "/api/v1/auth/accept-invitation",
            json={"token": invite_token, "password": "staff-account-password"},
        )
        assert accepted.status_code == 201
        client.cookies.clear()
        login(client, "staff-a@example.test", "staff-account-password")

        async def doctor_only_probe() -> dict[str, str]:
            return {"status": "authorized"}

        client.app.add_api_route(
            "/api/v1/test/doctor-only",
            doctor_only_probe,
            methods=["GET"],
            dependencies=[Depends(require_permission("chat.use"))],
        )
        doctor_only = client.get(
            "/api/v1/test/doctor-only",
            headers={"X-Hospital-ID": str(auth_harness.hospital_a_id)},
        )
        assert doctor_only.status_code == 403
        denied = client.get(
            "/api/v1/users", headers={"X-Hospital-ID": str(auth_harness.hospital_a_id)}
        )
        assert denied.status_code == 403

        client.cookies.clear()
        login(client, "admin-a@example.test", "hospital-admin-password")
        cross_hospital = client.get(
            "/api/v1/users", headers={"X-Hospital-ID": str(auth_harness.hospital_b_id)}
        )
        assert cross_hospital.status_code == 404

    events = asyncio.run(auth_harness.events())
    codes = {event.event_code for event in events}
    assert "auth.permission.denied" in codes
    assert "hospital.membership.denied" in codes


def test_refresh_token_reuse_revokes_the_session_family(auth_harness: AuthHarness) -> None:
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        old_refresh = client.cookies.get("refresh_token")
        old_access = client.cookies.get("access_token")
        assert old_refresh and old_access
        rotated = client.post("/api/v1/auth/refresh", headers=csrf_headers(client))
        assert rotated.status_code == 200
        current_csrf = client.cookies.get("csrf_token")
        replay = client.post(
            "/api/v1/auth/refresh",
            headers={
                "Cookie": f"refresh_token={old_refresh}; csrf_token={current_csrf}",
                "X-CSRF-Token": current_csrf or "",
            },
        )
        assert replay.status_code == 401
        old_access_response = client.get(
            "/api/v1/auth/me", headers={"Cookie": f"access_token={old_access}"}
        )
        assert old_access_response.status_code == 401

    events = asyncio.run(auth_harness.events())
    assert any(event.event_code == "auth.refresh.reuse_detected" for event in events)


def test_platform_suspension_revokes_existing_sessions(auth_harness: AuthHarness) -> None:
    with auth_harness.open_client() as doctor_client:
        login(doctor_client, "doctor-a@example.test", "doctor-account-password")
        old_access = doctor_client.cookies.get("access_token")
        old_refresh = doctor_client.cookies.get("refresh_token")
        csrf = doctor_client.cookies.get("csrf_token")
        assert old_access and old_refresh and csrf

    with auth_harness.open_client() as admin_client:
        login(admin_client, "platform@example.test", "platform-admin-password")
        response = admin_client.patch(
            f"/api/v1/platform/users/{auth_harness.doctor_id}/status",
            headers=csrf_headers(admin_client),
            json={"status": "suspended"},
        )
        assert response.status_code == 200

    with auth_harness.open_client() as doctor_client:
        account = doctor_client.get(
            "/api/v1/auth/me", headers={"Cookie": f"access_token={old_access}"}
        )
        assert account.status_code == 401
        refresh = doctor_client.post(
            "/api/v1/auth/refresh",
            headers={
                "Cookie": f"refresh_token={old_refresh}; csrf_token={csrf}",
                "X-CSRF-Token": csrf,
            },
        )
        assert refresh.status_code == 401


def test_platform_admin_creates_hospital_with_email_invitation(
    auth_harness: AuthHarness,
) -> None:
    with auth_harness.open_client() as client:
        login(client, "platform@example.test", "platform-admin-password")
        created = client.post(
            "/api/v1/platform/hospitals",
            headers=csrf_headers(client),
            json={"name": "Hospital C", "admin_email": "admin-c@example.test"},
        )
        assert created.status_code == 201
        assert created.json()["admin_invitation"] == "sent"
        assert auth_harness.email.messages[-1][0] == "admin-c@example.test"
        token = invitation_token(auth_harness.email.messages[-1][2])
        accepted = client.post(
            "/api/v1/auth/accept-invitation",
            json={"token": token, "password": "hospital-c-admin-password"},
        )
        assert accepted.status_code == 201


def test_invitation_for_existing_account_requires_account_password(
    auth_harness: AuthHarness,
) -> None:
    with auth_harness.open_client() as client:
        login(client, "platform@example.test", "platform-admin-password")
        created = client.post(
            "/api/v1/platform/hospitals",
            headers=csrf_headers(client),
            json={"name": "Hospital Existing User", "admin_email": "doctor-a@example.test"},
        )
        assert created.status_code == 201
        token = invitation_token(auth_harness.email.messages[-1][2])

        denied = client.post(
            "/api/v1/auth/accept-invitation",
            json={"token": token, "password": "unrelated-account-password"},
        )
        assert denied.status_code == 400
        accepted = client.post(
            "/api/v1/auth/accept-invitation",
            json={"token": token, "password": "doctor-account-password"},
        )
        assert accepted.status_code == 201


def test_password_reset_is_single_use_and_revokes_sessions(auth_harness: AuthHarness) -> None:
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        old_access = client.cookies.get("access_token")
        forgot = client.post(
            "/api/v1/auth/forgot-password", json={"email": "doctor-a@example.test"}
        )
        assert forgot.status_code == 202
        reset_token = invitation_token(auth_harness.email.messages[-1][2])
        reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_token, "password": "doctor-new-password"},
        )
        assert reset.status_code == 200
        assert (
            client.get(
                "/api/v1/auth/me", headers={"Cookie": f"access_token={old_access}"}
            ).status_code
            == 401
        )
        replay = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_token, "password": "doctor-new-password"},
        )
        assert replay.status_code == 400
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "doctor-a@example.test", "password": "doctor-new-password"},
            ).status_code
            == 200
        )


def test_stage4_knowledge_base_grants_and_document_upload_are_scoped(
    auth_harness: AuthHarness, tmp_path
) -> None:
    class CleanScanner:
        async def scan(self, _content: bytes) -> None:
            return None

    with auth_harness.open_client() as admin_client:
        admin_client.app.state.object_storage = PrivateFilesystemStorage(tmp_path)
        admin_client.app.state.file_scanner = CleanScanner()
        login(admin_client, "admin-a@example.test", "hospital-admin-password")
        headers = csrf_headers(admin_client, auth_harness.hospital_a_id)
        created = admin_client.post(
            "/api/v1/knowledge-bases",
            json={"name": "Reference library", "access_classification": "restricted"},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        knowledge_base_id = created.json()["id"]

        uploaded = admin_client.post(
            "/api/v1/documents",
            data={
                "knowledge_base_id": knowledge_base_id,
                "category": "policy",
                "title": "Local reference",
            },
            files={"file": ("reference.txt", b"Approved reference text.", "text/plain")},
            headers={**headers, "Idempotency-Key": "upload-once"},
        )
        assert uploaded.status_code == 202, uploaded.text
        document_id = uploaded.json()["id"]
        assert uploaded.json()["processing_status"] == "queued"
        assert uploaded.json()["version"]["approval_status"] == "pending"
        approval_before_processing = admin_client.patch(
            f"/api/v1/documents/{uploaded.json()['id']}/versions/1/approval",
            json={"approval_status": "approved"},
            headers=headers,
        )
        assert approval_before_processing.status_code == 409

        repeated = admin_client.post(
            "/api/v1/documents",
            data={
                "knowledge_base_id": knowledge_base_id,
                "category": "policy",
                "title": "Local reference",
            },
            files={"file": ("reference.txt", b"Approved reference text.", "text/plain")},
            headers={**headers, "Idempotency-Key": "upload-once"},
        )
        assert repeated.status_code == 202
        assert repeated.json()["id"] == document_id

        uploaded_version = admin_client.post(
            f"/api/v1/documents/{document_id}/versions",
            files={"file": ("reference-v2.txt", b"Updated reference text.", "text/plain")},
            headers={**headers, "Idempotency-Key": "version-two"},
        )
        assert uploaded_version.status_code == 202, uploaded_version.text
        assert uploaded_version.json()["current_version"] == 1
        assert uploaded_version.json()["version"]["version_number"] == 2
        version_rows = admin_client.get(
            f"/api/v1/documents/{document_id}/versions", headers=headers
        )
        assert version_rows.status_code == 200
        assert [row["version_number"] for row in version_rows.json()] == [2, 1]
        retried = admin_client.post(
            f"/api/v1/documents/{document_id}/reprocess",
            headers={**headers, "Idempotency-Key": "retry-version-two"},
        )
        assert retried.status_code == 202, retried.text
        assert retried.json()["version"]["version_number"] == 2

        missing_csrf = admin_client.post(
            "/api/v1/documents",
            data={"knowledge_base_id": knowledge_base_id, "category": "policy"},
            files={"file": ("reference.txt", b"Text", "text/plain")},
            headers={"X-Hospital-ID": str(auth_harness.hospital_a_id)},
        )
        assert missing_csrf.status_code == 403

        async def verify_rows() -> None:
            async with auth_harness.session_factory() as db:
                document = await db.get(Document, UUID(document_id))
                job_count = await db.scalar(
                    select(func.count(DocumentProcessingJob.id)).where(
                        DocumentProcessingJob.hospital_id == auth_harness.hospital_a_id
                    )
                )
                version_jobs = (
                    await db.execute(
                        select(DocumentVersion.version_number, DocumentProcessingJob.id)
                        .join(
                            DocumentProcessingJob,
                            (DocumentProcessingJob.hospital_id == DocumentVersion.hospital_id)
                            & (DocumentProcessingJob.document_version_id == DocumentVersion.id),
                        )
                        .where(DocumentVersion.document_id == UUID(document_id))
                        .order_by(DocumentVersion.version_number, DocumentProcessingJob.created_at)
                    )
                ).all()
                assert document is not None
                assert job_count == 3
                assert [version_number for version_number, _job_id in version_jobs] == [1, 2, 2]

        asyncio.run(verify_rows())

    with auth_harness.open_client() as doctor_client:
        login(doctor_client, "doctor-a@example.test", "doctor-account-password")
        doctor_headers = csrf_headers(doctor_client, auth_harness.hospital_a_id)
        assert doctor_client.get("/api/v1/knowledge-bases", headers=doctor_headers).json() == []
        denied = doctor_client.get("/api/v1/documents", headers=doctor_headers)
        assert denied.json() == []
        forbidden = doctor_client.post(
            "/api/v1/knowledge-bases",
            json={"name": "Not allowed"},
            headers=doctor_headers,
        )
        assert forbidden.status_code == 403

        async def grant_access_and_approval() -> UUID:
            async with auth_harness.session_factory() as db:
                doctor_membership = await db.scalar(
                    select(HospitalMembership).where(
                        HospitalMembership.hospital_id == auth_harness.hospital_a_id,
                        HospitalMembership.user_id == auth_harness.doctor_id,
                    )
                )
                permission = await db.scalar(
                    select(Permission).where(Permission.code == "document.approve")
                )
                assert doctor_membership is not None and permission is not None
                db.add(
                    KnowledgeBaseGrant(
                        hospital_id=auth_harness.hospital_a_id,
                        knowledge_base_id=UUID(knowledge_base_id),
                        membership_id=doctor_membership.id,
                        granted_by_user_id=auth_harness.hospital_admin_id,
                    )
                )
                db.add(
                    MembershipPermissionGrant(
                        hospital_id=auth_harness.hospital_a_id,
                        membership_id=doctor_membership.id,
                        permission_id=permission.id,
                        granted_by_user_id=auth_harness.hospital_admin_id,
                    )
                )
                await db.commit()
                version = await db.scalar(
                    select(DocumentVersion).where(DocumentVersion.document_id == UUID(document_id))
                )
                assert version is not None
                return version.id

        version_id = asyncio.run(grant_access_and_approval())
        assert len(doctor_client.get("/api/v1/documents", headers=doctor_headers).json()) == 1
        approval_url = f"/api/v1/documents/{document_id}/versions/1/approval"
        pending = doctor_client.patch(
            approval_url,
            json={"approval_status": "approved"},
            headers=doctor_headers,
        )
        assert pending.status_code == 409

        async def mark_processing_succeeded() -> None:
            async with auth_harness.session_factory() as db:
                version = await db.get(DocumentVersion, version_id)
                job = await db.scalar(
                    select(DocumentProcessingJob).where(
                        DocumentProcessingJob.document_version_id == version_id
                    )
                )
                assert version is not None and job is not None
                job.status = "succeeded"
                db.add(
                    DocumentChunk(
                        hospital_id=auth_harness.hospital_a_id,
                        document_version_id=version_id,
                        chunk_index=0,
                        content="Approved reference text.",
                        section_title="Reference",
                        embedding=[0.1, 0.2, 0.3],
                        embedding_model="test-only",
                    )
                )
                await db.commit()

        asyncio.run(mark_processing_succeeded())
        approved = doctor_client.patch(
            approval_url,
            json={"approval_status": "approved"},
            headers=doctor_headers,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["approval_status"] == "approved"
        downloaded = doctor_client.get(
            f"/api/v1/documents/{document_id}/versions/1/content", headers=doctor_headers
        )
        assert downloaded.status_code == 200
        assert downloaded.content == b"Approved reference text."

    with auth_harness.open_client() as admin_client:
        login(admin_client, "admin-a@example.test", "hospital-admin-password")
        archived = admin_client.delete(
            f"/api/v1/documents/{document_id}",
            headers=csrf_headers(admin_client, auth_harness.hospital_a_id),
        )
        assert archived.status_code == 204

        async def verify_archive() -> None:
            async with auth_harness.session_factory() as db:
                document = await db.get(Document, UUID(document_id))
                chunks = await db.scalar(select(func.count(DocumentChunk.id)))
                assert document is not None and document.status == "archived"
                assert chunks == 0

        asyncio.run(verify_archive())
        storage = admin_client.app.state.object_storage
        delete_object = storage.delete
        fail_once = True

        def delete_then_fail_once(key: str) -> None:
            nonlocal fail_once
            delete_object(key)
            if fail_once:
                fail_once = False
                raise OSError("simulated storage interruption after deletion")

        storage.delete = delete_then_fail_once
        purge_headers = csrf_headers(admin_client, auth_harness.hospital_a_id)
        failed_purge = admin_client.delete(
            f"/api/v1/documents/{document_id}/purge", headers=purge_headers
        )
        assert failed_purge.status_code == 503

        async def verify_failed_purge_is_retryable() -> None:
            async with auth_harness.session_factory() as db:
                document = await db.get(Document, UUID(document_id))
                versions = await db.scalar(
                    select(func.count(DocumentVersion.id)).where(
                        DocumentVersion.document_id == UUID(document_id)
                    )
                )
                assert document is not None and document.status == "archived"
                assert versions == 2

        asyncio.run(verify_failed_purge_is_retryable())
        storage.delete = delete_object
        purged = admin_client.delete(
            f"/api/v1/documents/{document_id}/purge", headers=purge_headers
        )
        assert purged.status_code == 204, purged.text

        async def verify_purge() -> None:
            async with auth_harness.session_factory() as db:
                document = await db.get(Document, UUID(document_id))
                versions = await db.scalar(
                    select(func.count(DocumentVersion.id)).where(
                        DocumentVersion.document_id == UUID(document_id)
                    )
                )
                assert document is None and versions == 0

        asyncio.run(verify_purge())


def test_conversation_http_permissions_and_csrf(auth_harness: AuthHarness) -> None:
    path = "/api/v1/conversations"
    key = f"{path}/{uuid4()}"
    with auth_harness.open_client() as client:
        assert client.get(path).status_code == 401
        login(client, "admin-a@example.test", "hospital-admin-password")
        headers = csrf_headers(client, auth_harness.hospital_a_id)
        assert client.get(path, headers=headers).status_code == 403
        assert client.get(key, headers=headers).status_code == 403
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        headers = csrf_headers(client, auth_harness.hospital_a_id)
        listing = client.get(path, headers=headers)
        assert listing.status_code == 200 and listing.json() == []
        assert listing.headers["cache-control"] == "no-store"
        assert client.get(key, headers=headers).status_code == 404
        assert (
            client.delete(
                key, headers={"X-Hospital-ID": str(auth_harness.hospital_a_id)}
            ).status_code
            == 403
        )
        assert client.delete(key, headers=headers).status_code == 404


def test_feedback_http_permissions_and_csrf(auth_harness: AuthHarness) -> None:
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        headers = csrf_headers(client, auth_harness.hospital_a_id)
        path = "/api/v1/feedback"
        assert client.get(path, headers=headers).status_code == 403
        assert client.get(path + "/cases", headers=headers).status_code == 403
        data = {"category": "missing", "token": "invalid"}
        assert client.post(path, json=data, headers=headers).status_code == 404
        assert (
            client.post(
                path, json=data, headers={"X-Hospital-ID": str(auth_harness.hospital_a_id)}
            ).status_code
            == 403
        )


def test_operations_authorized_scope(auth_harness: AuthHarness) -> None:
    path = "/api/v1/operations"
    with auth_harness.open_client() as client:
        login(client, "doctor-a@example.test", "doctor-account-password")
        headers = csrf_headers(client, auth_harness.hospital_a_id)
        assert client.get(path, headers=headers).status_code == 403
        result = client.post(
            "/api/v1/chat",
            headers=headers,
            json={"question": "MRN 123456, next steps?", "knowledge_base_ids": [str(uuid4())]},
        )
        assert result.status_code == 200
        trace = result.headers["x-trace-id"]
    with auth_harness.open_client() as client:
        login(client, "admin-a@example.test", "hospital-admin-password")
        headers = csrf_headers(client, auth_harness.hospital_a_id)
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        data = response.json()
        assert data["outcomes"] == {"abstained": 1} and data["provider_calls"] == 0
        assert data["recent"][0]["id"] == trace
        assert data["cost"] is None and data["tokens"] is None
        assert "123456" not in response.text and "example.test" not in response.text
        assert str(auth_harness.doctor_id) not in response.text
        assert (
            client.get(path, headers=csrf_headers(client, auth_harness.hospital_b_id)).status_code
            == 404
        )
    assert any(row.event_code == "operations.read" for row in asyncio.run(auth_harness.events()))
