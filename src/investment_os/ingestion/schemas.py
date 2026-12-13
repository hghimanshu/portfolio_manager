"""Pydantic schemas for parsed INDmoney trade reports and holdings snapshots."""

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class ReconciliationFinding(BaseModel):
    """Explicit, user-reviewable discrepancy discovered during parsing or reconciliation."""

    issue_code: str
    severity: Literal["CRITICAL", "HIGH", "INFO"]
    ticker: str | None = None
    title: str
    description: str
    details: dict[str, Any] = Field(default_factory=dict)


class ParsedTradeRow(BaseModel):
    """Normalized single row from an INDmoney Trades Report."""

    source_row_number: int
    trade_date: date
    ticker: str
    side: Literal["Buy", "Sell"]
    quantity: Decimal
    price_usd: Decimal
    gross_amount_usd: Decimal
    commission_usd: Decimal
    status: str
    broker: str | None = None
    dedup_hash: str
    raw_row: dict[str, Any]


class ParsedTradesReport(BaseModel):
    """Parsed INDmoney Trades Report with summary header and reconciliation findings."""

    report_type: Literal["trades_report"] = "trades_report"
    filename: str
    file_type: Literal["xlsx", "csv"]
    declared_trade_count: int | None = None
    declared_total_buy_usd: Decimal | None = None
    declared_total_sell_usd: Decimal | None = None
    declared_total_commission_usd: Decimal | None = None
    computed_buy_total_usd: Decimal
    computed_sell_total_usd: Decimal
    computed_commission_total_usd: Decimal
    rows: list[ParsedTradeRow]
    findings: list[ReconciliationFinding] = Field(default_factory=list)


class ParsedHoldingRow(BaseModel):
    """Normalized single row from an INDmoney Holdings Report."""

    symbol: str
    name: str
    quantity: Decimal
    cost_price_usd: Decimal | None = None
    invested_value_usd: Decimal | None = None
    market_price_usd: Decimal | None = None
    market_value_usd: Decimal | None = None
    unrealized_returns_usd: Decimal | None = None
    broker: str | None = None
    raw_row: dict[str, Any]


class ParsedHoldingsReport(BaseModel):
    """Parsed INDmoney Holdings Report (point-in-time snapshot)."""

    report_type: Literal["holdings_report"] = "holdings_report"
    filename: str
    file_type: Literal["xlsx", "csv"]
    as_of_date: date
    account_ref_masked: str | None = None
    broker: str | None = None
    rows: list[ParsedHoldingRow]
    findings: list[ReconciliationFinding] = Field(default_factory=list)


class ImportResult(BaseModel):
    """Outcome summary returned by ImportPipeline.import_file()."""

    import_id: str
    filename: str
    report_type: Literal["trades_report", "holdings_report"]
    status: Literal["completed", "completed_with_warnings", "skipped_duplicate"]
    rows_total: int
    rows_inserted: int
    rows_skipped_duplicate: int
    findings: list[ReconciliationFinding] = Field(default_factory=list)
