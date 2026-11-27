"""Router-key and admin-token auth, plus a per-key in-memory rate limiter."""

from __future__ import annotations

import hashlib
import hmac
import time
from collections import deque

from starlette.requests import Request


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def constant_time_match(provided: str, valid: list[str]) -> bool:
    """Compares against every valid key so timing doesn't reveal which one matched."""
    matched = False
    for v in valid:
        matched |= hmac.compare_digest(provided.encode(), v.encode())
    return matched


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


class RateLimiter:
    """Sliding 60-second window per key hash."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> float | None:
        """Returns None if allowed, else seconds until the next slot frees up."""
        if self.per_minute <= 0:
            return None
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return max(60 - (now - hits[0]), 0.0)
        hits.append(now)
        return None
