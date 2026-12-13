"""Create the first platform administrator through an operator-controlled CLI."""

from __future__ import annotations

import argparse
import asyncio
import getpass
from datetime import UTC, datetime

from sqlalchemy import select

from app.auth.models import PlatformRole, Role, User
from app.auth.schemas import EmailRequest
from app.auth.security import hash_password
from app.core.config import Settings
from app.db.session import Database


async def create_platform_admin(email: str, password: str) -> None:
    """Create an active verified platform account if the email is unused."""

    settings = Settings()
    database = Database(settings)
    try:
        async with database.session_factory() as session:
            existing = await session.scalar(select(User.id).where(User.email == email))
            if existing is not None:
                raise SystemExit(
                    "That account already exists; bootstrap does not modify existing accounts."
                )
            role = await session.scalar(
                select(Role).where(Role.name == "platform_admin", Role.scope == "platform")
            )
            if role is None:
                raise SystemExit("Platform role seed is missing; apply database migrations first.")
            user = User(
                email=email,
                password_hash=hash_password(password),
                status="active",
                email_verified_at=datetime.now(UTC),
            )
            session.add(user)
            await session.flush()
            session.add(PlatformRole(user_id=user.id, role_id=role.id))
            await session.commit()
    finally:
        await database.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the initial Medical RAG platform admin")
    parser.add_argument("email", help="Email address for the platform administrator")
    args = parser.parse_args()
    try:
        email = EmailRequest(email=args.email).email
    except Exception as exc:
        parser.error(str(exc))
    password = getpass.getpass("New password (minimum 12 characters): ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        parser.error("Passwords do not match")
    if len(password) < 12 or len(password.encode("utf-8")) > 128:
        parser.error("Password must be at least 12 characters and at most 128 UTF-8 bytes")
    asyncio.run(create_platform_admin(email, password))
    print("Platform administrator created.")


if __name__ == "__main__":
    main()
