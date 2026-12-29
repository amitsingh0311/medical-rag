"""Operator-only, server-wide Redis monitoring. Never return global counters via tenant APIs."""

import asyncio
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.cache.redis_client import create_redis_client
from app.core.config import Settings


async def snapshot(client: Redis) -> dict[str, int | float | None]:
    memory = await client.info("memory")
    stats = await client.info("stats")
    used = int(memory["used_memory"])
    limit = int(memory["maxmemory"])
    return dict(
        used_bytes=used,
        peak_bytes=int(memory["used_memory_peak"]),
        limit_bytes=limit or None,
        used_percent=round(100 * used / limit, 2) if limit else None,
        evictions=int(stats["evicted_keys"]),
        expired=int(stats["expired_keys"]),
    )


async def main() -> None:
    client = create_redis_client(Settings())
    try:
        print(json.dumps(await snapshot(client), indent=2))
    except (RedisError, OSError, KeyError, ValueError):
        raise SystemExit(
            "Redis INFO unavailable. Check operator access and service health."
        ) from None
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
