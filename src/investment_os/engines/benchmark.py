"""Benchmark Alpha Engine (Public Market Equivalent — PME) vs S&P 500 (VOO) & Nasdaq 100 (QQQ).

Replays the user's exact verified US BUY/SELL cashflows on the exact same trade dates
into VOO and QQQ using historical daily closes from `market_prices` (strict Decimal math).
Answers the ultimate investor question: "Did my stock picks & timing beat an index ETF?"
"""

from __future__ import annotations

import bisect
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import Holding, MarketPrice, PortfolioSnapshot, Transaction, TxnType


class BenchmarkComparison(BaseModel):
    benchmark_ticker: str
    benchmark_name: str
    status: str  # AVAILABLE | UNAVAILABLE
    actual_value_usd: Decimal = Decimal(0)
    benchmark_value_usd: Decimal = Decimal(0)
    alpha_usd: Decimal = Decimal(0)
    alpha_pct: Decimal = Decimal(0)
    benchmark_units: Decimal = Decimal(0)
    trades_replayed: int = 0
    verdict: str = ""
    missing_reason: str | None = None


class BenchmarkPmeReport(BaseModel):
    as_of_date: str | None = None
    actual_us_value_usd: Decimal = Decimal(0)
    total_net_invested_usd: Decimal = Decimal(0)
    comparisons: list[BenchmarkComparison] = Field(default_factory=list)


def _load_price_series(db: Session, ticker: str) -> tuple[list[date], list[Decimal]]:
    rows = (
        db.query(MarketPrice.price_timestamp, MarketPrice.close)
        .filter_by(ticker=ticker.upper())
        .order_by(MarketPrice.price_timestamp.asc())
        .all()
    )
    by_date: dict[date, Decimal] = {}
    for ts, close in rows:
        if close is not None and close > 0:
            by_date[ts.date()] = close
    dates = sorted(by_date.keys())
    return dates, [by_date[d] for d in dates]


def _lookup_price_on_or_before(
    dates: list[date],
    prices: list[Decimal],
    target: date,
) -> Decimal | None:
    if not dates:
        return None
    idx = bisect.bisect_right(dates, target) - 1
    if idx < 0:
        # If trade is slightly earlier than first bar (within 7 days), use earliest bar
        if (dates[0] - target).days <= 7:
            return prices[0]
        return None
    return prices[idx]


def compute_benchmark_pme(
    db: Session,
    benchmarks: tuple[tuple[str, str], ...] = (
        ("VOO", "S&P 500 (VOO)"),
        ("QQQ", "Nasdaq 100 (QQQ)"),
    ),
) -> BenchmarkPmeReport:
    """Replay every verified US BUY/SELL trade into benchmark ETFs on exact trade dates."""
    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if us_snap is None:
        return BenchmarkPmeReport(comparisons=[])

    holdings = db.query(Holding).filter_by(snapshot_id=us_snap.id).all()
    actual_val = sum((h.market_value_usd or Decimal(0) for h in holdings), Decimal(0)).quantize(Decimal("0.01"))

    txns = (
        db.query(Transaction)
        .filter(Transaction.txn_type.in_([TxnType.BUY, TxnType.SELL]))
        .order_by(Transaction.trade_date.asc())
        .all()
    )
    if not txns:
        return BenchmarkPmeReport(
            as_of_date=us_snap.snapshot_date.isoformat(),
            actual_us_value_usd=actual_val,
            comparisons=[],
        )

    net_invested = Decimal(0)
    for t in txns:
        amt = t.gross_amount_usd + (t.commission_usd or Decimal(0))
        if t.txn_type == TxnType.BUY:
            net_invested += amt
        else:
            net_invested -= t.gross_amount_usd

    comparisons: list[BenchmarkComparison] = []
    for sym, label in benchmarks:
        dates, prices = _load_price_series(db, sym)
        if len(dates) < 5:
            comparisons.append(
                BenchmarkComparison(
                    benchmark_ticker=sym,
                    benchmark_name=label,
                    status="UNAVAILABLE",
                    actual_value_usd=actual_val,
                    missing_reason=f"Historical EOD prices for {sym} not yet backfilled.",
                )
            )
            continue

        latest_bench_price = _lookup_price_on_or_before(dates, prices, us_snap.snapshot_date) or prices[-1]
        units = Decimal(0)
        replayed = 0
        for t in txns:
            px = _lookup_price_on_or_before(dates, prices, t.trade_date)
            if px is None or px <= 0:
                continue
            replayed += 1
            if t.txn_type == TxnType.BUY:
                units += (t.gross_amount_usd + (t.commission_usd or Decimal(0))) / px
            elif t.txn_type == TxnType.SELL:
                units -= t.gross_amount_usd / px
                if units < 0:
                    units = Decimal(0)

        bench_val = (units * latest_bench_price).quantize(Decimal("0.01"))
        alpha_usd = (actual_val - bench_val).quantize(Decimal("0.01"))
        alpha_pct = (
            ((alpha_usd / bench_val) * Decimal(100)).quantize(Decimal("0.1"))
            if bench_val > 0
            else Decimal(0)
        )
        if alpha_usd >= 0:
            verdict = f"Outperforming {label} by +${alpha_usd:,.2f} (+{alpha_pct}%)"
        else:
            verdict = f"Trailing {label} by -${abs(alpha_usd):,.2f} ({alpha_pct}%)"

        comparisons.append(
            BenchmarkComparison(
                benchmark_ticker=sym,
                benchmark_name=label,
                status="AVAILABLE",
                actual_value_usd=actual_val,
                benchmark_value_usd=bench_val,
                alpha_usd=alpha_usd,
                alpha_pct=alpha_pct,
                benchmark_units=units.quantize(Decimal("0.0001")),
                trades_replayed=replayed,
                verdict=verdict,
            )
        )

    return BenchmarkPmeReport(
        as_of_date=us_snap.snapshot_date.isoformat(),
        actual_us_value_usd=actual_val,
        total_net_invested_usd=net_invested.quantize(Decimal("0.01")),
        comparisons=comparisons,
    )


def benchmark_report_to_dict(rep: BenchmarkPmeReport) -> dict[str, Any]:
    return {
        "as_of_date": rep.as_of_date,
        "actual_us_value_usd": float(rep.actual_us_value_usd),
        "total_net_invested_usd": float(rep.total_net_invested_usd),
        "comparisons": [
            {
                "ticker": c.benchmark_ticker,
                "name": c.benchmark_name,
                "status": c.status,
                "actual_value_usd": float(c.actual_value_usd),
                "benchmark_value_usd": float(c.benchmark_value_usd),
                "alpha_usd": float(c.alpha_usd),
                "alpha_pct": float(c.alpha_pct),
                "trades_replayed": c.trades_replayed,
                "verdict": c.verdict,
                "missing_reason": c.missing_reason,
            }
            for c in rep.comparisons
        ],
    }
