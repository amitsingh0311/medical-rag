"""HttpOnly auth cookie creation and consistent clearing."""

from fastapi import Request, Response

from app.core.config import Settings

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
CSRF_COOKIE = "csrf_token"


def set_auth_cookies(
    response: Response,
    settings: Settings,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
) -> None:
    """Set short-lived access and rotating refresh cookies with CSRF protection."""

    common = {"secure": settings.auth_cookie_secure, "samesite": "strict"}
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        max_age=settings.auth_access_token_minutes * 60,
        httponly=True,
        path="/api/v1",
        **common,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.auth_refresh_token_days * 86400,
        httponly=True,
        path="/api/v1/auth",
        **common,
    )
    # Clear the old path-scoped CSRF cookie. A cookie scoped to /api/v1 is
    # hidden from frontend pages under /app, so they cannot echo it in the
    # required X-CSRF-Token header for protected mutations.
    response.delete_cookie(CSRF_COOKIE, path="/api/v1", httponly=False, **common)
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=settings.auth_refresh_token_days * 86400,
        httponly=False,
        path="/",
        **common,
    )


def clear_auth_cookies(response: Response, settings: Settings) -> None:
    """Delete auth cookies using the same paths and security attributes."""

    common = {"secure": settings.auth_cookie_secure, "samesite": "strict"}
    response.delete_cookie(ACCESS_COOKIE, path="/api/v1", httponly=True, **common)
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth", httponly=True, **common)
    response.delete_cookie(CSRF_COOKIE, path="/api/v1", httponly=False, **common)
    response.delete_cookie(CSRF_COOKIE, path="/", httponly=False, **common)


def migrate_csrf_cookie(request: Request, response: Response, settings: Settings) -> None:
    """Move existing sessions from the API-only CSRF path to frontend-readable root path."""

    csrf_token = request.cookies.get(CSRF_COOKIE)
    if not csrf_token:
        return
    common = {"secure": settings.auth_cookie_secure, "samesite": "strict"}
    response.delete_cookie(CSRF_COOKIE, path="/api/v1", httponly=False, **common)
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=settings.auth_refresh_token_days * 86400,
        httponly=False,
        path="/",
        **common,
    )
