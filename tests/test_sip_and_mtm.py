"""Tests for Recurring SIP Schedule & Live Mark-to-Market (MTM) Valuation Engine."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.db.base import get_db
from investment_os.db.models import FxRate, MarketPrice, SecurityMaster
from investment_os.engines.sip_schedule import (
    SipRule,
    compute_live_mtm_overlay,
    count_sip_runs_between,
    import_sip_schedule_csv,
    list_sip_rules,
    remove_sip_rule,
)
from investment_os.ingestion.pipeline import ImportPipeline
from tests.fixtures import get_full_file, get_holdings_file

SAMPLE_SIP_CSV = """ticker,company_name,amount,currency,frequency,next_installment_date,asset_class
COPX,Global X - Copper Miners ETF,2000,INR,weekly,2026-12-20,etf
ARKK,ARK Innovation ETF,3000,INR,weekly,2026-12-20,etf
SNDK,Sandisk Corp,3000,INR,weekly,2026-12-20,us_stock
SGOL,abrdn Physical Gold Shares ETF,4000,INR,weekly,2026-12-22,etf
AMZN,Amazon,2000,INR,monthly,2027-01-13,us_stock
GSAT,Globalstar,2000,INR,monthly,2027-01-06,us_stock
GRAB,Grab,1000,INR,monthly,2027-01-06,us_stock
GOOG,Alphabet Class C,2000,INR,monthly,2027-01-16,us_stock
MSFT,Microsoft,2000,INR,monthly,2026-12-27,us_stock
NVDA,Nvidia,2000,INR,monthly,2026-12-25,us_stock
AAPL,Apple,3000,INR,monthly,2027-01-07,us_stock
"""


def test_count_sip_runs_between_weekly_and_monthly():
    # Weekly SIP anchored to 2026-12-20 -> previous run was 2026-12-13 (not strictly after 12-13)
    weekly_sun = SipRule(
        id="w1",
        ticker="COPX",
        company_name="Copper ETF",
        amount=Decimal(2000),
        currency="INR",
        frequency="weekly",
        next_installment_date=date(2026, 12, 20),
        created_at="2026-12-19T00:00:00Z",
    )
    assert count_sip_runs_between(weekly_sun, date(2026, 12, 13), date(2026, 12, 19)) == []
    assert count_sip_runs_between(weekly_sun, date(2026, 12, 13), date(2026, 12, 20)) == [date(2026, 12, 20)]

    # Weekly SIP anchored to Tue 2026-12-22 -> previous run was Tue 2026-12-15 (strictly after 12-13!)
    weekly_tue = SipRule(
        id="w2",
        ticker="SGOL",
        company_name="Gold ETF",
        amount=Decimal(4000),
        currency="INR",
        frequency="weekly",
        next_installment_date=date(2026, 12, 22),
        created_at="2026-12-19T00:00:00Z",
    )
    assert count_sip_runs_between(weekly_tue, date(2026, 12, 13), date(2026, 12, 19)) == [date(2026, 12, 15)]

    # Monthly SIP anchored to 2027-01-16 -> previous run was 2026-12-16 (strictly after 12-13!)
    monthly_goog = SipRule(
        id="m1",
        ticker="GOOG",
        company_name="Alphabet",
        amount=Decimal(2000),
        currency="INR",
        frequency="monthly",
        next_installment_date=date(2027, 1, 16),
        created_at="2026-12-19T00:00:00Z",
    )
    assert count_sip_runs_between(monthly_goog, date(2026, 12, 13), date(2026, 12, 19)) == [date(2026, 12, 16)]


def test_sip_csv_import_live_mtm_and_api(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(get_full_file())
    p.import_file(get_holdings_file())

    res = import_sip_schedule_csv(db_session, SAMPLE_SIP_CSV)
    assert res["imported_count"] == 11
    assert len(list_sip_rules(db_session, active_only=True)) == 11
    # ARKK and SNDK auto-registered in SecurityMaster for Finnhub quote sync
    assert db_session.query(SecurityMaster).filter_by(ticker="ARKK").first() is not None
    assert db_session.query(SecurityMaster).filter_by(ticker="SNDK").first() is not None

    # Seed FX and a live quote for AAPL & SNDK
    db_session.add(
        FxRate(
            pair="USD/INR",
            rate_date=date(2026, 12, 19),
            rate=Decimal("90.00"),
            rate_type="spot",
            source_name="frankfurter",
            source_url="https://api.frankfurter.app/latest",
        )
    )
    db_session.add(
        MarketPrice(
            ticker="AAPL",
            price_timestamp=datetime(2026, 12, 19, 15, 0, tzinfo=UTC),
            close=Decimal("260.00"),
            currency="USD",
            source_name="finnhub",
            source_url="https://finnhub.io/api/v1/quote?symbol=AAPL",
        )
    )
    db_session.add(
        MarketPrice(
            ticker="SNDK",
            price_timestamp=datetime(2026, 12, 19, 15, 0, tzinfo=UTC),
            close=Decimal("45.00"),
            currency="USD",
            source_name="finnhub",
            source_url="https://finnhub.io/api/v1/quote?symbol=SNDK",
        )
    )
    db_session.commit()

    mtm = compute_live_mtm_overlay(db_session, as_of=date(2026, 12, 20))
    assert mtm["sip_summary"]["active_count"] == 11
    assert mtm["sip_summary"]["weekly_total_inr"] == 12000.0
    assert mtm["sip_summary"]["monthly_only_total_inr"] == 14000.0
    assert mtm["per_ticker"]["AAPL"]["live_price"] == 260.0
    # ARKK & SNDK appear as new SIP holdings with 1 run on 2026-12-20
    new_tickers = {x["ticker"] for x in mtm["new_sip_holdings"]}
    assert {"ARKK", "SNDK"}.issubset(new_tickers)

    # Test /api/viz/sips and /dashboard rendering
    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)
        r_sips = client.get("/api/viz/sips")
        assert r_sips.status_code == 200
        assert r_sips.json()["sip_summary"]["active_count"] == 11

        r_dash = client.get("/dashboard")
        assert r_dash.status_code == 200
        assert "Active Recurring SIP Schedule" in r_dash.text
        assert "Live MTM + SIP Est." in r_dash.text
    finally:
        app.dependency_overrides.clear()

    assert remove_sip_rule(db_session, "GRAB") is True
    assert len(list_sip_rules(db_session)) == 10
