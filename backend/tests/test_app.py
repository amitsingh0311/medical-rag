"""Focused tests for the Stage 1 HTTP application foundation."""

from collections.abc import Generator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Generator[None, None, None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "test",
        "log_level": "WARNING",
        "database_url": None,
        "redis_url": None,
        "cors_allowed_origins": ["http://localhost:5173"],
    }
    values.update(overrides)
    return Settings(**values)


def test_liveness_is_available_without_dependencies() -> None:
    app = create_app(make_settings())

    with TestClient(app) as client:
        response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


def test_readiness_returns_safe_dependency_status() -> None:
    app = create_app(make_settings())

    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": {"postgres": False, "redis": False},
    }


def test_readiness_succeeds_when_dependencies_respond() -> None:
    app = create_app(make_settings())

    class DatabaseStub:
        async def ping(self) -> None:
            return None

    class RedisStub:
        async def ping(self) -> bool:
            return True

    with TestClient(app) as client:
        app.state.database = DatabaseStub()
        app.state.redis = RedisStub()
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "dependencies": {"postgres": True, "redis": True},
    }


def test_cors_allows_only_configured_origin() -> None:
    app = create_app(make_settings())

    with TestClient(app) as client:
        allowed = client.options(
            "/api/v1/health/live",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        denied = client.options(
            "/api/v1/health/live",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers


def test_openapi_docs_are_disabled_outside_development_and_test() -> None:
    app = create_app(
        make_settings(
            app_env="production",
            auth_token_secret="test-only-secret-with-at-least-32-bytes",
            auth_cookie_secure=True,
            frontend_base_url="https://frontend.example",
            smtp_host="smtp.example",
            smtp_port=587,
            smtp_username="mailer",
            smtp_password="test-password",
            smtp_starttls=True,
            object_storage_bucket="medical-rag-test",
            allow_unscanned_uploads=False,
        )
    )

    with TestClient(app) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 404


def test_invalid_request_id_is_replaced() -> None:
    app = create_app(make_settings())

    with TestClient(app) as client:
        response = client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id"})

    assert response.status_code == 200
    assert response.headers["x-request-id"] != "bad id"
    assert len(response.headers["x-request-id"]) == 36


def test_validation_errors_use_common_envelope_without_input_values() -> None:
    app = create_app(make_settings())

    def validation_probe(count: int) -> dict[str, int]:
        return {"count": count}

    app.add_api_route("/api/v1/test/validation-probe", validation_probe, methods=["GET"])

    with TestClient(app) as client:
        response = client.get("/api/v1/test/validation-probe?count=not-an-integer")

    body = response.json()
    assert response.status_code == 422
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["request_id"] == response.headers["x-request-id"]
    assert body["error"]["details"][0]["location"] == ["query", "count"]
    assert "not-an-integer" not in response.text


def test_http_exception_detail_is_not_returned() -> None:
    app = create_app(make_settings())

    def private_failure() -> None:
        raise HTTPException(status_code=404, detail="private resource identifier")

    app.add_api_route("/api/v1/test/private-failure", private_failure, methods=["GET"])

    with TestClient(app) as client:
        response = client.get("/api/v1/test/private-failure")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert "private resource identifier" not in response.text


def test_unexpected_error_does_not_leak_exception_message() -> None:
    app = create_app(make_settings())
    app.add_api_route(
        "/api/v1/test/unexpected",
        lambda: (_ for _ in ()).throw(RuntimeError("sensitive internal detail")),
        methods=["GET"],
    )

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/test/unexpected")

    assert response.headers["cache-control"] == "no-store"
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "sensitive internal detail" not in response.text


def test_private_headers_and_opaque_correlation_ids() -> None:
    from uuid import uuid4

    opaque = str(uuid4())
    with TestClient(create_app(make_settings())) as client:
        response = client.get("/api/v1/health/live", headers={"X-Request-ID": opaque})
        assert response.headers["x-request-id"] == opaque
        denied = client.get("/api/v1/operations", headers={"X-Request-ID": "example_identifier"})
        assert denied.status_code in {401, 503}
        assert denied.headers["x-request-id"] != "example_identifier"
        assert denied.headers["cache-control"] == "no-store"
        assert denied.headers["x-content-type-options"] == "nosniff"
        assert denied.headers["referrer-policy"] == "no-referrer"
