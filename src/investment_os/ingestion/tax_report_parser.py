"""Parser & idempotent importer for INDmoney US Stocks Tax Reports (.xlsx / .csv).

Extracts:
- US Stocks Summary (Capital Gains ST/LT, Dividend Income INR, Interest Income INR)
- Quarterly Advance-Tax Break-Up
- Individual Dividend rows with SBI TT Buying Rates & US withholding tax (persisted as
  TxnType.DIVIDEND transactions + FxRate(rate_type='sbi_ttbr') rows)
- Schedule FSI, Schedule TR, Form 67 totals
- Schedule FA A2 (custodial account peak/closing INR — account number masked, PAN never stored)
- Schedule FA A3 (foreign equity/debt lot counts & totals)

Strictly uses Decimal arithmetic (never float) and preserves raw imports with SHA-256.
"""

from __future__ import annotations

import csv
import hashlib
import re
import shutil
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import openpyxl
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    AuditLog,
    DataImport,
    EpistemicType,
    FxRate,
    SecurityMaster,
    Transaction,
    TxnType,
)

# Known INDmoney tax report company names -> canonical US ticker
_COMPANY_TO_TICKER: dict[str, str] = {
    "nvidia corporation": "NVDA",
    "apple inc.": "AAPL",
    "apple inc": "AAPL",
    "microsoft corporation": "MSFT",
    "alphabet inc. class c": "GOOG",
    "alphabet inc class c": "GOOG",
    "alphabet inc. class a": "GOOGL",
    "amazon.com inc.": "AMZN",
    "amazon.com, inc.": "AMZN",
    "globalstar inc.": "GSAT",
    "grab holdings limited class a": "GRAB",
    "proshares ultrapro qqq": "TQQQ",
    "proshares ultra semiconductors": "USD",
    "global x copper miners etf (new)": "COPX",
    "global x copper miners etf": "COPX",
    "abrdn physical gold shares etf": "SGOL",
    "vizsla silver corp.": "VZLA",
}


class ParsedDividendRow(BaseModel):
    company_name: str
    date_received: date
    sbi_ttbr_rate: Decimal
    amount_usd: Decimal
    amount_inr: Decimal
    tax_deducted_usd: Decimal
    tax_deducted_inr: Decimal
    broker_name: str = "Alpaca"


class ParsedTaxReport(BaseModel):
    tax_year: str
    report_as_on: str | None = None
    capital_gain_st_inr: Decimal = Decimal(0)
    capital_gain_lt_inr: Decimal = Decimal(0)
    dividend_income_inr: Decimal = Decimal(0)
    interest_income_inr: Decimal = Decimal(0)
    total_income_inr: Decimal = Decimal(0)
    quarterly_dividends_inr: dict[str, Decimal] = Field(default_factory=dict)
    dividends: list[ParsedDividendRow] = Field(default_factory=list)
    dividend_total_usd: Decimal = Decimal(0)
    dividend_total_inr: Decimal = Decimal(0)
    us_tax_withheld_usd: Decimal = Decimal(0)
    us_tax_withheld_inr: Decimal = Decimal(0)
    schedule_fsi_income_inr: Decimal | None = None
    schedule_fsi_tax_paid_inr: Decimal | None = None
    schedule_tr_tax_paid_inr: Decimal | None = None
    form_67_dividend_inr: Decimal | None = None
    form_67_tax_paid_inr: Decimal | None = None
    form_67_effective_rate: str | None = None
    fa_a2_accounts: list[dict[str, Any]] = Field(default_factory=list)
    fa_a3_lot_count: int = 0
    fa_a3_distinct_entities: list[str] = Field(default_factory=list)
    fa_a3_total_sale_proceeds_inr: Decimal = Decimal(0)
    discrepancies: list[str] = Field(default_factory=list)


