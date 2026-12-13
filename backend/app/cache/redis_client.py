"""Async Redis client lifecycle and readiness probe."""

from redis.asyncio import Redis

from app.core.config import Settings


def create_redis_client(settings: Settings) -> Redis:
    """Construct a Redis client without opening a connection immediately."""

    if settings.redis_url is None:
        raise ValueError("REDIS_URL is required to initialize Redis")
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )


async def ping_redis(client: Redis) -> None:
    """Raise when Redis is not responding."""

    await client.ping()
