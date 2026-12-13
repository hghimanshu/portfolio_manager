"""Deterministic parser for INDmoney Trades Report and Holdings Report (.xlsx / .csv).

Rules enforced:
- Uses Decimal exclusively for all money and quantity values (converted via str(), never float math).
- Never silently reconciles discrepancies between summary headers and row sums.
- Preserves raw cell values in `raw_row` for full auditability.
- Skips footer disclaimer rows cleanly.
"""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import openpyxl

from investment_os.ingestion.schemas import (
    ParsedHoldingRow,
    ParsedHoldingsReport,
    ParsedTradeRow,
    ParsedTradesReport,
    ReconciliationFinding,
)

# Tolerance for comparing summary header vs sum of rows.
# INDmoney files contain float-noise around 1e-6; anything >= $0.005 (half a cent) is flagged.
SUMMARY_MISMATCH_TOLERANCE_USD = Decimal("0.005")

_TRADE_HEADER_MARKERS = {"trade date", "ticker", "side", "quantity"}
_HOLDINGS_HEADER_MARKERS = {"symbol", "name", "quantity"}


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    if isinstance(val, Decimal):
        return val
    try:
        return Decimal(str(val).replace(",", "").strip())
    except InvalidOperation:
        return None


def _to_date(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _mask_account_ref(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if len(s) <= 4:
        return "*" * len(s)
    return "*" * (len(s) - 4) + s[-4:]


def _normalize_cell(val: Any) -> Any:
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, Decimal):
        return str(val)
    return val


def compute_trade_dedup_hash(
    trade_date: date,
    ticker: str,
    side: str,
    quantity: Decimal,
    price_usd: Decimal,
    gross_amount_usd: Decimal,
    commission_usd: Decimal,
    broker: str | None,
) -> str:
    """Compute a stable SHA-256 hash so overlapping exports do not double-count trades."""
    payload = {
        "trade_date": trade_date.isoformat(),
        "ticker": ticker.upper(),
        "side": side,
        "quantity": str(quantity.quantize(Decimal("0.000000001"))),
        "price_usd": str(price_usd.quantize(Decimal("0.000001"))),
        "gross_amount_usd": str(gross_amount_usd.quantize(Decimal("0.0001"))),
        "commission_usd": str(commission_usd.quantize(Decimal("0.0001"))),
        "broker": (broker or "").strip().upper(),
    }
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _read_rows(path: Path) -> tuple[list[tuple[Any, ...]], str]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        # Do NOT use read_only=True: INDmoney exports can carry stale <dimension> metadata,
        # which causes openpyxl read_only mode to truncate rows/columns.
        wb = openpyxl.load_workbook(path, data_only=True)
        try:
            ws = wb.active
            rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
        return rows, "xlsx"
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            rows = [tuple(r) for r in reader]
        return rows, "csv"
    raise ValueError(f"Unsupported file type: {suffix}. Only .xlsx and .csv are supported.")


def _find_header_row(rows: list[tuple[Any, ...]]) -> tuple[int, str]:
    for idx, row in enumerate(rows[:20]):
        lowered = {str(c).strip().lower() for c in row if c is not None}
        if _TRADE_HEADER_MARKERS.issubset(lowered):
            return idx, "trades_report"
        if _HOLDINGS_HEADER_MARKERS.issubset(lowered):
            return idx, "holdings_report"
    raise ValueError("Could not detect INDmoney Trades Report or Holdings Report header row.")


def _col_map(header_row: tuple[Any, ...]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for i, cell in enumerate(header_row):
        if cell is not None:
            mapping[str(cell).strip().lower()] = i
    return mapping


def _get(row: tuple[Any, ...], cols: dict[str, int], *names: str) -> Any:
    for name in names:
        idx = cols.get(name)
        if idx is not None and idx < len(row):
            return row[idx]
    return None


def _is_footer_or_empty(row: tuple[Any, ...]) -> bool:
    if not row or all(c is None or str(c).strip() == "" for c in row):
        return True
    first = str(row[0]).strip().lower() if row[0] is not None else ""
    return first.startswith(("*", "disclaimer"))


def parse_indmoney_file(path: Path) -> ParsedTradesReport | ParsedHoldingsReport:
    """Parse an INDmoney .xlsx or .csv export into a validated Pydantic report."""
    rows, file_type = _read_rows(path)
    header_idx, report_type = _find_header_row(rows)
    if report_type == "trades_report":
        return _parse_trades(path.name, file_type, rows, header_idx)
    return _parse_holdings(path.name, file_type, rows, header_idx)


def _parse_trades(
    filename: str,
    file_type: str,
    rows: list[tuple[Any, ...]],
    header_idx: int,
) -> ParsedTradesReport:
    # Extract declared summary header rows above the table header
    summary: dict[str, Any] = {}
    for r in rows[:header_idx]:
        if r and r[0] is not None and len(r) > 1:
            summary[str(r[0]).strip().lower()] = r[1]

    declared_count_dec = _to_decimal(summary.get("total trades"))
    declared_count = int(declared_count_dec) if declared_count_dec is not None else None
    declared_buy = _to_decimal(summary.get("total buy amount ($)"))
    declared_sell = _to_decimal(summary.get("total sell amount ($)"))
    declared_comm = _to_decimal(summary.get("total commission ($)"))

    header_row = rows[header_idx]
    cols = _col_map(header_row)

    parsed_rows: list[ParsedTradeRow] = []
    findings: list[ReconciliationFinding] = []
    buy_total = Decimal(0)
    sell_total = Decimal(0)
    comm_total = Decimal(0)

    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if _is_footer_or_empty(row):
            if row and row[0] and str(row[0]).strip().lower().startswith("disclaimer"):
                break
            continue

        trade_date = _to_date(_get(row, cols, "trade date"))
        ticker_raw = _get(row, cols, "ticker")
        side_raw = _get(row, cols, "side")
        qty = _to_decimal(_get(row, cols, "quantity"))
        price = _to_decimal(_get(row, cols, "($) price", "price"))
        amount = _to_decimal(_get(row, cols, "($) amount", "amount"))
        comm = _to_decimal(_get(row, cols, "($) commission", "commission")) or Decimal(0)
        status = str(_get(row, cols, "status") or "UNKNOWN").strip()
        broker_val = _get(row, cols, "broker")
        broker = str(broker_val).strip() if broker_val else None

        if trade_date is None or not ticker_raw or side_raw not in ("Buy", "Sell") or qty is None or price is None or amount is None:
            findings.append(
                ReconciliationFinding(
                    issue_code="MALFORMED_ROW",
                    severity="HIGH",
                    title=f"Malformed trade row {offset} in {filename}",
                    description=f"Skipped row {offset} because required fields could not be parsed.",
                    details={"row_number": offset, "raw": [_normalize_cell(c) for c in row]},
                )
            )
            continue

        ticker = str(ticker_raw).strip().upper()
        if side_raw == "Buy":
            buy_total += amount
        else:
            sell_total += amount
        comm_total += comm

        raw_dict = {
            str(header_row[i]).strip(): _normalize_cell(row[i] if i < len(row) else None)
            for i in range(len(header_row))
            if header_row[i] is not None
        }
        dedup_hash = compute_trade_dedup_hash(
            trade_date=trade_date,
            ticker=ticker,
            side=side_raw,
            quantity=qty,
            price_usd=price,
            gross_amount_usd=amount,
            commission_usd=comm,
            broker=broker,
        )

        parsed_rows.append(
            ParsedTradeRow(
                source_row_number=offset,
                trade_date=trade_date,
                ticker=ticker,
                side=side_raw,
                quantity=qty,
                price_usd=price,
                gross_amount_usd=amount,
                commission_usd=comm,
                status=status,
                broker=broker,
                dedup_hash=dedup_hash,
                raw_row=raw_dict,
            )
        )

    # Compare declared summary totals against exact row sums (NEVER silently reconcile)
    if declared_count is not None and declared_count != len(parsed_rows):
        findings.append(
            ReconciliationFinding(
                issue_code="TRADE_COUNT_MISMATCH",
                severity="HIGH",
                title=f"Trade count mismatch in {filename}",
                description=(
                    f"Summary declares {declared_count} trades, but {len(parsed_rows)} rows were parsed."
                ),
                details={"declared": declared_count, "parsed": len(parsed_rows)},
            )
        )

    if declared_buy is not None and abs(buy_total - declared_buy) >= SUMMARY_MISMATCH_TOLERANCE_USD:
        diff = (buy_total - declared_buy).quantize(Decimal("0.01"))
        findings.append(
            ReconciliationFinding(
                issue_code="BUY_TOTAL_MISMATCH",
                severity="HIGH",
                title=f"Buy total mismatch in {filename} (${diff:+.2f})",
                description=(
                    f"Summary buy total ${declared_buy:.4f} differs from row sum ${buy_total:.4f}."
                ),
                details={"declared": str(declared_buy), "computed": str(buy_total), "diff": str(diff)},
            )
        )

    if declared_sell is not None and abs(sell_total - declared_sell) >= SUMMARY_MISMATCH_TOLERANCE_USD:
        diff = (sell_total - declared_sell).quantize(Decimal("0.01"))
        findings.append(
            ReconciliationFinding(
                issue_code="SELL_TOTAL_MISMATCH",
                severity="HIGH",
                title=f"Sell total mismatch in {filename} (${diff:+.2f})",
                description=(
                    f"Summary sell total ${declared_sell:.4f} differs from row sum ${sell_total:.4f}."
                ),
                details={"declared": str(declared_sell), "computed": str(sell_total), "diff": str(diff)},
            )
        )

    if declared_comm is not None and abs(comm_total - declared_comm) >= SUMMARY_MISMATCH_TOLERANCE_USD:
        diff = (comm_total - declared_comm).quantize(Decimal("0.01"))
        findings.append(
            ReconciliationFinding(
                issue_code="COMMISSION_MISMATCH",
                severity="HIGH",
                title=f"Commission discrepancy in {filename} (${diff:+.2f})",
                description=(
                    f"Summary declares commission ${declared_comm:.2f}, but sum of individual rows is "
                    f"${comm_total:.2f} (difference: ${diff:+.2f}). Flagged for review; not silently reconciled."
                ),
                details={
                    "declared_usd": str(declared_comm.quantize(Decimal("0.0001"))),
                    "computed_usd": str(comm_total.quantize(Decimal("0.0001"))),
                    "diff_usd": str(diff),
                },
            )
        )

    return ParsedTradesReport(
        filename=filename,
        file_type=file_type,  # type: ignore[arg-type]
        declared_trade_count=declared_count,
        declared_total_buy_usd=declared_buy,
        declared_total_sell_usd=declared_sell,
        declared_total_commission_usd=declared_comm,
        computed_buy_total_usd=buy_total,
        computed_sell_total_usd=sell_total,
        computed_commission_total_usd=comm_total,
        rows=parsed_rows,
        findings=findings,
    )


def _parse_holdings(
    filename: str,
    file_type: str,
    rows: list[tuple[Any, ...]],
    header_idx: int,
) -> ParsedHoldingsReport:
    meta: dict[str, Any] = {}
    for r in rows[:header_idx]:
        if r and r[0] is not None and len(r) > 1:
            meta[str(r[0]).strip().lower()] = r[1]

    as_of_date = _to_date(meta.get("as of date"))
    if as_of_date is None:
        raise ValueError(f"Holdings Report {filename} is missing a valid 'As Of Date' metadata row.")

    account_masked = _mask_account_ref(meta.get("account number"))

    header_row = rows[header_idx]
    cols = _col_map(header_row)

    parsed_rows: list[ParsedHoldingRow] = []
    findings: list[ReconciliationFinding] = []
    broker_seen: str | None = None

    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if _is_footer_or_empty(row):
            if row and row[0] and str(row[0]).strip().lower().startswith("disclaimer"):
                break
            continue

        symbol_raw = _get(row, cols, "symbol", "ticker")
        name_raw = _get(row, cols, "name")
        qty = _to_decimal(_get(row, cols, "quantity"))
        if not symbol_raw or qty is None:
            findings.append(
                ReconciliationFinding(
                    issue_code="MALFORMED_HOLDING_ROW",
                    severity="HIGH",
                    title=f"Malformed holding row {offset} in {filename}",
                    description=f"Skipped holding row {offset}: missing symbol or quantity.",
                    details={"row_number": offset, "raw": [_normalize_cell(c) for c in row]},
                )
            )
            continue

        broker_val = _get(row, cols, "broker")
        broker = str(broker_val).strip() if broker_val else None
        if broker and not broker_seen:
            broker_seen = broker

        raw_dict = {
            str(header_row[i]).strip(): _normalize_cell(row[i] if i < len(row) else None)
            for i in range(len(header_row))
            if header_row[i] is not None
        }

        parsed_rows.append(
            ParsedHoldingRow(
                symbol=str(symbol_raw).strip().upper(),
                name=str(name_raw or symbol_raw).strip(),
                quantity=qty,
                cost_price_usd=_to_decimal(_get(row, cols, "($) cost price", "cost price")),
                invested_value_usd=_to_decimal(_get(row, cols, "($) invested value", "invested value")),
                market_price_usd=_to_decimal(_get(row, cols, "($) market price", "market price")),
                market_value_usd=_to_decimal(_get(row, cols, "($) market value", "market value")),
                unrealized_returns_usd=_to_decimal(
                    _get(row, cols, "($) unrealized returns", "unrealized returns")
                ),
                broker=broker,
                raw_row=raw_dict,
            )
        )

    return ParsedHoldingsReport(
        filename=filename,
        file_type=file_type,  # type: ignore[arg-type]
        as_of_date=as_of_date,
        account_ref_masked=account_masked,
        broker=broker_seen,
        rows=parsed_rows,
        findings=findings,
    )
