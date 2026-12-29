"""Centralized API error response types and exception handlers."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ErrorDetail(BaseModel):
    """Safe, optional validation detail returned to API clients."""

    location: list[str | int]
    message: str
    code: str


class ErrorBody(BaseModel):
    """Stable API error shape."""

    code: str
    message: str
    request_id: str
    details: list[ErrorDetail] = Field(default_factory=list)


class ErrorEnvelope(BaseModel):
    """Top-level error response envelope."""

    error: ErrorBody


HTTP_MESSAGES: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "The request could not be processed."),
    401: ("UNAUTHENTICATED", "Authentication is required."),
    403: ("FORBIDDEN", "You do not have permission to perform this action."),
    404: ("RESOURCE_NOT_FOUND", "The requested resource was not found."),
    405: ("METHOD_NOT_ALLOWED", "This method is not allowed for the resource."),
    409: ("CONFLICT", "The request conflicts with the current resource state."),
    413: ("REQUEST_TOO_LARGE", "The request exceeds the allowed size."),
    422: ("VALIDATION_ERROR", "The request did not pass validation."),
    429: ("RATE_LIMITED", "Too many requests. Please try again later."),
    503: ("DEPENDENCY_UNAVAILABLE", "A required service is unavailable."),
}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def install_exception_handlers(app: FastAPI) -> None:
    """Register safe, consistent handlers for expected and unexpected failures."""

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = HTTP_MESSAGES.get(
            exc.status_code, ("HTTP_ERROR", "The request could not be completed.")
        )
        if exc.status_code == 429 and exc.detail == "generation_budget_exhausted":
            code, message = "GENERATION_BUDGET", "Generation paused by the shared token budget."
        elif exc.status_code == 413 and exc.detail == "request_token_limit":
            code, message = (
                "TOKEN_LIMIT",
                "Request exceeds the token limit. Narrow the question or library selection.",
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorEnvelope(
                error=ErrorBody(code=code, message=message, request_id=_request_id(request))
            ).model_dump(mode="json"),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            ErrorDetail(
                location=[
                    part if isinstance(part, (str, int)) else str(part)
                    for part in (
                        item["loc"][:-1] if item["type"] == "extra_forbidden" else item["loc"]
                    )
                ],
                message="Invalid value.",
                code=str(item["type"]),
            )
            for item in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=ErrorEnvelope(
                error=ErrorBody(
                    code="VALIDATION_ERROR",
                    message="The request did not pass validation.",
                    request_id=_request_id(request),
                    details=details,
                )
            ).model_dump(mode="json"),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_request_error",
            extra={"exception_type": type(exc).__name__},
        )
        return JSONResponse(
            status_code=500,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Request-ID": _request_id(request),
            },
            content=ErrorEnvelope(
                error=ErrorBody(
                    code="INTERNAL_ERROR",
                    message="An unexpected error occurred.",
                    request_id=_request_id(request),
                )
            ).model_dump(mode="json"),
        )
