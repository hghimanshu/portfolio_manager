"""Global and per-agent pause controller backed by Redis and PostgreSQL."""

import json
from datetime import UTC, datetime

import redis
from sqlalchemy.orm import Session

from investment_os.db.models import AuditLog, SystemState

GLOBAL_PAUSE_KEY = "global_pause"


def _agent_pause_key(agent_id: str) -> str:
    return f"agent_pause:{agent_id}"


class PauseController:
    """Manages global (/pause_all) and per-agent pause state without deleting data."""

    def __init__(self, db: Session, redis_client: redis.Redis | None = None) -> None:
        self._db = db
        self._redis = redis_client

    def _read_state(self, key: str) -> bool:
        if self._redis is not None:
            try:
                cached = self._redis.get(f"investment_os:{key}")
                if cached is not None:
                    data = json.loads(cached)
                    return bool(data.get("paused", False))
            except redis.RedisError:
                pass

        row = self._db.get(SystemState, key)
        if row is None:
            return False
        paused = bool(row.value.get("paused", False))
        self._write_redis(key, paused)
        return paused

    def _write_redis(self, key: str, paused: bool) -> None:
        if self._redis is None:
            return
        try:
            self._redis.set(f"investment_os:{key}", json.dumps({"paused": paused}))
        except redis.RedisError:
            pass

    def _set_state(self, key: str, paused: bool, actor: str, action: str) -> None:
        now = datetime.now(UTC)
        row = self._db.get(SystemState, key)
        payload = {"paused": paused, "updated_at": now.isoformat()}
        if row is None:
            row = SystemState(key=key, value=payload, updated_by=actor, updated_at=now)
            self._db.add(row)
        else:
            row.value = payload
            row.updated_by = actor
            row.updated_at = now

        self._db.add(
            AuditLog(
                actor=actor,
                action=action,
                entity_type="system_state",
                entity_id=key,
                details=payload,
            )
        )
        self._db.commit()
        self._write_redis(key, paused)

    def is_global_paused(self) -> bool:
        """Return True if global pause is active."""
        return self._read_state(GLOBAL_PAUSE_KEY)

    def is_agent_paused(self, agent_id: str) -> bool:
        """Return True if either global pause or per-agent pause is active."""
        if self.is_global_paused():
            return True
        return self._read_state(_agent_pause_key(agent_id))

    def pause_all(self, actor: str) -> None:
        """Activate global pause."""
        self._set_state(GLOBAL_PAUSE_KEY, True, actor, "pause_all")

    def resume_all(self, actor: str) -> None:
        """Clear global pause."""
        self._set_state(GLOBAL_PAUSE_KEY, False, actor, "resume_all")

    def pause_agent(self, agent_id: str, actor: str) -> None:
        """Pause a specific agent."""
        self._set_state(_agent_pause_key(agent_id), True, actor, "pause_agent")

    def resume_agent(self, agent_id: str, actor: str) -> None:
        """Resume a specific agent."""
        self._set_state(_agent_pause_key(agent_id), False, actor, "resume_agent")
