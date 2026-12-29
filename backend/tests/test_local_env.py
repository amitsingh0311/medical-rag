"""Fresh installs generate independent secrets and preserve existing environments."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError

from app.core.config import Settings
from scripts.init_local_env import initialize


def test_initialize_once(tmp_path: Path) -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    if not example.exists():
        pytest.skip("Requires repository template")
    (tmp_path / ".env.example").write_bytes(example.read_bytes())
    keys = ("POSTGRES_PASSWORD", "APP_DATABASE_PASSWORD", "AUTH_TOKEN_SECRET")
    template = dotenv_values(example)
    assert all(template[k] == "" for k in keys)
    initialize(tmp_path)
    path = tmp_path / ".env"
    env = dotenv_values(path)
    assert len({env[k] for k in keys}) == 3
    assert all(len(env[k]) == 64 for k in keys)
    assert urlsplit(env["DATABASE_URL"]).password == env["APP_DATABASE_PASSWORD"]
    assert urlsplit(env["MIGRATION_DATABASE_URL"]).password == env["POSTGRES_PASSWORD"]
    with pytest.raises(FileExistsError):
        initialize(tmp_path)
    assert dotenv_values(path) == env


def test_legacy_signing_key_rejected() -> None:
    with pytest.raises(ValidationError, match="Replace the old development signing secret"):
        Settings(app_env="development", auth_token_secret="development-only-" + "x" * 40)


def test_no_ephemeral_key_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)
    with pytest.raises(ValidationError, match="AUTH_TOKEN_SECRET must be set"):
        Settings(_env_file=None, app_env="production")
