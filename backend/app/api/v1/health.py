"""Liveness and dependency readiness endpoints."""

import asyncio

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from app.cache.redis_client import ping_redis

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(BaseModel):
    """Process liveness response."""

    status: str = "ok"


class ReadinessResponse(BaseModel):
    """Dependency readiness response with no connection details."""

    status: str
    dependencies: dict[str, bool]


@router.get("/live", response_model=LivenessResponse)
async def liveness() -> LivenessResponse:
    """Confirm that the process can serve HTTP requests."""

    return LivenessResponse()


@router.get("/ready", response_model=ReadinessResponse)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    """Probe PostgreSQL and Redis and return 503 if either is unavailable."""

    database = getattr(request.app.state, "database", None)
    redis_client = getattr(request.app.state, "redis", None)

    async def check_database() -> bool:
        if database is None:
            return False
        try:
            await database.ping()
            return True
        except Exception:
            return False

    async def check_redis() -> bool:
        if redis_client is None:
            return False
        try:
            await ping_redis(redis_client)
            return True
        except Exception:
            return False

    database_ready, redis_ready = await asyncio.gather(check_database(), check_redis())
    is_ready = database_ready and redis_ready
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ok" if is_ready else "not_ready",
        dependencies={"postgres": database_ready, "redis": redis_ready},
    )
