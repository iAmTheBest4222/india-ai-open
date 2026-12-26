import time
from collections import defaultdict, deque

from app.core.exceptions import AppError


class LocalRateLimiter:
    """Small per-process limiter; use a shared gateway/Redis limiter in multi-replica production."""
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window: int = 60) -> None:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and hits[0] <= now - window:
            hits.popleft()
        if len(hits) >= limit:
            raise AppError(429, "RATE_LIMITED", "Too many requests. Try again later.")
        hits.append(now)


rate_limiter = LocalRateLimiter()
