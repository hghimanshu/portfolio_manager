"""Shared BaseAgent contract: pause checks, execution logging, and safe failure handling."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any, Literal

import redis
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.core.pause import PauseController
from investment_os.db.models import AgentExecution, AgentExecutionStatus, AgentOutput
from investment_os.providers.llm.base import LLMClient, NullLLMClient


class AgentResult(BaseModel):
    """Structured output returned by every specialist agent."""

    agent_id: str
    status: Literal["success", "skipped_paused", "failed"] = "success"
    summary: str
    confidence: Literal["HIGH", "MEDIUM", "LOW"] = "MEDIUM"
    data_gaps: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    escalate_to_orchestrator: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)
    tokens_used: int = 0


class BaseAgent(ABC):
    """Base class guaranteeing pause respect, auditability, and fault isolation."""

    agent_id: str
    schema_version: str = "1.0"

    def __init__(
        self,
        db: Session,
        llm: LLMClient | None = None,
        redis_client: redis.Redis | None = None,
    ) -> None:
        self._db = db
        self._llm = llm or NullLLMClient()
        self._pause = PauseController(db=db, redis_client=redis_client)

    @abstractmethod
    def execute(self, context: dict[str, Any]) -> AgentResult:
        """Implement domain logic; called only when not paused."""

    def run(
        self,
        context: dict[str, Any] | None = None,
        trigger: str = "scheduled",
        task_id: str | None = None,
    ) -> AgentResult:
        """Execute agent with pause gate, execution logging, and error containment."""
        ctx = context or {}
        if self._pause.is_agent_paused(self.agent_id):
            now = datetime.now(UTC)
            self._db.add(
                AgentExecution(
                    agent_id=self.agent_id,
                    task_id=task_id,
                    trigger=trigger,
                    status=AgentExecutionStatus.SKIPPED_PAUSED,
                    started_at=now,
                    finished_at=now,
                )
            )
            self._db.commit()
            return AgentResult(
                agent_id=self.agent_id,
                status="skipped_paused",
                summary=f"Agent '{self.agent_id}' skipped because pause is active.",
                confidence="HIGH",
            )

        execution = AgentExecution(
            agent_id=self.agent_id,
            task_id=task_id,
            trigger=trigger,
            status=AgentExecutionStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        self._db.add(execution)
        self._db.commit()

        try:
            result = self.execute(ctx)
            execution.status = AgentExecutionStatus.SUCCESS
            execution.finished_at = datetime.now(UTC)
            execution.tokens_used = result.tokens_used
            execution.data_gaps = result.data_gaps

            self._db.add(
                AgentOutput(
                    execution_id=execution.id,
                    agent_id=self.agent_id,
                    schema_version=self.schema_version,
                    payload=result.model_dump(mode="json"),
                    confidence=result.confidence,
                    escalated=result.escalate_to_orchestrator,
                )
            )
            self._db.commit()
            return result
        except Exception as exc:  # noqa: BLE001 — intentional fault-isolation boundary per agent run
            self._db.rollback()
            execution.status = AgentExecutionStatus.FAILED
            execution.finished_at = datetime.now(UTC)
            execution.error_detail = f"{type(exc).__name__}: {exc}"
            self._db.add(execution)
            self._db.commit()
            return AgentResult(
                agent_id=self.agent_id,
                status="failed",
                summary=f"Agent '{self.agent_id}' failed: {type(exc).__name__}: {exc}",
                confidence="LOW",
                escalate_to_orchestrator=True,
                data_gaps=[str(exc)],
            )
