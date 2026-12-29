"""Alembic environment supporting async PostgreSQL and offline SQL generation."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.auth import models as auth_models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.documents import models as document_models  # noqa: F401
from app.rag import conversations  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
alembic_database_url = settings.migration_database_url or settings.database_url
if alembic_database_url is not None:
    config.set_main_option(
        "sqlalchemy.url", alembic_database_url.get_secret_value().replace("%", "%%")
    )

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Generate migration SQL without connecting to PostgreSQL."""

    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations on a synchronous connection provided by the async engine."""

    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine and bridge Alembic's synchronous migration API."""

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}) or {},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
