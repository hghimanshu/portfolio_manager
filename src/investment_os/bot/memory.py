"""Per-user rolling conversation memory for Telegram /ask and free-text chat."""

from __future__ import annotations

import json
from collections import defaultdict

import redis

DEFAULT_MAX_TURNS = 6  # 3 user + 3 assistant messages (token-efficient)
DEFAULT_TTL_SECONDS = 86400  # 24 hours
DEFAULT_MAX_CHARS_PER_TURN = 280


class ConversationMemory:
    """Stores recent chat turns per user_id in Redis with in-process fallback."""

    def __init__(
        self,
        redis_client: redis.Redis | None = None,
        max_turns: int = DEFAULT_MAX_TURNS,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._redis = redis_client
        self._max_turns = max_turns
        self._ttl = ttl_seconds
        self._local: dict[int, list[dict[str, str]]] = defaultdict(list)

    def _key(self, user_id: int) -> str:
        return f"investment_os:chat_memory:{user_id}"

    def get_history(self, user_id: int) -> list[dict[str, str]]:
        if self._redis is not None:
            try:
                raw = self._redis.get(self._key(user_id))
                if raw is not None:
                    data = json.loads(raw)
                    if isinstance(data, list):
                        return data[-self._max_turns :]
            except (redis.RedisError, ValueError):
                pass
        return list(self._local.get(user_id, []))[-self._max_turns :]

    def append(self, user_id: int, role: str, text: str) -> None:
        history = self.get_history(user_id)
        history.append({"role": role, "text": text.strip()[:DEFAULT_MAX_CHARS_PER_TURN]})
        trimmed = history[-self._max_turns :]
        self._local[user_id] = trimmed
        if self._redis is not None:
            try:
                self._redis.setex(self._key(user_id), self._ttl, json.dumps(trimmed))
            except redis.RedisError:
                pass

    def clear(self, user_id: int) -> None:
        self._local.pop(user_id, None)
        if self._redis is not None:
            try:
                self._redis.delete(self._key(user_id))
            except redis.RedisError:
                pass

    def format_for_prompt(self, user_id: int) -> str:
        history = self.get_history(user_id)
        if not history:
            return "(No prior messages in this conversation.)"
        lines = []
        for turn in history:
            speaker = "User" if turn["role"] == "user" else "Investment OS"
            lines.append(f"{speaker}: {turn['text']}")
        return "\n".join(lines)
