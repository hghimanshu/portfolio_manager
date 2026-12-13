"""SQLAlchemy ORM models for all 24 Investment OS entities.

Money and quantity columns strictly use NUMERIC, never FLOAT.
- Quantities: NUMERIC(24, 9) — INDmoney reports fractional shares to 9 decimal places.
- Per-share prices: NUMERIC(18, 6).
- Monetary amounts: NUMERIC(20, 8) on raw transactions (source values carry float noise; the
  exact raw cell text is preserved in `raw_row`), NUMERIC(18, 4) on derived/summary values.
"""

import enum
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from investment_os.db.base import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")

QTY = (24, 9)
AMT = (20, 8)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class EpistemicType(str, enum.Enum):
    VERIFIED_FACT = "verified_fact"
    USER_PROVIDED = "user_provided"
    AGENT_ASSUMPTION = "agent_assumption"
    ANALYST_OPINION = "analyst_opinion"
    UNVERIFIED = "unverified"


class AssetClass(str, enum.Enum):
    US_EQUITY = "us_equity"
    ETF = "etf"
    CASH_FX = "cash_fx"
    IN_EQUITY = "in_equity"
    IN_MF = "in_mf"
    COMMODITY = "commodity"
    UNCLASSIFIED = "unclassified"


class CorporateActionStatus(str, enum.Enum):
    PROPOSED = "proposed"  # inferred by deterministic engine; NOT applied to ledger
    CONFIRMED = "confirmed"  # confirmed by user or verified provider; applied to ledger
    REJECTED = "rejected"


class DataIssueStatus(str, enum.Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class TxnType(str, enum.Enum):
    BUY = "BUY"
    SELL = "SELL"
    DIVIDEND = "DIVIDEND"
    FX_CONVERSION = "FX_CONVERSION"
    CASH_DEPOSIT = "CASH_DEPOSIT"
    CASH_WITHDRAWAL = "CASH_WITHDRAWAL"
    FEE = "FEE"
    SPLIT = "SPLIT"


class RecommendationAction(str, enum.Enum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    ADD = "ADD"
    HOLD = "HOLD"
    WATCH = "WATCH"
    TRIM = "TRIM"
    EXIT = "EXIT"
    AVOID = "AVOID"


class AlertSeverity(str, enum.Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    INFO = "INFO"


class AgentExecutionStatus(str, enum.Enum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED_PAUSED = "skipped_paused"


# --- A. Investor & System State ---


class InvestorProfile(Base):
    __tablename__ = "investor_profile"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    field_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    field_value: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    is_encrypted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(200), nullable=False)
    last_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    needs_reconfirmation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class UserPreference(Base):
    __tablename__ = "user_preferences"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SystemState(Base):
    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(100), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


# --- B. Ingestion & Securities Master ---


class DataImport(Base):
    __tablename__ = "data_imports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_hash_sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    raw_storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    reconciliation_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)


class SecurityMaster(Base):
    __tablename__ = "securities_master"

    ticker: Mapped[str] = mapped_column(String(20), primary_key=True)
    exchange: Mapped[str | None] = mapped_column(String(30))
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_class: Mapped[AssetClass] = mapped_column(SAEnum(AssetClass), nullable=False)
    sector: Mapped[str | None] = mapped_column(String(100))
    industry: Mapped[str | None] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(10), default="USD", nullable=False)
    in_phase1_universe: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_leveraged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    classification_source: Mapped[str] = mapped_column(String(200), default="seed", nullable=False)
    classification_epistemic: Mapped[EpistemicType] = mapped_column(
        SAEnum(EpistemicType), default=EpistemicType.USER_PROVIDED, nullable=False
    )


# --- C. Portfolio Ledger & Holdings ---


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("data_imports.id"), nullable=False)
    external_ref: Mapped[str | None] = mapped_column(String(120))
    dedup_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    settlement_date: Mapped[date | None] = mapped_column(Date)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    txn_type: Mapped[TxnType] = mapped_column(SAEnum(TxnType), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(*QTY), nullable=False)
    price_usd: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    gross_amount_usd: Mapped[Decimal] = mapped_column(Numeric(*AMT), nullable=False)
    commission_usd: Mapped[Decimal] = mapped_column(Numeric(*AMT), default=Decimal(0), nullable=False)
    net_amount_usd: Mapped[Decimal] = mapped_column(Numeric(*AMT), nullable=False)
    broker: Mapped[str | None] = mapped_column(String(80))
    source_row_number: Mapped[int | None] = mapped_column(Integer)
    fx_rate_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    raw_row: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    import_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("data_imports.id"))
    broker: Mapped[str | None] = mapped_column(String(80))
    account_ref_masked: Mapped[str | None] = mapped_column(String(20))
    is_verified_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    total_value_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    total_value_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    cash_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Holding(Base):
    __tablename__ = "holdings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("portfolio_snapshots.id"), nullable=False)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(*QTY), nullable=False)
    avg_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 9))
    invested_value_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    market_price_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    market_value_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    unrealised_pnl_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    weight_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    is_provisional: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class TaxLot(Base):
    __tablename__ = "tax_lots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    acquisition_txn_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("transactions.id"), nullable=False)
    acquired_date: Mapped[date] = mapped_column(Date, nullable=False)
    original_qty: Mapped[Decimal] = mapped_column(Numeric(*QTY), nullable=False)
    remaining_qty: Mapped[Decimal] = mapped_column(Numeric(*QTY), nullable=False)
    cost_basis_usd: Mapped[Decimal] = mapped_column(Numeric(*AMT), nullable=False)
    lot_method: Mapped[str] = mapped_column(String(20), default="FIFO", nullable=False)
    is_provisional: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    cost_basis_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    fx_rate_at_acquisition: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    is_complete_history: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# --- D. Market Data & Fundamentals ---


