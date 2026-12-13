"""Abstract LLM provider interface and safe offline fallback."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel

ModelTier = Literal["cloud_primary", "cloud_fast", "local_optional"]


class LLMResponse(BaseModel):
    text: str
    provider: str
    model: str
    tokens_used: int = 0
    available: bool = True


class LLMClient(Protocol):
    """Replaceable interface implemented by Anthropic/OpenAI/Gemini/Ollama adapters."""

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "cloud_primary",
    ) -> LLMResponse: ...


class NullLLMClient:
    """Safe default when no LLM API key is configured.

    Never fabricates model reasoning; explicitly marks narrative generation unavailable.
    """

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "cloud_primary",
    ) -> LLMResponse:
        return LLMResponse(
            text="LLM synthesis unavailable (no API key configured).",
            provider="none",
            model="none",
            tokens_used=0,
            available=False,
        )
