"""Tests for Tier 2 India-US Tax Filing: FIFO 24m LTCG, LRS/20% TCS, Schedule FA CSV & 5-Tab Dashboard."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.db.base import get_db
from investment_os.engines.tax_filing import (
    add_lrs_remittance,
    build_schedule_fa_export,
    compute_fifo_ltcg_countdown,
    compute_lrs_tcs_summary,
    delete_lrs_remittance,
    render_schedule_fa_csv,
)
from investment_os.ingestion.pipeline import ImportPipeline
from tests.fixtures import get_full_file, get_holdings_file


def test_tier2_fifo_ltcg_lrs_tcs_schedule_fa_and_dashboard(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(get_full_file())
    p.import_file(get_holdings_file())

    # 1. FIFO 24-month LTCG Countdown
    ltcg = compute_fifo_ltcg_countdown(db_session, as_of=date(2026, 12, 19))
    assert ltcg.holding_months_rule == 24
    assert len(ltcg.by_ticker) >= 1
    assert (ltcg.total_ltcg_value_usd + ltcg.total_stcg_value_usd) > 0

    # 2. LRS & 20% TCS Tracker
    e1 = add_lrs_remittance(
        db_session,
        remittance_date=date(2026, 6, 15),
        amount_inr=Decimal(400000),
        fx_rate=Decimal("90.00"),
        note="INDmoney wire 1",
    )
    e2 = add_lrs_remittance(
        db_session,
        remittance_date=date(2026, 11, 10),
        amount_inr=Decimal(250000),
        fx_rate=Decimal("92.00"),
        note="INDmoney wire 2",
    )
    lrs = compute_lrs_tcs_summary(db_session, as_of=date(2026, 12, 19))
    assert lrs["financial_year"] == "FY2026-27"
    assert lrs["fy_remitted_inr"] == 650000.0
    assert lrs["headroom_before_tcs_inr"] == 350000.0
    assert lrs["tcs_triggered"] is False
    assert e1.id != e2.id

    # 3. Schedule FA Calendar-Year Working Paper & CSV
    fa = build_schedule_fa_export(db_session, calendar_year=2026)
    assert fa["calendar_year"] == 2026
    assert fa["count"] >= 1
    csv_text = render_schedule_fa_csv(fa)
    assert "country_code,ticker,entity_name" in csv_text
    assert "AAPL" in csv_text

    # 4. API endpoints & 5-Tab Dashboard
    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)
        r_tf = client.get("/api/viz/tax-filing?year=2026")
        assert r_tf.status_code == 200
        body = r_tf.json()
        assert body["lrs_tcs"]["fy_remitted_inr"] == 650000.0
        assert body["schedule_fa"]["calendar_year"] == 2026

        r_csv = client.get("/api/viz/export/schedule-fa.csv?year=2026")
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "schedule_fa_CY2026.csv" in r_csv.headers["content-disposition"]

        r_post = client.post(
            "/api/viz/lrs",
            json={
                "remittance_date": "2026-12-19",
                "amount_inr": 100000,
                "fx_rate": 92.3,
                "tcs_paid_inr": 0,
                "note": "Dashboard test",
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["summary"]["fy_remitted_inr"] == 750000.0

        r_dash = client.get("/dashboard")
        assert r_dash.status_code == 200
        assert "Holdings &amp; SIPs" in r_dash.text
        assert "Risk &amp; Research" in r_dash.text
        assert "FIFO 24-Month LTCG Holding-Period Countdown" in r_dash.text
        assert "LRS Remittance &amp; 20% TCS Tracker" in r_dash.text
        assert "Download CA Schedule FA CSV" in r_dash.text
    finally:
        app.dependency_overrides.clear()

    assert delete_lrs_remittance(db_session, e1.id) is True
