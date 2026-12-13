"""Redis-backed fixed-window limits for public authentication endpoints."""

import hashlib
import hmac

from fastapi import HTTPException, Request
from redis.exceptions import RedisError

_INCREMENT_WITH_TTL = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('TTL', KEYS[1])}
"""


async def enforce_rate_limit(
    request: Request,
    scope: str,
    identity: str,
    *,
    limit: int,
    window_seconds: int,
) -> None:
    """Fail closed when Redis is unavailable; store only a hash of the identifier."""

    redis = request.app.state.redis
    if redis is None:
        raise HTTPException(status_code=503, detail="Rate-limit service unavailable")
    settings = request.app.state.settings
    digest = hmac.new(
        settings.auth_token_secret.get_secret_value().encode("utf-8"),
        identity.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    try:
        result = await redis.eval(
            _INCREMENT_WITH_TTL,
            1,
            f"auth:limit:{scope}:{digest}",
            window_seconds,
        )
    except RedisError:
        raise HTTPException(status_code=503, detail="Rate-limit service unavailable") from None
    count, retry_after = int(result[0]), max(int(result[1]), 1)
    if count > limit:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
