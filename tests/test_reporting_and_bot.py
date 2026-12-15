"""Tests for Phase 6: daily/weekly reports, alert dedup, Beat schedule, and Telegram commands."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from investment_os.bot.handlers.intelligence import build_intelligence_handlers
from investment_os.core.pause import PauseController
from investment_os.db.models import Alert, AlertSeverity
from investment_os.db.seeds.tax_rules import seed_tax_rules
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.reporting.reports import (
    build_daily_report,
    build_weekly_report,
    dispatch_pending_alerts,
)
from investment_os.workers.celery_app import celery_app

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def _fake_update(user_id: int, text: str):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id, username="tester"),
        effective_message=SimpleNamespace(text=text, reply_text=AsyncMock()),
    )


def test_daily_and_weekly_reports_with_real_data(db_session, tmp_path):
    seed_tax_rules(db_session)
    pipeline = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    pipeline.import_file(FILE_FULL)
    pipeline.import_file(FILE_HOLDINGS)

    daily = build_daily_report(db_session)
    assert "INVESTMENT OS — DAILY REPORT" in daily
    assert "XIRR: UNAVAILABLE" in daily
    assert "LEVERAGED_EXPOSURE" in daily or "Leveraged ETF" in daily
    assert "Execute all trades manually" in daily

    weekly = build_weekly_report(db_session)
    for num in range(1, 15):
        assert f"{num}. " in weekly
    assert "PROVISIONAL" in weekly
    assert "FY2026-27" in weekly


@pytest.mark.asyncio
async def test_alert_deduplication_and_pause_gate(db_session):
    sent: list[str] = []

    async def fake_send(text: str) -> None:
        sent.append(text)

    # Insert two alerts with the exact same dedup_key
    for i in range(2):
        db_session.add(
            Alert(
                ticker="NVDA",
                severity=AlertSeverity.HIGH,
                alert_type="earnings",
                dedup_key="news:NVDA:dup123",
                title=f"NVDA Q4 earnings #{i + 1}",
                why_it_matters="Material guidance update.",
                action_required="Review position.",
            )
        )
    db_session.commit()

    # Global pause blocks all dispatches
    PauseController(db_session).pause_all(actor="user:1")
    assert await dispatch_pending_alerts(db_session, fake_send) == 0
    assert sent == []

    # After resume, identical dedup_key dispatches ONCE only
    PauseController(db_session).resume_all(actor="user:1")
    assert await dispatch_pending_alerts(db_session, fake_send) == 1
    assert len(sent) == 1
    assert "Why it matters:" in sent[0]
    assert "Action required:" in sent[0]


def test_celery_beat_schedule_configured():
    sched = celery_app.conf.beat_schedule
    assert "scheduled-agent-sweep" in sched
    assert "daily-telegram-report" in sched
    assert "weekly-telegram-report" in sched
    assert celery_app.conf.timezone == "Asia/Kolkata"


@pytest.mark.asyncio
async def test_full_telegram_intelligence_commands(db_session_factory, tmp_path):
    with db_session_factory() as db:
        seed_tax_rules(db)
        pipeline = ImportPipeline(db, archive_dir=tmp_path / "archive")
        pipeline.import_file(FILE_FULL)
        pipeline.import_file(FILE_HOLDINGS)

    handlers = build_intelligence_handlers(db_session_factory)
    expected_cmds = {
        "portfolio",
        "holdings",
        "insights",
        "sync_market",
        "market",
        "opportunities",
        "discover",
        "watchlist",
        "watch_add",
        "watch_remove",
        "risk",
        "diversification",
        "tax",
        "tax_calendar",
        "review",
        "news",
        "alerts",
        "ask",
        "clear_chat",
    }
    assert set(handlers.keys()) == expected_cmds

    for cmd in expected_cmds - {"sync_market", "ask", "discover", "review"}:
        text = (
            "/watch_add NVDA 115 Pullback entry"
            if cmd == "watch_add"
            else "/watch_remove NVDA"
            if cmd == "watch_remove"
            else f"/{cmd}"
        )
        upd = _fake_update(111, text)
        await handlers[cmd](upd, None)
        upd.effective_message.reply_text.assert_awaited_once()
        reply = upd.effective_message.reply_text.call_args[0][0]
        assert len(reply) > 10