class TaxReportImportResult(BaseModel):
    filename: str
    status: str
    tax_year: str
    dividends_inserted: int = 0
    dividends_skipped_duplicate: int = 0
    sbi_ttbr_rates_inserted: int = 0
    dividend_total_usd: Decimal = Decimal(0)
    dividend_total_inr: Decimal = Decimal(0)
    us_tax_withheld_usd: Decimal = Decimal(0)
    us_tax_withheld_inr: Decimal = Decimal(0)
    capital_gain_st_inr: Decimal = Decimal(0)
    capital_gain_lt_inr: Decimal = Decimal(0)
    fa_a2_count: int = 0
    fa_a3_lot_count: int = 0
    discrepancies: list[str] = Field(default_factory=list)


def _cell(row: tuple[Any, ...], idx: int) -> str:
    if idx < 0 or idx >= len(row) or row[idx] is None:
        return ""
    return str(row[idx]).strip()


def _dec(val: Any) -> Decimal | None:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("₹", "").replace("$", "").strip()
    if not s or s in ("-", "—", "N/A", "n/a", "*", "#"):
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _parse_date(val: Any) -> date | None:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val or "").strip()
    if not s or s == "-":
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _mask_account(acct: str) -> str:
    clean = re.sub(r"\s+", "", acct)
    if len(clean) <= 4:
        return "****"
    return f"*****{clean[-4:]}"


