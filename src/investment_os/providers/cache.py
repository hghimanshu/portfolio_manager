"""Redis-backed caching helper for external provider responses."""

from __future__ import annotations

import json
from typing import Any

import redis


class ProviderCache:
    """Best-effort JSON cache over Redis with graceful fallback if Redis is unavailable."""

    def __init__(self, redis_client: redis.Redis | None = None, prefix: str = "investment_os:cache") -> None:
        self._redis = redis_client
        self._prefix = prefix

    def _full_key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    def get_json(self, key: str) -> dict[str, Any] | list[Any] | None:
        if self._redis is None:
            return None
        try:
            raw = self._redis.get(self._full_key(key))
            if raw is None:
                return None
            return json.loads(raw)
        except (redis.RedisError, ValueError):
            return None

    def set_json(self, key: str, value: dict[str, Any] | list[Any], ttl_seconds: int) -> None:
        if self._redis is None:
            return
        try:
            self._redis.setex(self._full_key(key), ttl_seconds, json.dumps(value, default=str))
        except redis.RedisError:
            return
