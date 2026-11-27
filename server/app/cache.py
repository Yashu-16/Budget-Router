"""Exact-match response cache (spec 6.5).

The key covers every field that can change the answer, not just the six the spec
lists: e.g. reasoning_effort or tool settings alter the output. Router mode and
forced check are in the key too, so an `escalate_only` baseline can never be served
an Ember answer cached by `auto` (that would corrupt benchmarks).
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import CacheEntry, utcnow

# Transport-only fields that never change the answer.
_IGNORED = {"stream", "stream_options", "model", "user", "metadata"}


def is_cacheable(body: dict[str, Any], header: str | None) -> bool:
    if (header or "").lower() == "off":
        return False
    temperature = body.get("temperature")
    return temperature is None or float(temperature) == 0.0


def cache_key(body: dict[str, Any], *, mode: str, check: str) -> str:
    material = {k: v for k, v in body.items() if k not in _IGNORED}
    material["__router"] = {"mode": mode, "check": check}
    canonical = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class ResponseCache:
    def __init__(self, session_factory: sessionmaker[Session], ttl_seconds: int) -> None:
        self._sf = session_factory
        self._ttl = ttl_seconds

    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        with self._sf() as s:
            entry = s.get(CacheEntry, key)
            if entry is None:
                return None
            if utcnow() - entry.created_at > timedelta(seconds=self._ttl):
                return None
            return json.loads(entry.response_json), entry.route

    def put(self, key: str, response: dict[str, Any], route: str) -> None:
        with self._sf.begin() as s:
            s.merge(CacheEntry(key=key, response_json=json.dumps(response), route=route, created_at=utcnow()))
