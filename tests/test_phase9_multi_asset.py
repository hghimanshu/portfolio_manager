"""Phase 9 tests: Indian Equities, Indian Mutual Funds, Gold/ETFs & Multi-Asset INR net worth."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from investment_os.bot.handlers.phase9 import build_phase9_handlers
from investment_os.db.models import AssetClass, FxRate, SecurityMaster
from investment_os.engines.multi_asset import enable_phase_9, evaluate_multi_asset_allocation
from investment_os.ingestion.indian_parser import import_indian_holdings
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.providers.india.amfi import AmfiMfProvider

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def test_indian_equity_and_mf_import_and_multi_asset_inr(db_session, tmp_path):
    enable_phase_9(db_session)

    # Seed FX rate
    db_session.add(
        FxRate(
            pair="USD/INR",
            rate_date=date(2026, 12, 11),
            rate=Decimal("92.42"),
            rate_type="spot",
            source_name="frankfurter_ecb",
            source_url="https://api.frankfurter.dev/v1/latest",
        )
    )
    db_session.commit()

    # Import real US holdings snapshot
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    # Import Indian Equity CSV (Zerodha style)
    in_eq = tmp_path / "zerodha_holdings.csv"
    in_eq.write_text(
        "Instrument,Qty.,Avg. cost,LTP,Cur. val,P&L\n"
        "HDFCBANK,100,1500.00,1750.00,175000.00,25000.00\n"
        "GOLDBEES,500,55.00,65.00,32500.00,5000.00\n",
        encoding="utf-8",
    )
    res_eq = import_indian_holdings(db_session, in_eq)
    assert res_eq["status"] == "completed"
    assert res_eq["positions"] == 2
    assert db_session.get(SecurityMaster, "HDFCBANK").asset_class == AssetClass.IN_EQUITY
    assert db_session.get(SecurityMaster, "GOLDBEES").asset_class == AssetClass.COMMODITY

    # Duplicate Indian import is skipped cleanly
    res_dup = import_indian_holdings(db_session, in_eq)
    assert res_dup["status"] == "skipped_duplicate"

    # Import Indian Mutual Fund CSV
    in_mf = tmp_path / "mf_holdings.csv"
    in_mf.write_text(
        "Scheme Name,Units,Avg NAV,NAV,Current Value\n"
        "PARAG_PARIKH_FLEXI,1000,70.00,85.00,85000.00\n",
        encoding="utf-8",
    )
    res_mf = import_indian_holdings(db_session, in_mf)
    assert res_mf["positions"] == 1

    # Combine US + Indian holdings in unified INR allocation
    summary = evaluate_multi_asset_allocation(db_session)
    assert summary.phase_9_enabled is True
    assert summary.total_net_worth_inr > Decimal(1000000)
    assert summary.usd_exposure_pct > Decimal(0)
    assert summary.inr_exposure_pct > Decimal(0)
    assert abs((summary.usd_exposure_pct + summary.inr_exposure_pct) - Decimal(100)) <= Decimal("0.2")
    classes = {b.asset_class for b in summary.buckets}
    assert "us_equity" in classes
    assert "commodity" in classes


@pytest.mark.asyncio
async def test_phase9_telegram_assets_command(db_session_factory, tmp_path):
    with db_session_factory() as db:
        ImportPipeline(db, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    handlers = build_phase9_handlers(db_session_factory)
    assert set(handlers.keys()) == {"assets", "discover_india", "discover_etfs", "discover_bonds"}

    upd = SimpleNamespace(
        effective_user=SimpleNamespace(id=111, username="tester"),
        effective_message=SimpleNamespace(text="/assets", reply_text=AsyncMock()),
    )
    await handlers["assets"](upd, None)
    upd.effective_message.reply_text.assert_awaited_once()
    text = upd.effective_message.reply_text.call_args[0][0]
    assert "Multi-Asset Net Worth (Phase 9)" in text
    assert "Currency Split" in text


@pytest.mark.asyncio
async def test_amfi_mf_provider_nav_and_cagr():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "meta": {"scheme_name": "Parag Parikh Flexi Cap Fund - Direct Plan - Growth"},
                "data": [
                    {"date": "11-12-2026", "nav": "100.0000"},
                    {"date": "11-12-2025", "nav": "80.0000"},
                    {"date": "11-12-2023", "nav": "50.0000"},
                ],
            },
        )

    snap = await AmfiMfProvider(transport=httpx.MockTransport(handler)).get_scheme_snapshot(
        "122639", category="Flexi-Cap Core"
    )
    assert snap.nav_inr == Decimal("100.0000")
    assert snap.cagr_1y_pct == Decimal("25.02")
    assert snap.cagr_3y_pct is not None and snap.cagr_3y_pct > Decimal(25)
    assert snap.source_url.startswith("https://api.mfapi.in/mf/")
