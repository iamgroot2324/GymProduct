"""Redis-backed fixed-window rate limiting.

Identifiers (IP addresses, emails) are hashed before being used in Redis keys so that
personal data is not stored in the cache. If Redis is unavailable the limiter fails
open (and logs an error) so that an outage of a non-critical dependency does not take
authentication down; readiness checks report Redis health separately.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import RateLimitedError

logger = logging.getLogger(__name__)

_UNIT_SECONDS = {
    "s": 1,
    "sec": 1,
    "second": 1,
    "m": 60,
    "min": 60,
    "minute": 60,
    "h": 3600,
    "hour": 3600,
    "d": 86400,
    "day": 86400,
}
_RULE_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d*)\s*([a-z]+)\s*$")


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """`limit` requests per `window_seconds`."""

    limit: int
    window_seconds: int

    @classmethod
    def parse(cls, value: str) -> RateLimitRule:
        """Parse strings such as `10/minute`, `5/15minutes`, `100/hour` or `3/30s`."""
        match = _RULE_RE.match(value.strip().lower())
        if match is None:
            raise ValueError(
                f"Invalid rate limit {value!r}; expected '<count>/<period>', e.g. '10/minute'."
            )
        count, multiplier, unit = match.groups()
        if unit not in _UNIT_SECONDS and len(unit) > 2 and unit.endswith("s"):
            unit = unit[:-1]  # plural form, e.g. "minutes"
        if unit not in _UNIT_SECONDS:
            raise ValueError(f"Invalid rate limit period {unit!r} in {value!r}.")
        limit = int(count)
        window = int(multiplier or 1) * _UNIT_SECONDS[unit]
        if limit < 1 or window < 1:
            raise ValueError(f"Invalid rate limit {value!r}: must allow at least 1 request.")
        return cls(limit=limit, window_seconds=window)


def _now() -> float:
    """Wall-clock seconds (a seam so tests can pin the fixed window)."""
    return time.time()


def _digest(identifier: str) -> str:
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]


class RateLimiter:
    """Counts hits per (scope, identifier) in fixed windows stored in Redis."""

    def __init__(self, redis: Redis | None, *, enabled: bool, key_prefix: str = "gymnexus:rl"):
        self._redis = redis
        self._enabled = enabled and redis is not None
        self._prefix = key_prefix

    async def hit(self, scope: str, identifier: str | None, rule: RateLimitRule) -> None:
        """Record one hit; raise `RateLimitedError` when the window's limit is exceeded."""
        if not self._enabled or self._redis is None:
            return
        now = _now()
        window_index = int(now // rule.window_seconds)
        key = f"{self._prefix}:{scope}:{_digest(identifier or 'unknown')}:{window_index}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, rule.window_seconds + 1)
                count, _ = await pipe.execute()
        except (RedisError, OSError):
            logger.error(
                "Rate limiter unavailable; allowing request (scope=%s)", scope, exc_info=True
            )
            return
        if int(count) > rule.limit:
            retry_after = max(1, math.ceil((window_index + 1) * rule.window_seconds - now))
            raise RateLimitedError(
                "Too many requests. Please wait before trying again.",
                headers={"Retry-After": str(retry_after)},
            )
