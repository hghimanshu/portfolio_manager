"""Tests for /ask conversation memory, quoted reply context, rich grounding & /clear_chat."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from investment_os.bot.handlers.intelligence import build_intelligence_handlers
from investment_os.bot.memory import ConversationMemory
from investment_os.db.seeds.tax_rules import seed_tax_rules
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.providers.llm.base import LLMResponse

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


class _CapturingLLM:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate(self, system_prompt: str, user_prompt: str, tier: str = "cloud_primary") -> LLMResponse:
        self.prompts.append(user_prompt)
        turn = len(self.prompts)
        return LLMResponse(
            text=f"Reply turn {turn}: Let's collect your LRS and dividend figures.",
            provider="mock",
            model="mock-pro",
            tokens_used=20,
            available=True,
        )


def _fake_msg(user_id: int, text: str, reply_to_text: str | None = None):
    reply_msg = SimpleNamespace(text=reply_to_text) if reply_to_text else None
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id, username="tester"),
        effective_message=SimpleNamespace(
            text=text,
            reply_to_message=reply_msg,
            reply_text=AsyncMock(),
        ),
    )


@pytest.mark.asyncio
async def test_ask_preserves_multiturn_memory_and_quoted_reply(db_session_factory, tmp_path):
    with db_session_factory() as db:
        seed_tax_rules(db)
        ImportPipeline(db, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    mem = ConversationMemory(redis_client=None)
    handlers = build_intelligence_handlers(db_session_factory, memory=mem)
    fake_llm = _CapturingLLM()

    with patch("investment_os.bot.handlers.intelligence.build_llm_client", return_value=fake_llm):
        # Turn 1: /ask with tax question
        u1 = _fake_msg(111, "/ask can you help me prepare my FY2026-27 tax data?")
        await handlers["ask"](u1, None)
        assert len(fake_llm.prompts) == 1
        assert "FY2026-27 Tax Rules:" in fake_llm.prompts[0]
        assert "AAPL" in fake_llm.prompts[0]

        # Turn 2: Natural follow-up WITHOUT /ask, replying to bot's message
        u2 = _fake_msg(
            111,
            "sure my LRS remittance was 4 lakh",
            reply_to_text="Reply turn 1: Let's collect your LRS and dividend figures.",
        )
        await handlers["ask"](u2, None)
        assert len(fake_llm.prompts) == 2
        assert "can you help me prepare my FY2026-27 tax data?" in fake_llm.prompts[1]
        assert "Reply turn 1: Let's collect your LRS and dividend figures." in fake_llm.prompts[1]
        assert "sure my LRS remittance was 4 lakh" in fake_llm.prompts[1]

        # /clear_chat resets memory
        u_clear = _fake_msg(111, "/clear_chat")
        await handlers["clear_chat"](u_clear, None)
        assert mem.get_history(111) == []


@pytest.mark.asyncio
async def test_greeting_and_persistent_menu_routing(db_session_factory, tmp_path):
    from investment_os.bot.formatting import BTN_ASK_AI, BTN_INSIGHTS, BTN_PORTFOLIO, BTN_TAX

    with db_session_factory() as db:
        seed_tax_rules(db)
        ImportPipeline(db, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    handlers = build_intelligence_handlers(db_session_factory, memory=ConversationMemory(redis_client=None))
    fake_llm = _CapturingLLM()

    with patch("investment_os.bot.handlers.intelligence.build_llm_client", return_value=fake_llm):
        # Casual "Hey" must reply warmly WITHOUT calling LLM or dumping portfolio
        u_hey = _fake_msg(111, "Hey!")
        await handlers["ask"](u_hey, None)
        assert len(fake_llm.prompts) == 0
        hey_reply = u_hey.effective_message.reply_text.call_args[0][0]
        assert "Hey" in hey_reply
        assert "<blockquote>" not in hey_reply

        # 4 persistent menu buttons route directly without calling LLM
        for btn_label, expected_snippet in [
            (BTN_PORTFOLIO, "US Portfolio"),
            (BTN_INSIGHTS, "Portfolio Insights"),
            (BTN_TAX, "India–US Tax Summary"),
            (BTN_ASK_AI, "Ask Me Anything"),
        ]:
            u_btn = _fake_msg(111, btn_label)
            await handlers["ask"](u_btn, None)
            btn_reply = u_btn.effective_message.reply_text.call_args[0][0]
            assert expected_snippet in btn_reply
            assert "<blockquote>" not in btn_reply
        assert len(fake_llm.prompts) == 0
