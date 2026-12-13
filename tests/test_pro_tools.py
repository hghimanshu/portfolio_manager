"""Tests for all 7 institutional pro tools + Celery Telegram auto-push helper."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from investment_os.bot.handlers.pro_tools import build_pro_tools_handlers
from investment_os.bot.notify import send_telegram_to_allowed_users
from investment_os.core.config import Settings
from investment_os.engines.analytics import (
    confirm_known_splits,
    evaluate_goal_trajectory,
    evaluate_us_estate_tax,
    scan_tax_loss_harvesting,
    simulate_trade,
)
from investment_os.engines.portfolio import reconcile_latest_snapshot
from investment_os.ingestion.pipeline import ImportPipeline

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def test_goal_simulate_harvest_estate_and_confirm_splits(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(FILE_FULL)
    p.import_file(FILE_HOLDINGS)
    reconcile_latest_snapshot(db_session, persist_findings=True)

    # 1. Goal trajectory
    g = evaluate_goal_trajectory(db_session)
    assert g.target_inr == Decimal(50000000)
    assert g.projected_18pct_inr > g.projected_15pct_inr > g.projected_12pct_inr

    # 2. Trade simulator (BUY & SELL)
    sim_buy = simulate_trade(db_session, "BUY", "NVDA", Decimal(5000))
    assert sim_buy.risk_challenged is True
    sim_sell = simulate_trade(db_session, "SELL", "AAPL", Decimal(400))
    assert sim_sell.risk_challenged is False
    assert "FIFO check:" in sim_sell.tax_note

    # 3. Tax-loss harvesting finds VZLA, SGOL, USD, COPX, GRAB
    harvest = scan_tax_loss_harvesting(db_session)
    tickers = {c.ticker for c in harvest.candidates}
    assert {"VZLA", "SGOL", "USD", "COPX", "GRAB"}.issubset(tickers)
    assert harvest.total_harvestable_loss_usd > Decimal(1000)

    # 4. US Estate Tax ($60k limit)
    est = evaluate_us_estate_tax(db_session)
    assert est.risk_level == "LOW"
    assert est.headroom_usd > Decimal(45000)

    # 5. Confirm known splits resolves all 4 split mismatches!
    res = confirm_known_splits(db_session, actor="user:111")
    assert res["confirmed_added"] == 5
    assert res["resolved_issues"] == 4

    after = reconcile_latest_snapshot(db_session, persist_findings=False)
    mismatches = [r.ticker for r in after.reconciliation if r.status == "MISMATCH"]
    assert mismatches == []


def test_telegram_notify_helper_respects_allowlist():
    sent_ids: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        sent_ids.append(body["chat_id"])
        return httpx.Response(200, json={"ok": True})

    cfg = Settings(TELEGRAM_BOT_TOKEN="123:tok", TELEGRAM_ALLOWED_USER_IDS="111,222")
    count = send_telegram_to_allowed_users("Hello", cfg, transport=httpx.MockTransport(handler))
    assert count == 2
    assert sent_ids == [111, 222]

    # Empty allowlist sends 0
    assert send_telegram_to_allowed_users("Hello", Settings(TELEGRAM_BOT_TOKEN="123:tok", TELEGRAM_ALLOWED_USER_IDS="")) == 0


@pytest.mark.asyncio
async def test_pro_tools_telegram_handlers(db_session_factory, tmp_path):
    with db_session_factory() as db:
        ImportPipeline(db, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    handlers = build_pro_tools_handlers(db_session_factory)
    assert set(handlers.keys()) == {
        "goal",
        "simulate",
        "tax_harvest",
        "estate_tax",
        "earnings",
        "confirm_splits",
        "set_profile",
        "daily",
        "weekly",
        "journal",
        "reprice_mf",
    }

    for cmd, text in [
        ("goal", "/goal"),
        ("simulate", "/simulate BUY NVDA 200"),
        ("tax_harvest", "/tax_harvest"),
        ("estate_tax", "/estate_tax"),
        ("set_profile", "/set_profile carried_forward_capital_losses 0"),
    ]:
        upd = SimpleNamespace(
            effective_user=SimpleNamespace(id=111, username="tester"),
            effective_message=SimpleNamespace(text=text, reply_text=AsyncMock()),
        )
        await handlers[cmd](upd, None)
        upd.effective_message.reply_text.assert_awaited_once()
