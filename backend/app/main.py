"""FastAPI application factory and resource lifecycle."""

import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint

from app.api.v1.router import api_router
from app.auth.email import EmailSender
from app.cache.rag_cache import RagCache
from app.cache.redis_client import create_redis_client
from app.core.config import Settings, get_settings
from app.core.exceptions import install_exception_handlers
from app.core.logging import configure_logging, elapsed_milliseconds, request_id_context
from app.core.telemetry import Monitor, Trace, current
from app.db.session import Database
from app.documents.safety import ClamAvScanner
from app.documents.storage import create_object_storage
from app.rag.service import RagService

logger = logging.getLogger(__name__)
# Only opaque UUIDs may be copied from client headers to logs and audit records.
REQUEST_ID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.I
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create an application with configured connections managed by lifespan."""

    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)
    rag_service = RagService(app_settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        database: Database | None = None
        redis_client = None
        try:
            if app_settings.database_url is not None:
                database = Database(app_settings)
            if app_settings.redis_url is not None:
                redis_client = create_redis_client(app_settings)
                if app_settings.rag_cache_questions:
                    rag_service.cache = RagCache(redis_client, app_settings)
            application.state.database = database
            application.state.redis = redis_client
            yield
        finally:
            await rag_service.close()
            if redis_client is not None:
                await redis_client.aclose()
            if database is not None:
                await database.close()

    application = FastAPI(
        title="Medical RAG API",
        version="0.1.0",
        description="Backend foundation for a secure hospital knowledge assistant.",
        openapi_url="/openapi.json" if app_settings.app_env in {"development", "test"} else None,
        docs_url="/docs" if app_settings.app_env in {"development", "test"} else None,
        redoc_url="/redoc" if app_settings.app_env in {"development", "test"} else None,
        lifespan=lifespan,
    )
    application.state.database = None
    application.state.redis = None
    application.state.monitor = Monitor()
    application.state.settings = app_settings
    application.state.rag_service = rag_service
    application.state.email_sender = EmailSender(app_settings)
    application.state.object_storage = create_object_storage(
        root=app_settings.private_object_storage_dir,
        bucket=app_settings.object_storage_bucket,
        endpoint_url=app_settings.object_storage_endpoint,
        region_name=app_settings.object_storage_region,
    )
    application.state.file_scanner = ClamAvScanner(
        app_settings.clamav_host, app_settings.clamav_port
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Hospital-ID",
            "X-Request-ID",
            "X-CSRF-Token",
        ],
        expose_headers=["X-Request-ID", "X-Trace-ID"],
        max_age=600,
    )
    install_exception_handlers(application)
    application.include_router(api_router, prefix="/api/v1")

    @application.middleware("http")
    async def add_request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied_id = request.headers.get("X-Request-ID", "")
        request_id = supplied_id if REQUEST_ID_PATTERN.fullmatch(supplied_id) else str(uuid4())
        request.state.request_id = request_id
        context_token = request_id_context.set(request_id)
        trace = Trace()
        trace_token = current.set(trace)
        start_time = time.perf_counter()
        try:
            response = await call_next(request)
            trace.status = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Trace-ID"] = trace.trace_id
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            logger.info(
                "http_request",
                extra={
                    "method": request.method,
                    "path": getattr(request.scope.get("route"), "path", "unmatched"),
                    "trace_id": trace.trace_id,
                    "status_code": response.status_code,
                    "duration_ms": elapsed_milliseconds(start_time),
                },
            )
            return response
        finally:
            current.reset(trace_token)
            request_id_context.reset(context_token)
            hospital = getattr(request.state, "hospital_id", None)
            path = getattr(request.scope.get("route"), "path", "")
            if hospital and path != "/api/v1/operations":
                trace.duration_ms = elapsed_milliseconds(start_time)
                application.state.monitor.record(hospital, trace)

    return application


app = create_app()