def _read_all_rows(path: Path) -> list[tuple[Any, ...]]:
    """Read all rows across all sheets (.xlsx) or single file (.csv)."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return [tuple(r) for r in csv.reader(f)]
    if suffix == ".xlsx":
        wb = openpyxl.load_workbook(path, data_only=True)
        try:
            all_rows: list[tuple[Any, ...]] = []
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    all_rows.append(tuple(row))
            return all_rows
        finally:
            wb.close()
    raise ValueError(f"Unsupported file type: {suffix}")


def parse_indmoney_tax_report(path: Path) -> ParsedTaxReport:
    """Parse an INDmoney US Stocks Tax Report (.xlsx or .csv)."""
    rows = _read_all_rows(path)

    # Detect tax report markers across rows
    joined_sample = "\n".join(
        " ".join(str(c).strip().lower() for c in r[:4] if c is not None)
        for r in rows
    )
    markers = (
        "us stocks summary",
        "dividend (categorised as income from other sources)",
        "schedule fsi",
        "schedule fa",
        "form 67",
    )
    if not any(m in joined_sample for m in markers):
        raise ValueError("Could not detect INDmoney US Tax Report sections.")

    tax_year = "UNKNOWN"
    report_as_on: str | None = None
    cap_st = Decimal(0)
    cap_lt = Decimal(0)
    div_summary_inr = Decimal(0)
    int_summary_inr = Decimal(0)
    total_summary_inr = Decimal(0)
    quarterly_div: dict[str, Decimal] = {}
    dividends: list[ParsedDividendRow] = []

    fsi_income: Decimal | None = None
    fsi_tax: Decimal | None = None
    tr_tax: Decimal | None = None
    f67_div: Decimal | None = None
    f67_tax: Decimal | None = None
    f67_rate: str | None = None

    fa_a2: list[dict[str, Any]] = []
    fa_a3_entities: set[str] = set()
    fa_a3_count = 0
    fa_a3_proceeds = Decimal(0)

    section = ""
    quarter_headers: list[str] = []

    for row in rows:
        c0 = _cell(row, 0)
        c1 = _cell(row, 1)
        c0_low = c0.lower()

        # Metadata (skip PAN completely for privacy)
        if c0_low == "tax year:" and c1:
            tax_year = c1 if c1.upper().startswith("FY") else f"FY{c1}"
            continue
        if c0_low == "report as on date:" and c1:
            report_as_on = c1
            continue

        # Section transitions
        if c0_low == "us stocks summary":
            section = "summary"
            continue
        if c0_low.startswith("quarterly break"):
            section = "quarterly"
            quarter_headers = []
            continue
        if c0_low.startswith("dividend (categorised as income"):
            section = "dividends"
            continue
        if c0_low.startswith("interest (categorised as income"):
            section = "interest"
            continue
        if c0_low.startswith("schedule fsi"):
            section = "fsi"
            continue
        if c0_low == "schedule tr":
            section = "tr"
            continue
        if c0_low.startswith("a2. details of foreign custodial"):
            section = "fa_a2"
            continue
        if c0_low.startswith("a3. details of foreign equity"):
            section = "fa_a3"
            continue
        if c0_low == "form 67":
            section = "form67"
            continue
        if c0_low.startswith(("disclaimer", "notes:")):
            section = "disclaimer"
            continue

        # Parse active section
        if section == "summary":
            if c0_low == "- short-term":
                cap_st = _dec(c1) or Decimal(0)
            elif c0_low == "- long-term":
                cap_lt = _dec(c1) or Decimal(0)
            elif c0_low == "- dividend income":
                div_summary_inr = _dec(c1) or Decimal(0)
            elif c0_low == "- interest income":
                int_summary_inr = _dec(c1) or Decimal(0)
            elif c0_low == "total":
                total_summary_inr = _dec(_cell(row, 2)) or Decimal(0)

        elif section == "quarterly":
            if c0_low == "particulars":
                quarter_headers = [_cell(row, i) for i in range(1, 6) if _cell(row, i)]
            elif c0_low == "- dividend income" and quarter_headers:
                for i, qh in enumerate(quarter_headers, start=1):
                    val = _dec(_cell(row, i))
                    if val is not None:
                        quarterly_div[qh] = val

        elif section == "dividends":
            if c0_low in ("", "name of the company", "total"):
                continue
            dt = _parse_date(row[1] if len(row) > 1 else None)
            ttbr = _dec(row[2] if len(row) > 2 else None)
            amt_usd = _dec(row[3] if len(row) > 3 else None)
            amt_inr = _dec(row[4] if len(row) > 4 else None)
            tax_usd = _dec(row[5] if len(row) > 5 else None) or Decimal(0)
            tax_inr = _dec(row[6] if len(row) > 6 else None) or Decimal(0)
            broker = _cell(row, 7) or "Alpaca"
            if dt and ttbr is not None and amt_usd is not None and amt_inr is not None:
                dividends.append(
                    ParsedDividendRow(
                        company_name=c0,
                        date_received=dt,
                        sbi_ttbr_rate=ttbr,
                        amount_usd=amt_usd,
                        amount_inr=amt_inr,
                        tax_deducted_usd=tax_usd,
                        tax_deducted_inr=tax_inr,
                        broker_name=broker,
                    )
                )

        elif section == "fsi":
            head = _cell(row, 4).lower()
            if head == "other sources":
                fsi_income = _dec(_cell(row, 5))
                fsi_tax = _dec(_cell(row, 6))

        elif section == "tr":
            if "united states" in c0_low or c0_low.startswith("002"):
                tr_tax = _dec(_cell(row, 2))

        elif section == "fa_a2":
            if c0_low and c0_low not in ("country name", "nature of amount"):
                peak = _dec(_cell(row, 8))
                closing = _dec(_cell(row, 9))
                if peak is not None or closing is not None:
                    fa_a2.append(
                        {
                            "country": c0,
                            "institution": _cell(row, 2),
                            "account_masked": _mask_account(_cell(row, 5)),
                            "opening_date": _cell(row, 7),
                            "peak_balance_inr": str(peak or Decimal(0)),
                            "closing_balance_inr": str(closing or Decimal(0)),
                        }
                    )

        elif section == "fa_a3":
            if c0_low and c0_low != "country name" and _parse_date(row[6] if len(row) > 6 else None):
                fa_a3_count += 1
                entity = _cell(row, 2)
                if entity:
                    fa_a3_entities.add(entity)
                proceeds = _dec(_cell(row, 11)) or Decimal(0)
                fa_a3_proceeds += proceeds

        elif section == "form67" and _cell(row, 2).lower() == "dividend":
            f67_div = _dec(_cell(row, 3))
            f67_tax = _dec(_cell(row, 4))
            f67_rate = _cell(row, 5) or None

    div_total_usd = sum((d.amount_usd for d in dividends), Decimal(0))
    div_total_inr = sum((d.amount_inr for d in dividends), Decimal(0))
    tax_total_usd = sum((d.tax_deducted_usd for d in dividends), Decimal(0))
    tax_total_inr = sum((d.tax_deducted_inr for d in dividends), Decimal(0))

    discrepancies: list[str] = []
    if dividends and div_summary_inr > 0 and abs(div_total_inr - div_summary_inr) > Decimal("0.05"):
        discrepancies.append(
            f"Dividend rows sum (₹{div_total_inr}) differs from US Stocks Summary (₹{div_summary_inr})."
        )

    return ParsedTaxReport(
        tax_year=tax_year,
        report_as_on=report_as_on,
        capital_gain_st_inr=cap_st,
        capital_gain_lt_inr=cap_lt,
        dividend_income_inr=div_summary_inr or div_total_inr,
        interest_income_inr=int_summary_inr,
        total_income_inr=total_summary_inr or (cap_st + cap_lt + (div_summary_inr or div_total_inr)),
        quarterly_dividends_inr=quarterly_div,
        dividends=dividends,
        dividend_total_usd=div_total_usd,
        dividend_total_inr=div_total_inr,
        us_tax_withheld_usd=tax_total_usd,
        us_tax_withheld_inr=tax_total_inr,
        schedule_fsi_income_inr=fsi_income,
        schedule_fsi_tax_paid_inr=fsi_tax,
        schedule_tr_tax_paid_inr=tr_tax,
        form_67_dividend_inr=f67_div,
        form_67_tax_paid_inr=f67_tax,
        form_67_effective_rate=f67_rate,
        fa_a2_accounts=fa_a2,
        fa_a3_lot_count=fa_a3_count,
        fa_a3_distinct_entities=sorted(fa_a3_entities),
        fa_a3_total_sale_proceeds_inr=fa_a3_proceeds,
        discrepancies=discrepancies,
    )


def _resolve_ticker(db: Session, company_name: str) -> str:
    low = company_name.strip().lower()
    if low in _COMPANY_TO_TICKER:
        ticker = _COMPANY_TO_TICKER[low]
    else:
        # Match against existing SecurityMaster company_name
        ticker = ""
        for sec in db.query(SecurityMaster).all():
            if sec.company_name and sec.company_name.strip().lower() == low:
                ticker = sec.ticker
                break
        if not ticker:
            # Sanitized fallback ticker from first alphanumeric word
            slug = re.sub(r"[^A-Z0-9]", "", company_name.upper())[:12] or "UNKNOWN"
            ticker = slug

    if db.get(SecurityMaster, ticker) is None:
        db.add(
            SecurityMaster(
                ticker=ticker,
                exchange="US",
                company_name=company_name.strip(),
                asset_class=AssetClass.US_EQUITY,
                currency="USD",
                in_phase1_universe=False,
                classification_source="indmoney_tax_report",
                classification_epistemic=EpistemicType.USER_PROVIDED,
            )
        )
        db.flush()
    return ticker


def import_indmoney_tax_report(
    db: Session,
    path: Path,
    *,
    archive_dir: Path | None = None,
    actor: str = "user:telegram",
) -> TaxReportImportResult:
    """Parse and idempotently persist an INDmoney US Stocks Tax Report."""
    raw_bytes = path.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    existing = db.query(DataImport).filter_by(file_hash_sha256=file_hash).first()
    if existing is not None:
        rec = existing.reconciliation_summary or {}
        return TaxReportImportResult(
            filename=path.name,
            status="skipped_duplicate",
            tax_year=str(rec.get("tax_year", "UNKNOWN")),
            dividend_total_usd=Decimal(str(rec.get("dividend_total_usd", "0"))),
            dividend_total_inr=Decimal(str(rec.get("dividend_total_inr", "0"))),
            us_tax_withheld_usd=Decimal(str(rec.get("us_tax_withheld_usd", "0"))),
            us_tax_withheld_inr=Decimal(str(rec.get("us_tax_withheld_inr", "0"))),
            capital_gain_st_inr=Decimal(str(rec.get("capital_gain_st_inr", "0"))),
            capital_gain_lt_inr=Decimal(str(rec.get("capital_gain_lt_inr", "0"))),
            fa_a2_count=len(rec.get("fa_a2_accounts", [])),
            fa_a3_lot_count=int(rec.get("fa_a3_lot_count", 0)),
            discrepancies=list(rec.get("discrepancies", [])),
        )

    parsed = parse_indmoney_tax_report(path)

    stored_path = str(path.resolve())
    if archive_dir is not None:
        archive_dir.mkdir(parents=True, exist_ok=True)
        dest = archive_dir / f"{file_hash[:12]}_{path.name}"
        if not dest.exists():
            shutil.copy2(path, dest)
        stored_path = str(dest.resolve())

    summary_payload: dict[str, Any] = {
        "report_type": "indmoney_tax_report",
        "tax_year": parsed.tax_year,
        "report_as_on": parsed.report_as_on,
        "capital_gain_st_inr": str(parsed.capital_gain_st_inr),
        "capital_gain_lt_inr": str(parsed.capital_gain_lt_inr),
        "dividend_income_inr": str(parsed.dividend_income_inr),
        "interest_income_inr": str(parsed.interest_income_inr),
        "total_income_inr": str(parsed.total_income_inr),
        "quarterly_dividends_inr": {k: str(v) for k, v in parsed.quarterly_dividends_inr.items()},
        "dividend_row_count": len(parsed.dividends),
        "dividend_total_usd": str(parsed.dividend_total_usd),
        "dividend_total_inr": str(parsed.dividend_total_inr),
        "us_tax_withheld_usd": str(parsed.us_tax_withheld_usd),
        "us_tax_withheld_inr": str(parsed.us_tax_withheld_inr),
        "schedule_fsi_income_inr": str(parsed.schedule_fsi_income_inr) if parsed.schedule_fsi_income_inr is not None else None,
        "schedule_fsi_tax_paid_inr": str(parsed.schedule_fsi_tax_paid_inr) if parsed.schedule_fsi_tax_paid_inr is not None else None,
        "schedule_tr_tax_paid_inr": str(parsed.schedule_tr_tax_paid_inr) if parsed.schedule_tr_tax_paid_inr is not None else None,
        "form_67_dividend_inr": str(parsed.form_67_dividend_inr) if parsed.form_67_dividend_inr is not None else None,
        "form_67_tax_paid_inr": str(parsed.form_67_tax_paid_inr) if parsed.form_67_tax_paid_inr is not None else None,
        "form_67_effective_rate": parsed.form_67_effective_rate,
        "fa_a2_accounts": parsed.fa_a2_accounts,
        "fa_a3_lot_count": parsed.fa_a3_lot_count,
        "fa_a3_distinct_entities": parsed.fa_a3_distinct_entities,
        "fa_a3_total_sale_proceeds_inr": str(parsed.fa_a3_total_sale_proceeds_inr),
        "discrepancies": parsed.discrepancies,
    }

    data_import = DataImport(
        filename=path.name,
        file_hash_sha256=file_hash,
        file_type="indmoney_tax_report",
        raw_storage_path=stored_path,
        row_count=len(parsed.dividends) + parsed.fa_a3_lot_count,
        status="completed",
        reconciliation_summary=summary_payload,
    )
    db.add(data_import)
    db.flush()

    div_inserted = 0
    div_skipped = 0
    ttbr_inserted = 0
    seen_ttbr_dates: set[date] = set()

    for idx, div in enumerate(parsed.dividends, start=1):
        ticker = _resolve_ticker(db, div.company_name)
        dedup_key = (
            f"DIVIDEND|{ticker}|{div.date_received.isoformat()}|"
            f"{div.amount_usd}|{div.tax_deducted_usd}|{div.broker_name}"
        )
        dedup_hash = hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()

        if db.query(Transaction).filter_by(dedup_hash=dedup_hash).first() is not None:
            div_skipped += 1
        else:
            db.add(
                Transaction(
                    import_id=data_import.id,
                    dedup_hash=dedup_hash,
                    trade_date=div.date_received,
                    ticker=ticker,
                    txn_type=TxnType.DIVIDEND,
                    quantity=Decimal(0),
                    price_usd=Decimal(0),
                    gross_amount_usd=div.amount_usd,
                    commission_usd=div.tax_deducted_usd,
                    net_amount_usd=div.amount_usd - div.tax_deducted_usd,
                    broker=div.broker_name,
                    source_row_number=idx,
                    fx_rate_inr=div.sbi_ttbr_rate,
                    raw_row={
                        "company_name": div.company_name,
                        "date_received": div.date_received.isoformat(),
                        "sbi_ttbr_rate": str(div.sbi_ttbr_rate),
                        "amount_usd": str(div.amount_usd),
                        "amount_inr": str(div.amount_inr),
                        "tax_deducted_usd": str(div.tax_deducted_usd),
                        "tax_deducted_inr": str(div.tax_deducted_inr),
                        "tax_year": parsed.tax_year,
                    },
                )
            )
            div_inserted += 1

        if div.date_received not in seen_ttbr_dates:
            seen_ttbr_dates.add(div.date_received)
            existing_fx = (
                db.query(FxRate)
                .filter_by(pair="USD/INR", rate_date=div.date_received, rate_type="sbi_ttbr")
                .first()
            )
            if existing_fx is None:
                db.add(
                    FxRate(
                        pair="USD/INR",
                        rate_date=div.date_received,
                        rate=div.sbi_ttbr_rate,
                        rate_type="sbi_ttbr",
                        source_name="indmoney_tax_report",
                        source_url=f"indmoney://tax-report/{parsed.tax_year}",
                    )
                )
                ttbr_inserted += 1

    db.add(
        AuditLog(
            actor=actor,
            action="import_indmoney_tax_report",
            entity_type="data_imports",
            entity_id=str(data_import.id),
            details={
                "filename": path.name,
                "tax_year": parsed.tax_year,
                "dividends_inserted": div_inserted,
                "sbi_ttbr_rates_inserted": ttbr_inserted,
                "fa_a3_lot_count": parsed.fa_a3_lot_count,
            },
        )
    )
    db.commit()

    return TaxReportImportResult(
        filename=path.name,
        status="completed",
        tax_year=parsed.tax_year,
        dividends_inserted=div_inserted,
        dividends_skipped_duplicate=div_skipped,
        sbi_ttbr_rates_inserted=ttbr_inserted,
        dividend_total_usd=parsed.dividend_total_usd,
        dividend_total_inr=parsed.dividend_total_inr,
        us_tax_withheld_usd=parsed.us_tax_withheld_usd,
        us_tax_withheld_inr=parsed.us_tax_withheld_inr,
        capital_gain_st_inr=parsed.capital_gain_st_inr,
        capital_gain_lt_inr=parsed.capital_gain_lt_inr,
        fa_a2_count=len(parsed.fa_a2_accounts),
        fa_a3_lot_count=parsed.fa_a3_lot_count,
        discrepancies=parsed.discrepancies,
    )
