"""Provision a least-privileged runtime database role before migrations/startup."""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings, get_settings


def _async_database_url(url: str) -> str:
    """Return an async SQLAlchemy URL from a validated PostgreSQL URL."""

    parsed = make_url(url)
    if parsed.drivername not in {"postgresql", "postgresql+asyncpg"}:
        raise ValueError("Database role provisioning requires PostgreSQL")
    return parsed.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)


async def prepare_runtime_role(settings: Settings) -> None:
    """Create/lock down the runtime role before migrations are applied."""

    if settings.database_url is None or settings.migration_database_url is None:
        raise ValueError("DATABASE_URL and MIGRATION_DATABASE_URL are required")

    runtime_url = make_url(settings.database_url.get_secret_value())
    migration_url = make_url(settings.migration_database_url.get_secret_value())
    if not runtime_url.username or not runtime_url.password or not runtime_url.database:
        raise ValueError("DATABASE_URL must contain an application role and password")
    if not migration_url.username:
        raise ValueError("MIGRATION_DATABASE_URL must identify a migration owner")
    if runtime_url.username == migration_url.username:
        raise ValueError("Runtime and migration database roles must be different")
    if runtime_url.database != migration_url.database:
        raise ValueError("Runtime and migration database URLs must target the same database")

    engine = create_async_engine(
        _async_database_url(settings.migration_database_url.get_secret_value()),
        pool_pre_ping=True,
        hide_parameters=True,
    )
    try:
        async with engine.begin() as connection:
            role_row = await connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
                {"role_name": runtime_url.username},
            )
            role_exists = role_row.first() is not None
            role_verb = "ALTER ROLE" if role_exists else "CREATE ROLE"
            role_statement = await connection.scalar(
                text(
                    "SELECT format(:statement, CAST(:role_name AS text), CAST(:password AS text))"
                ),
                {
                    "statement": (
                        f"{role_verb} %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    ),
                    "role_name": runtime_url.username,
                    "password": runtime_url.password,
                },
            )
            try:
                await connection.exec_driver_sql(role_statement)
            except SQLAlchemyError:
                raise RuntimeError("Could not provision the runtime database role") from None

            app_role_oid = await connection.scalar(
                text("SELECT oid FROM pg_roles WHERE rolname = :role_name"),
                {"role_name": runtime_url.username},
            )
            owns_objects = await connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_database "
                    "WHERE datdba = :role_oid AND datname = :database_name) "
                    "OR EXISTS (SELECT 1 FROM pg_namespace "
                    "WHERE nspowner = :role_oid AND nspname = 'public') "
                    "OR EXISTS (SELECT 1 FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE c.relowner = :role_oid AND n.nspname = 'public' "
                    "AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f'))"
                ),
                {"role_oid": app_role_oid, "database_name": runtime_url.database},
            )
            if owns_objects:
                raise ValueError(
                    "Runtime database role must not own the database or schema objects"
                )

            memberships = await connection.execute(
                text(
                    "SELECT granted.rolname FROM pg_auth_members m "
                    "JOIN pg_roles granted ON granted.oid = m.roleid "
                    "WHERE m.member = :role_oid"
                ),
                {"role_oid": app_role_oid},
            )
            for membership in memberships:
                revoke_membership_sql = await connection.scalar(
                    text(
                        "SELECT format('REVOKE %I FROM %I', "
                        "CAST(:granted_role AS text), CAST(:app_role AS text))"
                    ),
                    {
                        "granted_role": membership.rolname,
                        "app_role": runtime_url.username,
                    },
                )
                await connection.exec_driver_sql(revoke_membership_sql)

            privilege_statements = (
                (
                    "REVOKE ALL PRIVILEGES ON DATABASE %I FROM %I",
                    (runtime_url.database, runtime_url.username),
                ),
                ("REVOKE ALL PRIVILEGES ON SCHEMA public FROM %I", (runtime_url.username,)),
                (
                    "REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM %I",
                    (runtime_url.username,),
                ),
                (
                    "REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM %I",
                    (runtime_url.username,),
                ),
                (
                    "GRANT CONNECT ON DATABASE %I TO %I",
                    (runtime_url.database, runtime_url.username),
                ),
                ("GRANT USAGE ON SCHEMA public TO %I", (runtime_url.username,)),
                (
                    "ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public "
                    "REVOKE ALL ON TABLES FROM %I",
                    (migration_url.username, runtime_url.username),
                ),
                (
                    "ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public "
                    "REVOKE ALL ON SEQUENCES FROM %I",
                    (migration_url.username, runtime_url.username),
                ),
            )
            for format_string, arguments in privilege_statements:
                statement = await connection.scalar(
                    text(
                        "SELECT format(:format_string, "
                        + ", ".join(
                            f"CAST(:argument_{index} AS text)" for index in range(len(arguments))
                        )
                        + ")"
                    ),
                    {
                        "format_string": format_string,
                        **{f"argument_{index}": value for index, value in enumerate(arguments)},
                    },
                )
                await connection.exec_driver_sql(statement)
    finally:
        await engine.dispose()


