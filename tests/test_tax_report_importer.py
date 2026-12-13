"""Tests for INDmoney US Stocks Tax Report parser, importer & Telegram upload routing."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from investment_os.db.models import DataImport, FxRate, Transaction, TxnType
from investment_os.ingestion.tax_report_parser import (
    import_indmoney_tax_report,
    parse_indmoney_tax_report,
)


def _create_sample_tax_workbook(path: Path) -> Path:
    """Create a realistic multi-sheet INDmoney US Tax Report .xlsx with dummy PII."""
    wb = openpyxl.Workbook()

    # Sheet 1: US Stocks Summary + Dividends
    ws1 = wb.active
    ws1.title = "US Stocks Summary"
    ws1.append(["Client Name:", "TEST INVESTOR"])
    ws1.append(["Client PAN:", "ABCDE1234F"])
    ws1.append(["Tax Year:", "2026-27"])
    ws1.append([])
    ws1.append(["US Stocks Summary"])
    ws1.append(["Particulars", "Details", "Amount (INR)"])
    ws1.append(["Capital Gain", "", 0])
    ws1.append(["- Short-term", 0])
    ws1.append(["- Long-term", 0])
    ws1.append(["Other Income", "", "223.48"])
    ws1.append(["- Dividend Income", "223.48"])
    ws1.append(["- Interest Income", 0])
    ws1.append(["Total", "", "223.48"])
    ws1.append([])
    ws1.append(["Quarterly Break - Up"])
    ws1.append(["Particulars", "1-Apr to 15-Jun", "16-Jun to 15-Sep", "16-Sep to 15-Dec", "16-Dec to 15-Mar", "16-Mar to 31-Mar"])
    ws1.append(["- Dividend Income", "223.48", 0, 0, 0, 0])
    ws1.append([])
    ws1.append(["Dividend (Categorised as Income from Other Sources)"])
    ws1.append(["Name of the company", "Date Received", "Exchange Rates (SBI TT Buying Rates)", "Amount", "", "Tax deducted", "", "Broker Name"])
    ws1.append(["", "", "", "US$", "INR", "US$", "INR"])
    ws1.append(["APPLE INC.", "2026-05-14", "94.8", "1.13", "107.12", "0.28", "26.54", "Alpaca"])
    ws1.append(["MICROSOFT CORPORATION", "2026-06-11", "94.6", "1.23", "116.36", "0.30", "28.38", "Alpaca"])
    ws1.append(["Total", "", "", "2.36", "223.48", "0.58", "54.92"])

    # Sheet 2: Schedule FSI
    ws2 = wb.create_sheet("Schedule FSI")
    ws2.append(["Schedule FSI (Foreign Sourced Income)"])
    ws2.append(["1", "002\nUnited States of America", "Passport", "iv", "Other Sources", "223", "55", "*", "Lower of (c) or (d)", "10, 25"])

    # Sheet 3: Schedule TR
    ws3 = wb.create_sheet("Schedule TR")
    ws3.append(["Schedule TR"])
    ws3.append(["002\n United States of America", "Passport", "55", "From FSI", "90", "From FSI", "0", "No"])

    # Sheet 4: Schedule FA
    ws4 = wb.create_sheet("Schedule FA")
    ws4.append(["Report as on Date:", "31st December, 2026"])
    ws4.append(["Schedule FA (Foreign Assets)"])
    ws4.append(["A2. Details of Foreign Custodial Accounts held during CY 2026."])
    ws4.append(["Country Name", "Country Code", "Name of financial institution", "Address", "ZIP", "Account Number", "Status", "Account Opening date", "Peak Balance", "Closing Balance"])
    ws4.append(["United States of America", "002", "Alpaca Securities LLC", "San Mateo, CA", "94401", "9990001234", "Beneficial owner", "2026-05-08", "39837", "529"])
    ws4.append(["A3. Details of Foreign Equity and Debt Interest held during CY 2026."])
    ws4.append(["Country Name", "Country Code", "Name of the entity", "Address", "ZIP", "Nature", "Date of acquiring", "Initial", "Peak", "Closing", "Credited", "Proceeds", "Broker"])
    ws4.append(["United States of America", "002", "Apple Inc.", "Cupertino, CA", "95014", "Company", "2024-01-08", "2891", "6491", "0", "19", "0", "Alpaca"])
    ws4.append(["United States of America", "002", "Microsoft Corporation", "Redmond, WA", "98052", "Company", "2024-01-29", "1915", "2989", "0", "19", "0", "Alpaca"])

    # Sheet 5: Form 67
    ws5 = wb.create_sheet("Form 67")
    ws5.append(["Form 67"])
    ws5.append(["1", "USA", "Dividend", "223", "55", "24.66%"])

    wb.save(path)
    wb.close()
    return path


def test_parse_and_import_indmoney_tax_report_xlsx(db_session, tmp_path: Path):
    xlsx_path = _create_sample_tax_workbook(tmp_path / "indmoney_us_tax_2026_27.xlsx")
    parsed = parse_indmoney_tax_report(xlsx_path)

    assert parsed.tax_year == "FY2026-27"
    assert len(parsed.dividends) == 2
    assert parsed.dividend_total_usd == Decimal("2.36")
    assert parsed.dividend_total_inr == Decimal("223.48")
    assert parsed.us_tax_withheld_usd == Decimal("0.58")
    assert parsed.us_tax_withheld_inr == Decimal("54.92")
    assert parsed.schedule_fsi_income_inr == Decimal(223)
    assert parsed.schedule_tr_tax_paid_inr == Decimal(55)
    assert parsed.form_67_effective_rate == "24.66%"
    assert parsed.fa_a3_lot_count == 2
    assert len(parsed.fa_a2_accounts) == 1
    assert parsed.fa_a2_accounts[0]["account_masked"] == "*****1234"
    assert "9990001234" not in str(parsed.model_dump())
    assert "ABCDE1234F" not in str(parsed.model_dump())

    res = import_indmoney_tax_report(db_session, xlsx_path, archive_dir=tmp_path / "archive", actor="test")
    assert res.status == "completed"
    assert res.dividends_inserted == 2
    assert res.sbi_ttbr_rates_inserted == 2

    # Check DB transactions & SBI TTBR rates
    divs = db_session.query(Transaction).filter_by(txn_type=TxnType.DIVIDEND).all()
    assert len(divs) == 2
    assert {d.ticker for d in divs} == {"AAPL", "MSFT"}

    ttbr = db_session.query(FxRate).filter_by(rate_type="sbi_ttbr").all()
    assert len(ttbr) == 2

    # Privacy check in persisted DataImport JSON
    imp = db_session.query(DataImport).filter_by(file_type="indmoney_tax_report").first()
    assert imp is not None
    assert "ABCDE1234F" not in str(imp.reconciliation_summary)
    assert "9990001234" not in str(imp.reconciliation_summary)

    # Idempotency check on re-import
    res2 = import_indmoney_tax_report(db_session, xlsx_path, archive_dir=tmp_path / "archive", actor="test")
    assert res2.status == "skipped_duplicate"
    assert db_session.query(Transaction).filter_by(txn_type=TxnType.DIVIDEND).count() == 2


def test_parse_unrecognized_csv_raises(tmp_path: Path):
    bad = tmp_path / "random.csv"
    bad.write_text("col1,col2\nhello,world\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Could not detect INDmoney US Tax Report"):
        parse_indmoney_tax_report(bad)
