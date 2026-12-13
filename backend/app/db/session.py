"""Async SQLAlchemy engine and session lifecycle."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings


def normalize_database_url(database_url: str) -> str:
    """Ensure PostgreSQL URLs use SQLAlchemy's asyncpg dialect."""

    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return database_url


class Database:
    """Own an async engine and session factory for one application lifespan."""

    def __init__(self, settings: Settings) -> None:
        if settings.database_url is None:
            raise ValueError("DATABASE_URL is required to initialize the database")
        self.engine: AsyncEngine = create_async_engine(
            normalize_database_url(settings.database_url.get_secret_value()),
            pool_pre_ping=True,
        )
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    async def ping(self) -> None:
        """Raise when PostgreSQL cannot execute a trivial query."""

        from sqlalchemy import text

        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def close(self) -> None:
        """Dispose pooled connections."""

        await self.engine.dispose()

    async def sessions(self) -> AsyncIterator[AsyncSession]:
        """Yield an async session for a request dependency."""

        async with self.session_factory() as session:
            yield session