class MarketPrice(Base):
    __tablename__ = "market_prices"
    __table_args__ = (
        Index("ix_market_prices_ticker_ts_source", "ticker", "price_timestamp", "source_name", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    price_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    high: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    low: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    close: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(10), default="USD", nullable=False)
    is_delayed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class FxRate(Base):
    __tablename__ = "fx_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pair: Mapped[str] = mapped_column(String(20), nullable=False)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    rate_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class CompanyFundamental(Base):
    __tablename__ = "company_fundamentals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False)
    revenue: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    net_income: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    eps: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    fcf: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    total_debt: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    cash: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    pe_ratio: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    ev_fcf: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    raw_metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# --- E. Intelligence, Watchlist & Recommendations ---


class NewsEvent(Base):
    __tablename__ = "news_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str | None] = mapped_column(String(20), ForeignKey("securities_master.ticker"))
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    epistemic_type: Mapped[EpistemicType] = mapped_column(SAEnum(EpistemicType), nullable=False)
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchReport(Base):
    __tablename__ = "research_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(50), nullable=False)
    thesis: Mapped[str] = mapped_column(Text, nullable=False)
    valuation_band: Mapped[str] = mapped_column(Text, nullable=False)
    invalidation_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    structured_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class WatchlistItem(Base):
    __tablename__ = "watchlist"

    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), primary_key=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    target_buy_price_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    added_by: Mapped[str] = mapped_column(String(50), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class Recommendation(Base):
    __tablename__ = "recommendations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    action: Mapped[RecommendationAction] = mapped_column(SAEnum(RecommendationAction), nullable=False)
    verified_price_usd: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    price_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_exit_conditions: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_allocation_text: Mapped[str] = mapped_column(Text, nullable=False)
    thesis: Mapped[str] = mapped_column(Text, nullable=False)
    fundamental_evidence: Mapped[str] = mapped_column(Text, nullable=False)
    valuation_assessment: Mapped[str] = mapped_column(Text, nullable=False)
    time_horizon: Mapped[str] = mapped_column(String(100), nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    risk_factors: Mapped[str] = mapped_column(Text, nullable=False)
    invalidation_criteria: Mapped[str] = mapped_column(Text, nullable=False)
    concentration_impact: Mapped[str] = mapped_column(Text, nullable=False)
    tax_implications: Mapped[str] = mapped_column(Text, nullable=False)
    source_urls: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    data_freshness: Mapped[str] = mapped_column(Text, nullable=False)
    agent_consensus_summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_dedup_created", "dedup_key", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str | None] = mapped_column(String(20), ForeignKey("securities_master.ticker"))
    severity: Mapped[AlertSeverity] = mapped_column(SAEnum(AlertSeverity), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(60), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    why_it_matters: Mapped[str] = mapped_column(Text, nullable=False)
    action_required: Mapped[str] = mapped_column(Text, nullable=False)
    sent_via_telegram: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# --- F. India-US Tax Rules & Feedback ---


class TaxRule(Base):
    __tablename__ = "tax_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    rule_code: Mapped[str] = mapped_column(String(80), nullable=False)
    rule_name: Mapped[str] = mapped_column(String(255), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(30), nullable=False)
    financial_year: Mapped[str] = mapped_column(String(20), nullable=False)
    tax_regime: Mapped[str] = mapped_column(String(20), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    official_source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    official_source_url: Mapped[str] = mapped_column(Text, nullable=False)
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    unresolved_questions: Mapped[str | None] = mapped_column(Text)
    requires_ca_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class UserFeedback(Base):
    __tablename__ = "user_feedback"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recommendation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("recommendations.id"))
    feedback_type: Mapped[str] = mapped_column(String(50), nullable=False)
    user_note: Mapped[str] = mapped_column(Text, nullable=False)
    actual_action_taken: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# --- G. Agent Execution & Audit Trail ---


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[str] = mapped_column(String(60), nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(120))
    trigger: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[AgentExecutionStatus] = mapped_column(SAEnum(AgentExecutionStatus), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd_est: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0), nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text)
    data_gaps: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)


class AgentOutput(Base):
    __tablename__ = "agent_outputs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("agent_executions.id"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(60), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(120), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# --- H. Data Quality: Corporate Actions & Data Issues (added Phase 2) ---


class CorporateAction(Base):
    """Stock splits / reverse splits and other share-count-changing events.

    Trade reports do NOT contain corporate actions. Actions inferred by the reconciliation
    engine are stored as PROPOSED (epistemic `agent_assumption`) and are never applied to the
    ledger until CONFIRMED by the user or a verified data provider.
    """

    __tablename__ = "corporate_actions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ticker: Mapped[str] = mapped_column(String(20), ForeignKey("securities_master.ticker"), nullable=False)
    action_type: Mapped[str] = mapped_column(String(30), nullable=False)  # SPLIT | REVERSE_SPLIT
    # Shares multiply by ratio_new / ratio_old (e.g. 10-for-1 split: new=10, old=1;
    # 1-for-15 reverse split: new=1, old=15).
    ratio_new: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    ratio_old: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    # Exact ex-date is often unknown from trade data alone; store the bounding window.
    ex_date: Mapped[date | None] = mapped_column(Date)
    window_start: Mapped[date | None] = mapped_column(Date)
    window_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[CorporateActionStatus] = mapped_column(SAEnum(CorporateActionStatus), nullable=False)
    epistemic_type: Mapped[EpistemicType] = mapped_column(SAEnum(EpistemicType), nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(120))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DataIssue(Base):
    """Explicit, user-reviewable data discrepancies (never silently reconciled)."""

    __tablename__ = "data_issues"
    __table_args__ = (Index("ix_data_issues_key_status", "issue_key", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    issue_key: Mapped[str] = mapped_column(String(200), nullable=False)
    issue_code: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[AlertSeverity] = mapped_column(SAEnum(AlertSeverity), nullable=False)
    ticker: Mapped[str | None] = mapped_column(String(20))
    import_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("data_imports.id"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    status: Mapped[DataIssueStatus] = mapped_column(SAEnum(DataIssueStatus), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)
