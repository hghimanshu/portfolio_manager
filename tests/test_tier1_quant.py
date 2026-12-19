"""Tests for Tier 1 Quant Upgrades: OHLCV Backfill, Benchmark PME, 12m SIP Rebalancer, & /api/viz/quant."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.db.base import get_db
from investment_os.db.models import MarketPrice
from investment_os.engines.benchmark import compute_benchmark_pme
from investment_os.engines.rebalancer import compute_sip_drift_and_rebalance
from investment_os.engines.sip_schedule import import_sip_schedule_csv
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.providers.market.ohlcv import backfill_historical_ohlcv, parse_stooq_csv
from tests.fixtures import get_full_file, get_holdings_file

SAMPLE_STOOQ_CSV = """Date,Open,High,Low,Close,Volume
2025-01-02,500.0,505.0,498.0,502.5,1000000
2025-06-02,540.0,545.0,538.0,542.0,1200000
2026-01-02,580.0,585.0,578.0,582.0,1100000
2026-06-01,610.0,615.0,608.0,612.0,1300000
2026-12-10,640.0,645.0,638.0,642.0,1400000
2026-12-15,650.0,655.0,648.0,652.0,1500000
"""


def test_parse_stooq_csv():
    bars = parse_stooq_csv("VOO", SAMPLE_STOOQ_CSV, since_date=date(2025, 6, 1))
    assert len(bars) == 5
    assert bars[0]["ticker"] == "VOO"
    assert bars[0]["close"] == Decimal("542.0")


@pytest.mark.asyncio
async def test_ohlcv_backfill_pme_rebalancer_and_quant_api(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(get_full_file())
    p.import_file(get_holdings_file())

    import_sip_schedule_csv(
        db_session,
        """ticker,company_name,amount,currency,frequency,next_installment_date,asset_class
SGOL,abrdn Physical Gold ETF,4000,INR,weekly,2026-12-22,etf
AAPL,Apple,3000,INR,monthly,2027-01-07,us_stock
NVDA,Nvidia,2000,INR,monthly,2026-12-25,us_stock
""",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SAMPLE_STOOQ_CSV)

    transport = httpx.MockTransport(handler)
    bf = await backfill_historical_ohlcv(db_session, since_date=date(2025, 1, 1), transport=transport)
    assert bf["bars_inserted"] > 0
    assert "VOO" in bf["tickers_backfilled"]
    assert db_session.query(MarketPrice).filter_by(ticker="VOO", source_name="stooq_eod").count() == 6

    # Benchmark PME vs VOO & QQQ
    pme = compute_benchmark_pme(db_session)
    assert pme.actual_us_value_usd > 0
    assert len(pme.comparisons) == 2
    assert pme.comparisons[0].status == "AVAILABLE"
    assert pme.comparisons[0].trades_replayed > 0

    # 12-month SIP Drift & Tax-Free Rebalancer
    reb = compute_sip_drift_and_rebalance(db_session)
    assert reb.total_monthly_sip_inr > 0
    assert reb.projected_12m_net_worth_inr > reb.current_net_worth_inr
    assert len(reb.rows) == 4
    assert len(reb.summary_advice) >= 1

    # /api/viz/quant + /dashboard cards
    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)
        r_q = client.get("/api/viz/quant")
        assert r_q.status_code == 200
        body = r_q.json()
        assert body["benchmark_pme"]["comparisons"][0]["ticker"] == "VOO"
        assert len(body["sip_rebalance"]["rows"]) == 4

        r_dash = client.get("/dashboard")
        assert r_dash.status_code == 200
        assert "Benchmark Alpha (Public Market Equivalent" in r_dash.text
        assert "12-Month SIP Drift" in r_dash.text
        assert "/api/viz/quant" in r_dash.text
    finally:
        app.dependency_overrides.clear()
