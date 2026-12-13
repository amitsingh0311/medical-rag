"""PostgreSQL RLS integration checks against the migrated project database."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from starlette.requests import Request

from app.auth.dependencies import record_audit


def test_membership_rls_blocks_other_hospital_rows() -> None:
    """Transaction-local actor and hospital context must constrain tenant rows."""

    database_url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")

    async def verify_isolation() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        hospital_a, hospital_b = uuid4(), uuid4()
        admin_a, member_a, member_b = uuid4(), uuid4(), uuid4()
        membership_ids = [uuid4(), uuid4(), uuid4()]
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                role = (
                    await connection.execute(
                        text(
                            "SELECT rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname = current_user"
                        )
                    )
                ).one()
                assert role == (False, False), "RLS test must use a non-superuser role"
                anonymous_event_id = uuid4()
                await connection.execute(
                    text("""
                        INSERT INTO audit_events (id, event_code, outcome, request_id, metadata)
                        VALUES (:id, 'auth.access.denied', 'denied', :request_id, '{}')
                    """),
                    {"id": anonymous_event_id, "request_id": str(anonymous_event_id)},
                )
                await connection.execute(
                    text("INSERT INTO hospitals (id, name) VALUES (:id, :name)"),
                    [
                        {"id": hospital_a, "name": f"RLS test A {hospital_a}"},
                        {"id": hospital_b, "name": f"RLS test B {hospital_b}"},
                    ],
                )
                await connection.execute(
                    text("INSERT INTO users (id, email, status) VALUES (:id, :email, 'active')"),
                    [
                        {"id": admin_a, "email": f"{admin_a}@rls.invalid"},
                        {"id": member_a, "email": f"{member_a}@rls.invalid"},
                        {"id": member_b, "email": f"{member_b}@rls.invalid"},
                    ],
                )
                await connection.execute(
                    text("SELECT set_config('app.current_user_id', :user_id, true)"),
                    {"user_id": str(admin_a)},
                )
                await connection.execute(
                    text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
                    {"hospital_id": str(hospital_a)},
                )
                await connection.execute(
                    text("""
                        INSERT INTO hospital_memberships (id, hospital_id, user_id, status)
                        VALUES (:id, :hospital_id, :user_id, 'active')
                    """),
                    [
                        {"id": membership_ids[0], "hospital_id": hospital_a, "user_id": admin_a},
                        {"id": membership_ids[1], "hospital_id": hospital_a, "user_id": member_a},
                    ],
                )
                await connection.execute(
                    text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
                    {"hospital_id": str(hospital_b)},
                )
                await connection.execute(
                    text("""
                        INSERT INTO hospital_memberships (id, hospital_id, user_id, status)
                        VALUES (:id, :hospital_id, :user_id, 'active')
                    """),
                    {"id": membership_ids[2], "hospital_id": hospital_b, "user_id": member_b},
                )

                await connection.execute(
                    text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
                    {"hospital_id": str(hospital_a)},
                )
                visible_users = (
                    (
                        await connection.execute(
                            text("""
                            SELECT u.id FROM users u
                            JOIN hospital_memberships m ON m.user_id = u.id
                            WHERE m.hospital_id = :hospital_id
                        """),
                            {"hospital_id": hospital_b},
                        )
                    )
                    .scalars()
                    .all()
                )
                assert visible_users == []
                visible_a = (
                    (
                        await connection.execute(
                            text("""
                            SELECT u.id FROM users u
                            JOIN hospital_memberships m ON m.user_id = u.id
                            WHERE m.hospital_id = :hospital_id
                        """),
                            {"hospital_id": hospital_a},
                        )
                    )
                    .scalars()
                    .all()
                )
                assert set(visible_a) == {admin_a, member_a}
                await transaction.rollback()
        finally:
            await engine.dispose()

    asyncio.run(verify_isolation())


def test_anonymous_auth_audit_insert_respects_select_rls() -> None:
    """Unauthenticated denial logging must not use INSERT RETURNING hidden by SELECT RLS."""

    database_url = os.getenv("MEDICAL_RAG_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set MEDICAL_RAG_TEST_DATABASE_URL to a migrated isolated database")

    async def verify_anonymous_audit() -> None:
        engine = create_async_engine(database_url, pool_pre_ping=True)
        try:
            async with AsyncSession(engine) as session:
                request = Request(
                    {
                        "type": "http",
                        "asgi": {"version": "3.0"},
                        "http_version": "1.1",
                        "method": "GET",
                        "scheme": "http",
                        "path": "/api/v1/auth/me",
                        "raw_path": b"/api/v1/auth/me",
                        "query_string": b"",
                        "headers": [],
                        "client": ("127.0.0.1", 12345),
                        "server": ("localhost", 8000),
                    }
                )
                request.state.request_id = str(uuid4())
                await record_audit(
                    session,
                    request,
                    "auth.access.denied",
                    "denied",
                    commit=True,
                )
        finally:
            await engine.dispose()

    asyncio.run(verify_anonymous_audit())
