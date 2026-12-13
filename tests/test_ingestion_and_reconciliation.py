"""Phase 2 tests against real INDmoney .xlsx exports, CSV, dedup, and reconciliation."""

from decimal import Decimal
from pathlib import Path

from investment_os.db.models import (
    AssetClass,
    CorporateAction,
    CorporateActionStatus,
    DataIssue,
    PortfolioSnapshot,
    SecurityMaster,
    Transaction,
)
from investment_os.engines.portfolio import compute_provisional_xirr, reconcile_latest_snapshot
from investment_os.ingestion.indmoney_parser import parse_indmoney_file
from investment_os.ingestion.pipeline import ImportPipeline

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_2027 = IMPORTS_DIR / "4559536_ALL_2027_v13.xlsx"
FILE_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def test_parse_2027_export_flags_3_cent_commission_discrepancy():
    report = parse_indmoney_file(FILE_2027)
    assert report.report_type == "trades_report"
    assert len(report.rows) == 91
    assert report.declared_trade_count == 91
    assert abs(report.computed_buy_total_usd - Decimal("2308.84499")) < Decimal("0.01")
    assert report.computed_sell_total_usd == Decimal(0)

    comm_issues = [f for f in report.findings if f.issue_code == "COMMISSION_MISMATCH"]
    assert len(comm_issues) == 1
    assert comm_issues[0].details["diff_usd"] == "0.03"


def test_parse_full_history_and_holdings_real_files():
    full = parse_indmoney_file(FILE_FULL)
    assert full.report_type == "trades_report"
    assert len(full.rows) == 380
    assert full.declared_trade_count == 380
    assert abs(full.computed_buy_total_usd - Decimal("14865.58")) < Decimal("0.01")
    assert abs(full.computed_sell_total_usd - Decimal("5829.03")) < Decimal("0.01")

    holdings = parse_indmoney_file(FILE_HOLDINGS)
    assert holdings.report_type == "holdings_report"
    assert len(holdings.rows) == 12
    assert holdings.account_ref_masked is not None
    assert holdings.account_ref_masked.startswith("*****")
    assert len(holdings.account_ref_masked) == 9

    usd_row = next(r for r in holdings.rows if r.symbol == "USD")
    assert "ProShares Ultra Semiconductors" in usd_row.name


def test_cross_file_dedup_and_idempotent_reimport(db_session, tmp_path):
    pipeline = ImportPipeline(db=db_session, archive_dir=tmp_path / "archive")

    r_full = pipeline.import_file(FILE_FULL)
    assert r_full.rows_inserted == 380
    assert r_full.rows_skipped_duplicate == 0

    # Re-importing the exact same file is skipped cleanly
    r_dup = pipeline.import_file(FILE_FULL)
    assert r_dup.status == "skipped_duplicate"
    assert r_dup.rows_inserted == 0

    # Importing the overlapping 2027 subset inserts 0 duplicate transactions,
    # while STILL persisting the $0.03 commission discrepancy issue for review!
    r_sub = pipeline.import_file(FILE_2027)
    assert r_sub.rows_total == 91
    assert r_sub.rows_inserted == 0
    assert r_sub.rows_skipped_duplicate == 91
    assert db_session.query(Transaction).count() == 380

    comm_issues = (
        db_session.query(DataIssue).filter_by(issue_code="COMMISSION_MISMATCH").all()
    )
    assert len(comm_issues) == 1


def test_no_snapshot_never_invents_live_holdings(db_session, tmp_path):
    pipeline = ImportPipeline(db=db_session, archive_dir=tmp_path / "archive")
    pipeline.import_file(FILE_2027)

    summary = reconcile_latest_snapshot(db_session)
    assert summary.snapshot_available is False
    assert summary.total_market_value_usd is None
    assert summary.xirr_status == "UNAVAILABLE"
    assert all(r.status == "NO_SNAPSHOT" for r in summary.reconciliation)
    assert all(r.snapshot_qty is None for r in summary.reconciliation)


def test_reconciliation_with_holdings_flags_splits_without_applying(db_session, tmp_path):
    pipeline = ImportPipeline(db=db_session, archive_dir=tmp_path / "archive")
    pipeline.import_file(FILE_FULL)
    r_h = pipeline.import_file(FILE_HOLDINGS)
    assert r_h.rows_inserted == 12
    assert db_session.query(PortfolioSnapshot).count() == 1

    # Unseen ETFs/stocks must NOT be auto-promoted to Phase 1
    for t in ("COPX", "VZLA", "TQQQ", "SGOL", "USD"):
        sec = db_session.get(SecurityMaster, t)
        assert sec is not None
        assert sec.in_phase1_universe is False

    copx = db_session.get(SecurityMaster, "COPX")
    assert copx is not None
    assert copx.asset_class == AssetClass.ETF

    summary = reconcile_latest_snapshot(db_session, persist_findings=True)
    assert summary.snapshot_available is True
    assert summary.positions_count == 12
    assert summary.xirr_status == "UNAVAILABLE"

    by_ticker = {r.ticker: r for r in summary.reconciliation}
    # Cleanly matched tickers
    for matched in ("AAPL", "AMZN", "COPX", "GOOG", "GRAB", "MSFT", "SGOL", "VZLA"):
        assert by_ticker[matched].status == "MATCHED"
    # Closed historical tickers
    for closed in ("IYW", "PATH", "PG", "SOXL", "TMC", "XLF"):
        assert by_ticker[closed].status == "CLOSED"
    # Split-affected tickers MUST be flagged as MISMATCH (never silently adjusted)
    for split_ticker in ("GSAT", "NVDA", "TQQQ", "USD"):
        assert by_ticker[split_ticker].status == "MISMATCH"

    proposed = (
        db_session.query(CorporateAction)
        .filter_by(status=CorporateActionStatus.PROPOSED)
        .all()
    )
    assert len(proposed) > 0
    assert db_session.query(CorporateAction).filter_by(status=CorporateActionStatus.CONFIRMED).count() == 0

    xirr = compute_provisional_xirr(db_session)
    assert xirr.status == "PROVISIONAL"
    assert xirr.xirr_pct is not None
    assert xirr.cash_flows_count == 381


def test_csv_trade_import(db_session, tmp_path):
    csv_path = tmp_path / "sample_trades.csv"
    csv_path.write_text(
        "Total Trades,1\n"
        "Total Buy Amount ($),100.00\n"
        "Total Sell Amount ($),0\n"
        "Total Commission ($),0.10\n"
        "Trade Date,Ticker,Side,Quantity,($) Price,($) Amount,($) Commission,Status,Broker\n"
        "2026-12-01,NVDA,Buy,1.0,100.0,100.0,0.10,FILLED,INDMONEY GLOBAL\n",
        encoding="utf-8",
    )
    pipeline = ImportPipeline(db=db_session, archive_dir=tmp_path / "archive")
    res = pipeline.import_file(csv_path)
    assert res.rows_inserted == 1
    assert res.status == "completed"
