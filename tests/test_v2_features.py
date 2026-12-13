"""Tests for V2 features: Statistical Risk, AMFI MF Repricing, Decision Journal, and Read-Only Dashboard."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from investment_os.agents.specialists import BehaviourAnalystAgent
from investment_os.api.main import app
from investment_os.bot.handlers.pro_tools import build_pro_tools_handlers
from investment_os.core.config import Settings, get_settings
from investment_os.db.base import get_db
from investment_os.db.models import Holding, MarketPrice
from investment_os.engines.risk import compute_statistical_risk_metrics
from investment_os.ingestion.indian_parser import import_indian_holdings
from investment_os.providers.india.amfi import AmfiMfProvider, reprice_indian_mfs_from_amfi
from investment_os.workers.celery_app import celery_app


def test_statistical_risk_insufficient_then_available(db_session):
    empty = compute_statistical_risk_metrics(db_session)
    assert empty.status == "INSUFFICIENT_HISTORY"

    base_dt = datetime(2026, 12, 1, 21, 0, tzinfo=UTC)
    nvda_prices = [Decimal(100), Decimal(104), Decimal(102), Decimal(108), Decimal(112), Decimal(110)]
    msft_prices = [Decimal(400), Decimal(412), Decimal(406), Decimal(424), Decimal(436), Decimal(430)]
    for i, (pn, pm) in enumerate(zip(nvda_prices, msft_prices)):
        ts = base_dt + timedelta(days=i)
        db_session.add(
            MarketPrice(
                ticker="NVDA",
                price_timestamp=ts,
                close=pn,
                source_name="test",
                source_url="https://example.com/nvda",
                fetched_at=ts,
            )
        )
        db_session.add(
            MarketPrice(
                ticker="MSFT",
                price_timestamp=ts,
                close=pm,
                source_name="test",
                source_url="https://example.com/msft",
                fetched_at=ts,
            )
        )
    db_session.commit()

    rep = compute_statistical_risk_metrics(db_session, min_bars=5)
    assert rep.status == "AVAILABLE"
    assert "NVDA" in rep.annualized_volatility_by_ticker
    assert "NVDA" in rep.max_drawdown_pct_by_ticker
    assert len(rep.highest_correlations) == 1
    assert rep.highest_correlations[0].pearson_r > Decimal("0.9")


@pytest.mark.asyncio
async def test_amfi_mf_auto_repricing(db_session, tmp_path):
    csv_path = tmp_path / "mf.csv"
    csv_path.write_text(
        "Scheme Name,Units,Avg NAV,NAV,Current Value\n"
        "MIRAE_ELSS_DIRECT,1000,40.00,50.00,50000.00\n",
        encoding="utf-8",
    )
    import_indian_holdings(db_session, csv_path, as_of=date(2026, 12, 9))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "meta": {"scheme_name": "Mirae Asset ELSS Tax Saver Direct"},
                "data": [{"date": "13-12-2026", "nav": "62.5000"}],
            },
        )

    amfi = AmfiMfProvider(transport=httpx.MockTransport(handler))
    res = await reprice_indian_mfs_from_amfi(db_session, provider=amfi)
    assert res["updated"] == 1
    assert res["total_value_inr"] == "62500.00"
    h = db_session.query(Holding).filter_by(ticker="MIRAE_ELSS_DIRECT").one()
    assert h.market_value_usd == Decimal("62500.00")
    assert h.unrealised_pnl_usd == Decimal("22500.00")


@pytest.mark.asyncio
async def test_decision_journal_and_behaviour_agent(db_session_factory):
    handlers = build_pro_tools_handlers(db_session_factory)
    upd = SimpleNamespace(
        effective_user=SimpleNamespace(id=111, username="tester"),
        effective_message=SimpleNamespace(
            text="/journal NVDA Long-term AI compute thesis intact",
            reply_text=AsyncMock(),
        ),
    )
    await handlers["journal"](upd, None)
    upd.effective_message.reply_text.assert_awaited_once()

    with db_session_factory() as db:
        res = BehaviourAnalystAgent(db).run(trigger="test")
        assert res.payload["journal_entries"] == 1
        assert any("NVDA" in note for note in res.payload["recent_journal_notes"])


def test_read_only_web_dashboard_and_beat_schedules(db_session):
    assert "intraday-alert-dispatch" in celery_app.conf.beat_schedule
    assert "daily-amfi-mf-reprice" in celery_app.conf.beat_schedule

    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)
        html_resp = client.get("/dashboard")
        assert html_resp.status_code == 200
        assert "Read-Only" in html_resp.text
        assert "Zero Trading Permissions" in html_resp.text

        api_resp = client.get("/api/dashboard/summary")
        assert api_resp.status_code == 200
        data = api_resp.json()
        assert data["trading_enabled"] is False
        assert "multi_asset" in data
        assert "statistical_risk" in data
    finally:
        app.dependency_overrides.clear()
