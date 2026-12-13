"""Contract tests for Gemini, Anthropic, and OpenAI LLM clients + factory."""

import httpx
import pytest

from investment_os.core.config import Settings
from investment_os.providers.base import MissingApiKeyError, RateLimitError
from investment_os.providers.llm.base import NullLLMClient
from investment_os.providers.llm.clients import (
    AnthropicLLMClient,
    GeminiLLMClient,
    OpenAILLMClient,
    build_llm_client,
)


def test_gemini_client_and_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Gemini analysis OK"}]}}],
                "usageMetadata": {"totalTokenCount": 42},
            },
        )

    client = GeminiLLMClient("fake-key", transport=httpx.MockTransport(handler))
    res = client.generate("sys", "user")
    assert res.available is True
    assert res.provider == "gemini"
    assert res.text == "Gemini analysis OK"
    assert res.tokens_used == 42

    with pytest.raises(MissingApiKeyError):
        GeminiLLMClient("").generate("sys", "user")

    with pytest.raises(RateLimitError):
        GeminiLLMClient("k", transport=httpx.MockTransport(lambda r: httpx.Response(429))).generate(
            "sys", "user"
        )


def test_anthropic_client():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "fake-claude"
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Claude analysis OK"}],
                "usage": {"input_tokens": 10, "output_tokens": 20},
            },
        )

    client = AnthropicLLMClient("fake-claude", transport=httpx.MockTransport(handler))
    res = client.generate("sys", "user")
    assert res.provider == "anthropic"
    assert res.text == "Claude analysis OK"
    assert res.tokens_used == 30


def test_openai_client():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer fake-oai"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "OpenAI analysis OK"}}],
                "usage": {"total_tokens": 55},
            },
        )

    client = OpenAILLMClient("fake-oai", transport=httpx.MockTransport(handler))
    res = client.generate("sys", "user")
    assert res.provider == "openai"
    assert res.text == "OpenAI analysis OK"
    assert res.tokens_used == 55


def test_build_llm_client_factory():
    assert isinstance(
        build_llm_client(Settings(GEMINI_API_KEY="", ANTHROPIC_API_KEY="", OPENAI_API_KEY="")),
        NullLLMClient,
    )
    assert isinstance(
        build_llm_client(Settings(LLM_PRIMARY_PROVIDER="gemini", GEMINI_API_KEY="g")),
        GeminiLLMClient,
    )
    assert isinstance(
        build_llm_client(Settings(LLM_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="a")),
        AnthropicLLMClient,
    )
    assert isinstance(
        build_llm_client(Settings(LLM_PRIMARY_PROVIDER="openai", OPENAI_API_KEY="o")),
        OpenAILLMClient,
    )
    # Fallback when preferred key is empty
    assert isinstance(
        build_llm_client(Settings(LLM_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="", GEMINI_API_KEY="g")),
        GeminiLLMClient,
    )
