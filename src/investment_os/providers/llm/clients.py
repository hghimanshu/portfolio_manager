"""Concrete HTTP LLM adapters: Gemini (free tier), Anthropic, and OpenAI.

All adapters use httpx directly (no heavy SDK lock-in) and support injectable
httpx transports for offline contract testing.
"""

from __future__ import annotations

import httpx

from investment_os.core.config import Settings
from investment_os.providers.base import MissingApiKeyError, ProviderError, RateLimitError
from investment_os.providers.llm.base import LLMClient, LLMResponse, ModelTier, NullLLMClient

_LLM_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=15.0, pool=10.0)


def _post_with_retry(
    url: str,
    *,
    provider_name: str,
    transport: httpx.BaseTransport | None = None,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    json_body: dict | None = None,
    max_attempts: int = 2,
) -> httpx.Response:
    """POST to an LLM endpoint with 60s read timeout, 1 retry, and clean ProviderError wrapping."""
    last_exc: Exception | None = None
    for _ in range(max_attempts):
        try:
            with httpx.Client(transport=transport, timeout=_LLM_TIMEOUT) as client:
                return client.post(url, headers=headers, params=params, json=json_body)
        except httpx.HTTPError as exc:
            last_exc = exc
    raise ProviderError(f"{provider_name} request timed out or failed: {last_exc}") from last_exc


class GeminiLLMClient:
    """Google Gemini API client (recommended free-tier cloud option)."""

    provider_name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    )

    def __init__(
        self,
        api_key: str,
        primary_model: str = "gemini-3-flash-preview",
        fast_model: str = "gemini-3-flash-preview",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._models = {
            "cloud_primary": primary_model,
            "cloud_fast": fast_model,
            "local_optional": fast_model,
        }
        self._transport = transport

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "cloud_primary",
    ) -> LLMResponse:
        if not self._api_key:
            raise MissingApiKeyError("GEMINI_API_KEY is not configured.")
        primary = self._models[tier]
        candidate_models = [primary, *[m for m in self.FALLBACK_MODELS if m != primary]]
        headers = {
            "x-goog-api-key": self._api_key,
            "content-type": "application/json",
        }
        resp: httpx.Response | None = None
        used_model = primary
        for model in candidate_models:
            gen_cfg: dict = {"maxOutputTokens": 1024, "temperature": 0.3}
            if model.startswith(("gemini-2.5", "gemini-3")):
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 512}
            body = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            url = f"{self.BASE_URL}/{model}:generateContent"
            resp = _post_with_retry(
                url,
                provider_name=self.provider_name,
                transport=self._transport,
                headers=headers,
                json_body=body,
            )
            used_model = model
            if resp.status_code in (429, 404):
                continue
            break

        assert resp is not None
        if resp.status_code == 429:
            raise RateLimitError("Gemini API rate limit exceeded across all fallback models (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"Gemini error {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        candidates = data.get("candidates") or []
        text = ""
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
        usage = data.get("usageMetadata", {})
        tokens = int(usage.get("totalTokenCount", 0) or 0)
        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=used_model,
            tokens_used=tokens,
            available=True,
        )


class AnthropicLLMClient:
    """Anthropic Claude Messages API client."""

    provider_name = "anthropic"
    API_URL = "https://api.anthropic.com/v1/messages"
    FALLBACK_MODELS: tuple[str, ...] = (
        "claude-sonnet-4-6",
        "claude-sonnet-5",
        "claude-haiku-4-5-20251001",
    )

    def __init__(
        self,
        api_key: str,
        primary_model: str = "claude-sonnet-4-6",
        fast_model: str = "claude-haiku-4-5-20251001",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._models = {
            "cloud_primary": primary_model,
            "cloud_fast": fast_model,
            "local_optional": fast_model,
        }
        self._transport = transport

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "cloud_primary",
    ) -> LLMResponse:
        if not self._api_key:
            raise MissingApiKeyError("ANTHROPIC_API_KEY is not configured.")
        primary = self._models[tier]
        candidate_models = [primary, *[m for m in self.FALLBACK_MODELS if m != primary]]
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        resp: httpx.Response | None = None
        used_model = primary
        for model in candidate_models:
            body = {
                "model": model,
                "max_tokens": 1024,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            resp = _post_with_retry(
                self.API_URL,
                provider_name=self.provider_name,
                transport=self._transport,
                headers=headers,
                json_body=body,
            )
            used_model = model
            if resp.status_code in (404, 429):
                continue
            break

        assert resp is not None
        if resp.status_code == 429:
            raise RateLimitError("Anthropic API rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"Anthropic error {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        blocks = data.get("content", [])
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        usage = data.get("usage", {})
        tokens = int(usage.get("input_tokens", 0) or 0) + int(usage.get("output_tokens", 0) or 0)
        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=used_model,
            tokens_used=tokens,
            available=True,
        )


class OpenAILLMClient:
    """OpenAI Chat Completions API client (ready for future paid-key use)."""

    provider_name = "openai"
    API_URL = "https://api.openai.com/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        primary_model: str = "gpt-4o",
        fast_model: str = "gpt-4o-mini",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._models = {
            "cloud_primary": primary_model,
            "cloud_fast": fast_model,
            "local_optional": fast_model,
        }
        self._transport = transport

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "cloud_primary",
    ) -> LLMResponse:
        if not self._api_key:
            raise MissingApiKeyError("OPENAI_API_KEY is not configured.")
        model = self._models[tier]
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = _post_with_retry(
            self.API_URL,
            provider_name=self.provider_name,
            transport=self._transport,
            headers=headers,
            json_body=body,
        )
        if resp.status_code == 429:
            raise RateLimitError("OpenAI API rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"OpenAI error {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        choices = data.get("choices") or []
        text = choices[0].get("message", {}).get("content", "").strip() if choices else ""
        usage = data.get("usage", {})
        tokens = int(usage.get("total_tokens", 0) or 0)
        return LLMResponse(
            text=text,
            provider=self.provider_name,
            model=model,
            tokens_used=tokens,
            available=True,
        )


def build_llm_client(settings: Settings) -> LLMClient:
    """Select the configured LLM provider adapter, falling back to NullLLMClient."""
    pref = settings.llm_primary_provider.strip().lower()
    if pref == "gemini" and settings.gemini_api_key:
        return GeminiLLMClient(
            settings.gemini_api_key,
            primary_model=settings.gemini_primary_model,
            fast_model=settings.gemini_fast_model,
        )
    if pref == "anthropic" and settings.anthropic_api_key:
        return AnthropicLLMClient(
            settings.anthropic_api_key,
            primary_model=settings.anthropic_primary_model,
            fast_model=settings.anthropic_fast_model,
        )
    if pref == "openai" and settings.openai_api_key:
        return OpenAILLMClient(settings.openai_api_key)
    # Fallback to whichever cloud key IS present
    if settings.gemini_api_key:
        return GeminiLLMClient(
            settings.gemini_api_key,
            primary_model=settings.gemini_primary_model,
            fast_model=settings.gemini_fast_model,
        )
    if settings.anthropic_api_key:
        return AnthropicLLMClient(
            settings.anthropic_api_key,
            primary_model=settings.anthropic_primary_model,
            fast_model=settings.anthropic_fast_model,
        )
    if settings.openai_api_key:
        return OpenAILLMClient(settings.openai_api_key)
    return NullLLMClient()
