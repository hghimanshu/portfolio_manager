"""Tests for V3 Upgrades: Watchdog Supervisor, Live Chat Tools, Price Alerts, Thesis & Earnings Briefs."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from investment_os.bot.handlers.v3_tools import build_v3_handlers
from investment_os.bot.tab_ui import TabCardStore, render_tabbed_card
from investment_os.db.models import (
    AgentExecution,
    AgentExecutionStatus,
    Alert,
    FxRate,
    MarketPrice,
)
from investment_os.engines.chat_tools import extract_candidate_tickers
from investment_os.engines.earnings_brief import UpcomingEarningsItem, build_earnings_brief_card
from investment_os.engines.price_alerts import (
    add_price_alert,
    delete_price_alert,
    evaluate_price_alerts,
    list_price_alerts,
    parse_natural_price_alert,
)
from investment_os.engines.supervisor import (
    build_supervisor_tabbed_card,
    persist_supervisor_alert_if_needed,
    run_supervisor_audit,
)
from investment_os.engines.thesis import build_thesis_tabbed_card, load_all_theses, save_thesis
from investment_os.ingestion.pipeline import ImportPipeline
from tests.fixtures import get_holdings_file


def test_supervisor_watchdog_detects_failed_agent_and_dedups_alert(db_session, tmp_path):
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(get_holdings_file())
    db_session.add(
        AgentExecution(
            agent_id="stock_research_scout",
            trigger="scheduled",
            status=AgentExecutionStatus.FAILED,
            error_detail="Finnhub HTTP 503",
        )
    )
    db_session.commit()

    report = run_supervisor_audit(db_session)
    assert report.overall_status == "CRITICAL"
    assert any("A3 Stock Scout failed" in a for a in report.anomalies)

    card = build_supervisor_tabbed_card(report)
    msg, kb = render_tabbed_card(card, "sup1", active_tab="summary")
    assert "System Mission Control" in msg
    assert kb is not None
    assert [b.text for b in kb.inline_keyboard[0]] == ["● 💠 Overview", "🤖 Agents (9)", "📡 Feeds"]

    # Alert creation is idempotent within the 6-hour bucket
    a1 = persist_supervisor_alert_if_needed(db_session, report)
    a2 = persist_supervisor_alert_if_needed(db_session, report)
    assert a1 is not None
    assert a2 is None
    assert db_session.query(Alert).filter_by(alert_type="supervisor_watchdog").count() == 1


def test_chat_tools_ticker_extraction():
    tickers = extract_candidate_tickers(
        "Compare crowdstrike, palo alto and sandisk vs my INR tax and ETF SIP"
    )
    assert tickers == ["CRWD", "PANW", "SNDK"]
    assert extract_candidate_tickers("Should I buy $NVDA or AAPL?") == ["NVDA", "AAPL"]


def test_custom_price_and_fx_alerts_lifecycle(db_session, tmp_path):
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(get_holdings_file())

    # Natural-language parser
    parsed = parse_natural_price_alert("Alert me if NVDA drops below $115")
    assert parsed == ("NVDA", "<", Decimal(115))
    parsed_fx = parse_natural_price_alert("Notify me when USD/INR crosses 86.5")
    assert parsed_fx == ("USDINR", ">", Decimal("86.5"))

    r1 = add_price_alert(db_session, "NVDA", "<", Decimal(120))
    r2 = add_price_alert(db_session, "USDINR", ">", Decimal(85))
    assert len(list_price_alerts(db_session)) == 2

    # Seed verified live price & FX that trigger both
    db_session.add(
        MarketPrice(
            ticker="NVDA",
            price_timestamp=datetime.now(UTC),
            close=Decimal("114.50"),
            source_name="finnhub",
            source_url="https://finnhub.io",
        )
    )
    db_session.add(
        FxRate(
            pair="USD/INR",
            rate_date=date.today(),
            rate=Decimal("86.25"),
            rate_type="spot",
            source_name="frankfurter",
            source_url="https://api.frankfurter.dev",
        )
    )
    db_session.commit()

    fired = evaluate_price_alerts(db_session)
    assert len(fired) == 2
    # 1-time firing: active rules now 0, re-evaluating fires 0
    assert list_price_alerts(db_session, active_only=True) == []
    assert evaluate_price_alerts(db_session) == []
    assert delete_price_alert(db_session, r1.id) is True
    assert delete_price_alert(db_session, r2.id) is True


def test_living_thesis_and_earnings_brief_cards(db_session, tmp_path):
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(get_holdings_file())

    saved = save_thesis(
        db_session,
        "NVDA",
        bull_case="Dominant AI data-center GPU & CUDA moat.",
        bear_case="Hyperscaler custom ASICs compressing margins.",
        invalidation_trigger="Gross margin falls below 65% for 2 consecutive quarters.",
        conviction="High",
    )
    assert "NVDA" in load_all_theses(db_session)

    t_card = build_thesis_tabbed_card(db_session, saved)
    t_msg, t_kb = render_tabbed_card(t_card, "th1", active_tab="summary")
    assert "Living Thesis · NVDA" in t_msg
    assert t_kb is not None
    assert [b.text for b in t_kb.inline_keyboard[0]] == ["● 💠 Thesis", "📊 Position", "⚠️ Invalidation"]

    e_card = build_earnings_brief_card(
        [
            UpcomingEarningsItem(
                ticker="AAPL",
                report_date=date(2026, 12, 28),
                days_away=9,
                eps_estimate="$2.45",
                position_value_usd=Decimal("1640.07"),
                unrealised_pnl_usd=Decimal("501.02"),
                portfolio_weight_pct=Decimal("15.2"),
            )
        ]
    )
    e_msg, e_kb = render_tabbed_card(e_card, "eb1", active_tab="summary")
    assert "Pre-Earnings Briefing" in e_msg
    assert "AAPL" in e_msg
    assert e_kb is not None


@pytest.mark.asyncio
async def test_v3_supervisor_and_alert_commands(db_session_factory):
    handlers = build_v3_handlers(db_session_factory, tab_store=TabCardStore())
    msg = SimpleNamespace(text="/supervisor", reply_text=AsyncMock())
    upd = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=111))

    await handlers["supervisor"](upd, None)
    reply = msg.reply_text.call_args[0][0]
    assert "System Mission Control" in reply
    assert "<blockquote>" not in reply

    msg2 = SimpleNamespace(text="/alert_price NVDA < 115", reply_text=AsyncMock())
    upd2 = SimpleNamespace(effective_message=msg2, effective_user=SimpleNamespace(id=111))
    await handlers["alert_price"](upd2, None)
    assert "NVDA" in msg2.reply_text.call_args[0][0]