async def grant_runtime_privileges(settings: Settings) -> None:
    """Grant only the Stage 2 operations required by the running API."""

    if settings.database_url is None or settings.migration_database_url is None:
        raise ValueError("DATABASE_URL and MIGRATION_DATABASE_URL are required")
    runtime_url = make_url(settings.database_url.get_secret_value())
    migration_url = make_url(settings.migration_database_url.get_secret_value())
    if not runtime_url.username or not migration_url.username:
        raise ValueError("Database URLs must identify runtime and migration roles")
    if runtime_url.username == migration_url.username:
        raise ValueError("Runtime and migration database roles must be different")
    if runtime_url.database != migration_url.database:
        raise ValueError("Runtime and migration database URLs must target the same database")

    table_privileges = {
        "hospitals": "SELECT, INSERT, UPDATE",
        "users": "SELECT, INSERT, UPDATE",
        "roles": "SELECT",
        "permissions": "SELECT",
        "role_permissions": "SELECT",
        "hospital_memberships": "SELECT, INSERT, UPDATE",
        "membership_roles": "SELECT, INSERT, DELETE",
        "membership_permission_grants": "SELECT, INSERT, UPDATE",
        "user_platform_roles": "SELECT, INSERT",
        "invitations": "SELECT, INSERT, UPDATE",
        "user_sessions": "SELECT, INSERT, UPDATE",
        "refresh_tokens": "SELECT, INSERT, UPDATE",
        "auth_action_tokens": "SELECT, INSERT, UPDATE",
        "audit_events": "SELECT, INSERT",
        "knowledge_bases": "SELECT, INSERT, UPDATE",
        "knowledge_base_grants": "SELECT, INSERT, UPDATE, DELETE",
        "documents": "SELECT, INSERT, UPDATE, DELETE",
        "document_versions": "SELECT, INSERT, UPDATE, DELETE",
        "document_processing_jobs": "SELECT, INSERT, UPDATE, DELETE",
        "generation_daily": "SELECT, INSERT, UPDATE",
        "generation_charges": "SELECT, INSERT, UPDATE",
        "answer_feedback": "SELECT, INSERT, UPDATE",
        "conversations": "SELECT, INSERT, UPDATE, DELETE",
        "document_chunks": "SELECT, INSERT, UPDATE, DELETE",
    }
    engine = create_async_engine(
        _async_database_url(settings.migration_database_url.get_secret_value()),
        pool_pre_ping=True,
        hide_parameters=True,
    )
    try:
        async with engine.begin() as connection:
            for table_name, privileges in table_privileges.items():
                statement = await connection.scalar(
                    text(
                        "SELECT format(:format_string, CAST(:table_name AS text), "
                        "CAST(:role_name AS text))"
                    ),
                    {
                        "format_string": f"GRANT {privileges} ON TABLE %I TO %I",
                        "table_name": table_name,
                        "role_name": runtime_url.username,
                    },
                )
                await connection.exec_driver_sql(statement)
    finally:
        await engine.dispose()


def main() -> None:
    """Prepare the runtime role or grant its Stage 2 privileges."""

    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("prepare", "grant"))
    phase = parser.parse_args().phase
    if phase == "prepare":
        asyncio.run(prepare_runtime_role(get_settings()))
    else:
        asyncio.run(grant_runtime_privileges(get_settings()))


if __name__ == "__main__":
    main()
