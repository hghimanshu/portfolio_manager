"""Tests for interactive Tabbed Card UI & in-place Telegram tab switching."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from investment_os.bot.handlers.intelligence import build_callback_handler
from investment_os.bot.tab_ui import TabCardStore, parse_tabbed_answer, render_tabbed_card


def test_parse_structured_json_tabbed_answer():
    raw = json.dumps(
        {
            "title": "🧾 FY2026-27 US Tax Plan",
            "tldr": "You have ₹2,168 in US dividends and ₹538 US tax withheld.",
            "summary_bullets": [
                "Claim ₹538 back via Form 67 before ITR-2",
                "Report Alpaca account in Schedule FA",
            ],
            "metrics": [
                {"label": "US Dividends", "value": "₹2,167.97 ($22.92)"},
                {"label": "US Tax Withheld", "value": "₹538.20 ($5.69)"},
            ],
            "next_steps": [
                "Confirm LRS total via /set_profile",
                "File Form 67 before Jul 31",
            ],
        }
    )
    card = parse_tabbed_answer(raw)
    assert card.title == "🧾 FY2026-27 US Tax Plan"
    assert len(card.summary_bullets) == 2
    assert len(card.metrics) == 2
    assert len(card.next_steps) == 2

    store = TabCardStore(redis_client=None)
    cid = store.save(card)

    # Summary tab
    msg_sum, kb = render_tabbed_card(card, cid, active_tab="summary")
    assert "FY2026-27 US Tax Plan" in msg_sum
    assert "Form 67" in msg_sum
    assert kb is not None
    btn_texts = [b.text for b in kb.inline_keyboard[0]]
    assert btn_texts == ["● 📌 Summary", "📊 Numbers", "✅ Next Steps"]

    # Numbers tab
    msg_num, kb_num = render_tabbed_card(card, cid, active_tab="numbers")
    assert "US Dividends" in msg_num
    assert "₹2,167.97" in msg_num
    assert [b.text for b in kb_num.inline_keyboard[0]] == ["📌 Summary", "● 📊 Numbers", "✅ Next Steps"]

    # Next Steps tab
    msg_steps, _ = render_tabbed_card(card, cid, active_tab="steps")
    assert "1." in msg_steps
    assert "Confirm LRS total" in msg_steps


def test_parse_plain_text_fallback_avoids_wall_of_text():
    raw = (
        "Your portfolio is doing well overall. Apple is leading gains by $501. "
        "Vizsla Silver is the main drag at -$703. Leveraged ETFs sit at 12.7%. "
        "Consider reviewing your gold allocation next month. Extra sentence six."
    )
    card = parse_tabbed_answer(raw)
    assert card.tldr == "Your portfolio is doing well overall."
    assert len(card.summary_bullets) <= 4
    msg, kb = render_tabbed_card(card, "abc123", active_tab="summary")
    assert "• " in msg
    assert kb is None  # no empty Numbers/Next Steps tabs


@pytest.mark.asyncio
async def test_callback_switches_tabs_in_place(db_session_factory):
    store = TabCardStore(redis_client=None)
    card = parse_tabbed_answer(
        json.dumps(
            {
                "title": "🛡️ Risk Snapshot",
                "tldr": "Leverage is 1.29x.",
                "summary_bullets": ["Top holding SGOL is 17.4%"],
                "metrics": [{"label": "Leverage", "value": "1.29x"}],
                "next_steps": ["Review TQQQ sizing"],
            }
        )
    )
    cid = store.save(card)

    cb = build_callback_handler(db_session_factory, redis_client=None, tab_store=store)
    query = SimpleNamespace(
        data=f"tab:{cid}:numbers",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=None,
    )
    update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=111))

    await cb(update, None)
    query.answer.assert_awaited_once()
    query.edit_message_text.assert_awaited_once()
    edited_text = query.edit_message_text.call_args[0][0]
    assert "📊 Numbers" in edited_text
    assert "1.29x" in edited_text


def test_gemini_client_wraps_read_timeout_as_provider_error():
    import httpx

    from investment_os.providers.base import ProviderError
    from investment_os.providers.llm.clients import GeminiLLMClient

    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("The read operation timed out")

    client = GeminiLLMClient(api_key="test-key", transport=httpx.MockTransport(_timeout_handler))
    with pytest.raises(ProviderError, match="timed out or failed"):
        client.generate("sys", "user")


def test_gemini_client_falls_back_on_429_and_uses_header_auth():
    import httpx

    from investment_os.providers.llm.clients import GeminiLLMClient

    seen_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert "key=" not in str(request.url)
        assert request.headers.get("x-goog-api-key") == "test-key"
        if "gemini-3-flash-preview" in str(request.url):
            return httpx.Response(429, json={"error": "quota"})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Fallback worked!"}]}}],
                "usageMetadata": {"totalTokenCount": 42},
            },
        )

    client = GeminiLLMClient(api_key="test-key", transport=httpx.MockTransport(_handler))
    res = client.generate("sys", "user")
    assert res.available is True
    assert res.text == "Fallback worked!"
    assert res.model == "gemini-2.5-flash"
    assert len(seen_urls) == 2


def test_parse_truncated_fenced_json_never_leaks_raw_json():
    truncated = (
        '```json\n{\n'
        '  "title": "🚀 Diversification & High-Impact Stock Picks",\n'
        '  "tldr": "Here are non-leveraged ETFs plus high-conviction cyber stocks.",\n'
        '  "summary_bullets": [\n'
        '    "PANW & CRWD lead enterprise AI cybersecurity consolidation",\n'
        '    "SNDK benefits from AI data-center NAND storage demand"\n'
        '  ],\n'
        '  "metrics": [{"label": "US Exposure", "value": "67.6%"}'
    )
    card = parse_tabbed_answer(truncated)
    assert card.title == "🚀 Diversification & High-Impact Stock Picks"
    assert "non-leveraged ETFs" in card.tldr
    assert len(card.summary_bullets) == 2
    assert len(card.metrics) == 1
    msg, _ = render_tabbed_card(card, "cid1", active_tab="summary")
    assert "```json" not in msg
    assert '"title"' not in msg
