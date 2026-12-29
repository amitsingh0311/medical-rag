"""Tests for environment-backed configuration and connection factories."""

import asyncio

import pytest
from pydantic import ValidationError

from app.cache.redis_client import create_redis_client
from app.core.config import Settings, get_settings
from app.db.session import Database, normalize_database_url
from app.documents.worker import validate_embedding_runtime


def test_database_url_is_normalized_for_async_driver() -> None:
    assert (
        normalize_database_url("postgresql://user:pass@localhost/db")
        == "postgresql+asyncpg://user:pass@localhost/db"
    )
    assert (
        normalize_database_url("postgresql+asyncpg://user:pass@localhost/db")
        == "postgresql+asyncpg://user:pass@localhost/db"
    )


def test_database_requires_configured_url() -> None:
    settings = Settings(database_url=None, redis_url=None)

    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        Database(settings)


def test_redis_requires_configured_url() -> None:
    settings = Settings(database_url=None, redis_url=None)

    with pytest.raises(ValueError, match="REDIS_URL is required"):
        create_redis_client(settings)


def test_redis_client_uses_configured_url_without_connecting() -> None:
    settings = Settings(database_url=None, redis_url="rediss://cache.example:6380/2")

    client = create_redis_client(settings)
    try:
        assert client.connection_pool.connection_kwargs["host"] == "cache.example"
        assert client.connection_pool.connection_kwargs["port"] == 6380
        assert client.connection_pool.connection_kwargs["db"] == 2
    finally:
        asyncio.run(client.aclose())


def test_secrets_are_redacted_from_settings_repr() -> None:
    settings = Settings(
        database_url="postgresql+asyncpg://user:secret@localhost/db",
        migration_database_url="postgresql+asyncpg://migrator:migration-secret@localhost/db",
        redis_url="redis://:redis-secret@localhost:6379/0",
    )

    settings_repr = repr(settings)
    assert settings.database_url.get_secret_value() not in settings_repr
    assert settings.migration_database_url.get_secret_value() not in settings_repr
    assert settings.redis_url.get_secret_value() not in settings_repr
    assert settings.auth_token_secret.get_secret_value() not in settings_repr


def test_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", '["https://frontend.example"]')

    settings = get_settings()

    assert settings.app_env == "test"
    assert settings.log_level == "DEBUG"
    assert settings.cors_allowed_origins == ["https://frontend.example"]
    get_settings.cache_clear()


def test_wildcard_cors_origin_is_rejected() -> None:
    with pytest.raises(ValidationError, match="explicit origins"):
        Settings(cors_allowed_origins=["*"])


def test_invalid_database_scheme_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must use PostgreSQL"):
        Settings(database_url="mysql://user:password@localhost/db")


def test_invalid_application_port_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(app_port=70000)


def test_free_openrouter_embeddings_are_restricted_to_development_worker() -> None:
    settings = Settings(
        app_env="production",
        auth_token_secret="production-signing-secret-that-is-long-enough",
        auth_cookie_secure=True,
        smtp_host="smtp.example.test",
        smtp_starttls=True,
        smtp_username="mailer",
        smtp_password="mail-secret",
        frontend_base_url="https://medical-rag.example.test",
        object_storage_bucket="private-documents",
        allow_unscanned_uploads=False,
    )

    with pytest.raises(RuntimeError, match="restricted to development and test"):
        validate_embedding_runtime(settings)


def test_development_worker_requires_openrouter_api_key() -> None:
    settings = Settings(app_env="test", openrouter_api_key=None, embedding_model_name="remote")

    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY is required"):
        validate_embedding_runtime(settings)


def test_unscanned_uploads_are_rejected_outside_development_and_test() -> None:
    with pytest.raises(ValidationError, match="development and test"):
        Settings(
            app_env="production",
            auth_token_secret="production-signing-secret-that-is-long-enough",
            auth_cookie_secure=True,
            smtp_host="smtp.example.test",
            smtp_starttls=True,
            smtp_username="mailer",
            smtp_password="mail-secret",
            frontend_base_url="https://medical-rag.example.test",
            object_storage_bucket="private-documents",
            allow_unscanned_uploads=True,
        )


def test_learning_upload_limit_defaults_to_50_mib() -> None:
    assert Settings(app_env="test").max_document_upload_bytes == 50 * 1024 * 1024


def test_openrouter_api_key_is_redacted_from_settings_repr() -> None:
    settings = Settings(openrouter_api_key="private-openrouter-test-key")

    assert "private-openrouter-test-key" not in repr(settings)
