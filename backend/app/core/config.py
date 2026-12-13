"""Validated application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Runtime configuration. Secrets are never included in repr or response models."""

    model_config = SettingsConfigDict(
        env_file=REPOSITORY_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    cors_allowed_origins: list[str] = Field(default_factory=list)
    auth_token_secret: SecretStr = SecretStr("development-only-change-before-deployment")
    auth_access_token_minutes: int = Field(default=10, ge=5, le=30)
    auth_refresh_token_days: int = Field(default=14, ge=1, le=30)
    auth_cookie_secure: bool = False
    frontend_base_url: str = "http://localhost:5173"
    smtp_host: str | None = None
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: SecretStr | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str = "no-reply@medical-rag.local"
    smtp_starttls: bool = False
    max_document_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    private_object_storage_dir: Path = REPOSITORY_ROOT / "var" / "private-objects"
    allow_unscanned_uploads: bool = False
    object_storage_endpoint: str | None = None
    object_storage_bucket: str | None = None
    object_storage_region: str | None = None
    clamav_host: str | None = None
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    openrouter_api_key: SecretStr | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_chat_model: str = "openrouter/free"
    embedding_model_name: str = "nvidia/nemotron-3.5-embed-1b:free"
    embedding_model_revision: str | None = "20261021"
    embedding_dimensions: int = Field(default=2048, ge=1, le=2048)
    embedding_batch_size: int = Field(default=128, ge=1, le=256)
    embedding_min_request_interval_seconds: float = Field(default=3.25, ge=0, le=60)
    embedding_request_timeout_seconds: float = Field(default=60, ge=1, le=300)
    rag_top_k: int = Field(default=8, ge=1, le=20)
    rag_candidate_limit: int = Field(default=40, ge=1, le=100)
    rag_rrf_k: int = Field(default=60, ge=1, le=200)
    rag_min_rrf_score: float = Field(default=0.01, ge=0, le=1)
    rag_context_max_chars: int = Field(default=16000, ge=1000, le=50000)
    rag_max_question_chars: int = Field(default=4000, ge=20, le=10000)
    document_worker_poll_seconds: float = Field(default=2.0, ge=0.25, le=60)
    document_processing_timeout_seconds: int = Field(default=1200, ge=60, le=7200)

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be a standard Python logging level")
        return normalized

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(
            ("postgresql://", "postgresql+asyncpg://")
        ):
            raise ValueError("DATABASE_URL must use PostgreSQL")
        return value

    @field_validator("migration_database_url")
    @classmethod
    def validate_migration_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(
            ("postgresql://", "postgresql+asyncpg://")
        ):
            raise ValueError("MIGRATION_DATABASE_URL must use PostgreSQL")
        return value

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("REDIS_URL must use Redis")
        return value

    @field_validator("embedding_model_revision")
    @classmethod
    def normalize_embedding_revision(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else ""
        return normalized or None

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_cors_origins(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ALLOWED_ORIGINS must list explicit origins")
        return value

    @model_validator(mode="after")
    def validate_auth_deployment_settings(self) -> "Settings":
        """Reject development-only authentication settings outside local/test use."""

        if self.app_env in {"staging", "production"}:
            token_secret = self.auth_token_secret.get_secret_value()
            if (
                token_secret == "development-only-change-before-deployment"
                or len(token_secret) < 32
            ):
                raise ValueError("AUTH_TOKEN_SECRET must be set outside development and test")
            if not self.auth_cookie_secure:
                raise ValueError("AUTH_COOKIE_SECURE must be enabled outside development and test")
            if (
                not self.smtp_host
                or not self.smtp_starttls
                or not self.smtp_username
                or not self.smtp_username.get_secret_value()
                or not self.smtp_password
                or not self.smtp_password.get_secret_value()
            ):
                raise ValueError(
                    "TLS-enabled authenticated SMTP must be configured outside development and test"
                )
            if not self.frontend_base_url.startswith("https://"):
                raise ValueError("FRONTEND_BASE_URL must use HTTPS outside development and test")
            if not self.object_storage_bucket:
                raise ValueError(
                    "OBJECT_STORAGE_BUCKET must be configured outside development and test"
                )
        elif len(self.auth_token_secret.get_secret_value()) < 32:
            raise ValueError("AUTH_TOKEN_SECRET must contain at least 32 characters")
        if self.object_storage_endpoint and not self.object_storage_bucket:
            raise ValueError("OBJECT_STORAGE_BUCKET is required with OBJECT_STORAGE_ENDPOINT")
        if self.allow_unscanned_uploads and self.app_env not in {"development", "test"}:
            raise ValueError("ALLOW_UNSCANNED_UPLOADS is allowed only in development and test")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached process settings."""

    return Settings()
