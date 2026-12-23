"""Fixed-window in-process rate limiter (single API process in v1; see DECISIONS.md)."""

import time
from collections import defaultdict


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = defaultdict(list)

    def hit(self, key: str, limit: int, window_s: float = 60.0) -> bool:
        """Record one hit; return False if the key is over the limit."""
        now = time.monotonic()
        hits = [t for t in self._hits[key] if now - t < window_s]
        allowed = len(hits) < limit
        if allowed:
            hits.append(now)
        self._hits[key] = hits
        return allowed

    def reset(self) -> None:
        self._hits.clear()


login_limiter = RateLimiter()
chat_limiter = RateLimiter()  # public chat: per session (messages) and per IP (sessions)
