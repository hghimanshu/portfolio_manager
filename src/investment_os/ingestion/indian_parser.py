"""Phase 9 parser & importer for Indian Equities and Indian Mutual Funds (.csv / .xlsx).

Supports standard Zerodha Console / Groww / INDmoney Indian holdings export column names.
Uses Decimal strictly (never float) and stores values in INR.
"""

from __future__ import annotations

import csv
import hashlib
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import openpyxl
from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    AuditLog,
    DataImport,
    EpistemicType,
    Holding,
    PortfolioSnapshot,
    SecurityMaster,
)


class ParsedIndianHolding(BaseModel):
    ticker: str
    name: str
    asset_class: AssetClass  # IN_EQUITY | IN_MF | COMMODITY | ETF
    quantity: Decimal
    avg_cost_inr: Decimal | None = None
    market_price_inr: Decimal | None = None
    market_value_inr: Decimal | None = None
    unrealised_pnl_inr: Decimal | None = None


def _dec(val: Any) -> Decimal | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        cleaned = str(val).replace(",", "").replace("₹", "").strip()
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _read_table(path: Path) -> list[tuple[Any, ...]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return [tuple(r) for r in csv.reader(f)]
    if suffix == ".xlsx":
        wb = openpyxl.load_workbook(path, data_only=True)
        try:
            return [tuple(r) for r in wb.active.iter_rows(values_only=True)]
        finally:
            wb.close()
    raise ValueError(f"Unsupported file type: {suffix}")


def _classify_indian_instrument(symbol: str, name: str, is_mf: bool) -> AssetClass:
    low = f"{symbol} {name}".lower()
    if is_mf or "direct" in low or "fund" in low or "nifty 50 index" in low:
        return AssetClass.IN_MF
    if "gold" in low or "silver" in low or "sgb" in low or "bees" in low:
        return AssetClass.COMMODITY if ("gold" in low or "silver" in low or "sgb" in low) else AssetClass.ETF
    return AssetClass.IN_EQUITY


def parse_indian_holdings_file(path: Path) -> list[ParsedIndianHolding]:
    """Parse an Indian equity or mutual fund holdings CSV/XLSX into normalized rows."""
    rows = _read_table(path)
    header_idx = None
    cols: dict[str, int] = {}
    is_mf_sheet = False

    for idx, row in enumerate(rows[:15]):
        lowered = {str(c).strip().lower() for c in row if c is not None}
        if {"instrument", "qty."}.issubset(lowered) or {"symbol", "quantity"}.issubset(lowered):
            header_idx = idx
            cols = {str(c).strip().lower(): i for i, c in enumerate(row) if c is not None}
            break
        if {"scheme name", "units"}.issubset(lowered) or {"fund name", "units"}.issubset(lowered):
            header_idx = idx
            cols = {str(c).strip().lower(): i for i, c in enumerate(row) if c is not None}
            is_mf_sheet = True
            break

    if header_idx is None:
        raise ValueError("Could not detect Indian Equity or Mutual Fund holdings header row.")

    def get_col(row: tuple[Any, ...], *names: str) -> Any:
        for n in names:
            i = cols.get(n)
            if i is not None and i < len(row):
                return row[i]
        return None

    parsed: list[ParsedIndianHolding] = []
    for row in rows[header_idx + 1 :]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        raw_sym = get_col(row, "instrument", "symbol", "isin", "scheme name", "fund name")
        raw_name = get_col(row, "scheme name", "fund name", "name", "instrument", "symbol")
        qty = _dec(get_col(row, "qty.", "quantity", "units"))
        if not raw_sym or qty is None or qty <= 0:
            continue

        sym = str(raw_sym).strip().upper()[:20]
        name = str(raw_name or sym).strip()
        avg_cost = _dec(get_col(row, "avg. cost", "avg cost", "avg nav", "cost price"))
        ltp = _dec(get_col(row, "ltp", "nav", "current nav", "market price"))
        cur_val = _dec(get_col(row, "cur. val", "current value", "market value"))
        if cur_val is None and ltp is not None:
            cur_val = (qty * ltp).quantize(Decimal("0.01"))
        pnl = _dec(get_col(row, "p&l", "pnl", "unrealized returns", "unrealised p&l"))
        if pnl is None and cur_val is not None and avg_cost is not None:
            pnl = (cur_val - qty * avg_cost).quantize(Decimal("0.01"))

        asset_cls = _classify_indian_instrument(sym, name, is_mf_sheet)
        parsed.append(
            ParsedIndianHolding(
                ticker=sym,
                name=name,
                asset_class=asset_cls,
                quantity=qty,
                avg_cost_inr=avg_cost,
                market_price_inr=ltp,
                market_value_inr=cur_val,
                unrealised_pnl_inr=pnl,
            )
        )
    return parsed


def import_indian_holdings(
    db: Session,
    path: Path,
    as_of: date | None = None,
    actor: str = "user:phase9",
) -> dict[str, Any]:
    """Import Indian Equities / Mutual Funds / Gold snapshot into PostgreSQL (INR)."""
    raw_bytes = path.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    existing = db.query(DataImport).filter_by(file_hash_sha256=file_hash).first()
    if existing is not None:
        return {
            "status": "skipped_duplicate",
            "positions": 0,
            "total_value_inr": "0",
        }

    rows = parse_indian_holdings_file(path)
    snap_date = as_of or date.today()
    total_inr = sum(
        (r.market_value_inr for r in rows if r.market_value_inr is not None),
        Decimal(0),
    )

    data_import = DataImport(
        filename=path.name,
        file_hash_sha256=file_hash,
        file_type=path.suffix.lstrip(".").lower(),
        raw_storage_path=str(path.resolve()),
        row_count=len(rows),
        status="completed",
        reconciliation_summary={
            "report_type": "indian_holdings_report",
            "positions": len(rows),
            "total_value_inr": str(total_inr),
        },
    )
    db.add(data_import)
    db.flush()

    snapshot = PortfolioSnapshot(
        snapshot_date=snap_date,
        source="indian_holdings_report",
        import_id=data_import.id,
        broker="INDIA_BROKER",
        is_verified_complete=True,
        total_value_inr=total_inr,
        notes=f"Phase 9 Indian holdings import from {path.name}",
    )
    db.add(snapshot)
    db.flush()

    for r in rows:
        if db.get(SecurityMaster, r.ticker) is None:
            db.add(
                SecurityMaster(
                    ticker=r.ticker,
                    exchange="NSE/AMFI",
                    company_name=r.name,
                    asset_class=r.asset_class,
                    currency="INR",
                    in_phase1_universe=False,
                    is_leveraged=False,
                    is_active=True,
                    classification_source=f"phase9_import:{path.name}",
                    classification_epistemic=EpistemicType.USER_PROVIDED,
                )
            )
            db.flush()

        # Store INR values in Holding (currency identified via SecurityMaster.currency == 'INR')
        db.add(
            Holding(
                snapshot_id=snapshot.id,
                ticker=r.ticker,
                quantity=r.quantity,
                avg_cost_usd=r.avg_cost_inr,
                market_price_usd=r.market_price_inr,
                market_value_usd=r.market_value_inr,
                unrealised_pnl_usd=r.unrealised_pnl_inr,
                is_provisional=False,
            )
        )

    db.add(
        AuditLog(
            actor=actor,
            action="import_indian_holdings",
            entity_type="portfolio_snapshots",
            entity_id=str(snapshot.id),
            details={"filename": path.name, "positions": len(rows), "total_value_inr": str(total_inr)},
        )
    )
    db.commit()
    return {
        "status": "completed",
        "positions": len(rows),
        "total_value_inr": str(total_inr),
    }
