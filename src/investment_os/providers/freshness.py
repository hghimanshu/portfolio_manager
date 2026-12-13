"""Data freshness SLA checks for market prices and FX rates."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import FxRate, MarketPrice, SecurityMaster

DEFAULT_PRICE_MAX_AGE_HOURS = 24
DEFAULT_FX_MAX_AGE_HOURS = 48


class TickerFreshness(BaseModel):
    ticker: str
    status: str  # FRESH | STALE | MISSING
    last_price_timestamp: datetime | None = None
    last_fetched_at: datetime | None = None
    source_name: str | None = None
    age_hours: float | None = None


class FreshnessReport(BaseModel):
    checked_at: datetime
    tickers: list[TickerFreshness] = Field(default_factory=list)
    fx_status: str  # FRESH | STALE | MISSING
    fx_last_fetched_at: datetime | None = None
    has_stale_or_missing: bool = False


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def check_data_freshness(
    db: Session,
    now: datetime | None = None,
    price_max_age_hours: int = DEFAULT_PRICE_MAX_AGE_HOURS,
    fx_max_age_hours: int = DEFAULT_FX_MAX_AGE_HOURS,
) -> FreshnessReport:
    """Evaluate freshness of Phase 1 universe market prices and USD/INR FX rates."""
    ref_now = _ensure_utc(now or datetime.now(UTC))
    price_cutoff = ref_now - timedelta(hours=price_max_age_hours)
    fx_cutoff = ref_now - timedelta(hours=fx_max_age_hours)

    universe = (
        db.query(SecurityMaster)
        .filter_by(in_phase1_universe=True, is_active=True)
        .order_by(SecurityMaster.ticker.asc())
        .all()
    )

    ticker_reports: list[TickerFreshness] = []
    any_bad = False

    for sec in universe:
        latest = (
            db.query(MarketPrice)
            .filter_by(ticker=sec.ticker)
            .order_by(MarketPrice.fetched_at.desc())
            .first()
        )
        if latest is None:
            ticker_reports.append(TickerFreshness(ticker=sec.ticker, status="MISSING"))
            any_bad = True
            continue

        fetched = _ensure_utc(latest.fetched_at)
        age_h = round((ref_now - fetched).total_seconds() / 3600, 2)
        status = "FRESH" if fetched >= price_cutoff else "STALE"
        if status != "FRESH":
            any_bad = True
        ticker_reports.append(
            TickerFreshness(
                ticker=sec.ticker,
                status=status,
                last_price_timestamp=_ensure_utc(latest.price_timestamp),
                last_fetched_at=fetched,
                source_name=latest.source_name,
                age_hours=age_h,
            )
        )

    latest_fx = (
        db.query(FxRate)
        .filter_by(pair="USD/INR")
        .order_by(FxRate.fetched_at.desc())
        .first()
    )
    if latest_fx is None:
        fx_status = "MISSING"
        fx_fetched = None
        any_bad = True
    else:
        fx_fetched = _ensure_utc(latest_fx.fetched_at)
        fx_status = "FRESH" if fx_fetched >= fx_cutoff else "STALE"
        if fx_status != "FRESH":
            any_bad = True

    return FreshnessReport(
        checked_at=ref_now,
        tickers=ticker_reports,
        fx_status=fx_status,
        fx_last_fetched_at=fx_fetched,
        has_stale_or_missing=any_bad,
    )
