"""Pre- & Post-Earnings Briefing Engine for held US equities."""

from __future__ import annotations

import contextlib
import hashlib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.bot.tab_ui import MetricRow, TabbedAnswer
from investment_os.core.config import Settings
from investment_os.db.models import Alert, AlertSeverity, Holding, PortfolioSnapshot
from investment_os.providers.base import ProviderError
from investment_os.providers.market.finnhub import FinnhubProvider


class UpcomingEarningsItem(BaseModel):
    ticker: str
    report_date: date
    days_away: int
    eps_estimate: str | None = None
    revenue_estimate: str | None = None
    position_value_usd: Decimal = Decimal(0)
    unrealised_pnl_usd: Decimal = Decimal(0)
    portfolio_weight_pct: Decimal = Decimal(0)


def fetch_upcoming_held_earnings(
    db: Session,
    settings: Settings,
    *,
    days_ahead: int = 30,
) -> list[UpcomingEarningsItem]:
    """Return upcoming earnings dates for currently held US tickers paired with position risk."""
    snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if snap is None or not settings.finnhub_api_key:
        return []

    holdings = db.query(Holding).filter_by(snapshot_id=snap.id).all()
    if not holdings:
        return []
    total_mv = sum((h.market_value_usd or Decimal(0) for h in holdings), Decimal(0))
    by_ticker = {h.ticker.upper(): h for h in holdings}

    today = datetime.now(UTC).date()
    to_date = today + timedelta(days=days_ahead)
    fh = FinnhubProvider(settings.finnhub_api_key)

    items: list[UpcomingEarningsItem] = []
    with contextlib.suppress(ProviderError, Exception):
        cal = fh.get_earnings_calendar(today.isoformat(), to_date.isoformat())
        for ev in cal:
            sym = str(ev.get("symbol", "")).upper()
            if sym not in by_ticker:
                continue
            dt_str = str(ev.get("date", ""))
            try:
                rep_dt = date.fromisoformat(dt_str)
            except ValueError:
                continue
            h = by_ticker[sym]
            mv = h.market_value_usd or Decimal(0)
            wt = ((mv / total_mv) * Decimal(100)).quantize(Decimal("0.1")) if total_mv > 0 else Decimal(0)
            eps_est = ev.get("epsEstimate")
            rev_est = ev.get("revenueEstimate")
            items.append(
                UpcomingEarningsItem(
                    ticker=sym,
                    report_date=rep_dt,
                    days_away=(rep_dt - today).days,
                    eps_estimate=f"${eps_est}" if eps_est is not None else None,
                    revenue_estimate=(
                        f"${Decimal(str(rev_est)) / Decimal(1_000_000_000):.2f}B"
                        if rev_est is not None
                        else None
                    ),
                    position_value_usd=mv,
                    unrealised_pnl_usd=h.unrealised_pnl_usd or Decimal(0),
                    portfolio_weight_pct=wt,
                )
            )

    items.sort(key=lambda x: x.report_date)
    return items


def build_earnings_brief_card(items: list[UpcomingEarningsItem]) -> TabbedAnswer:
    """Render a crisp 3-tab Pre-Earnings Briefing card for held stocks."""
    if not items:
        return TabbedAnswer(
            title="💠 Earnings Briefing",
            tldr="No held US stocks report earnings in the next 30 days.",
            summary_bullets=[
                "Your portfolio has no imminent earnings event risk this month.",
                "Run /earnings_brief anytime before earnings season kicks off.",
            ],
        )

    nxt = items[0]
    bullets = [
        f"{it.ticker} reports on {it.report_date.isoformat()} ({it.days_away}d away) — {it.portfolio_weight_pct}% of US portfolio."
        for it in items[:4]
    ]
    metrics = [
        MetricRow(
            label=f"{it.ticker} ({it.report_date.isoformat()})",
            value=f"${it.position_value_usd:,.0f} ({it.portfolio_weight_pct}%) · Est EPS {it.eps_estimate or 'N/A'}",
        )
        for it in items[:5]
    ]
    steps = [
        f"Review your living thesis before {nxt.ticker} reports: /thesis {nxt.ticker}",
        "Avoid impulsive pre-earnings leverage or emotional post-print trades.",
        "Check tax impact with /simulate SELL before trimming any winner.",
    ]
    return TabbedAnswer(
        title="💠 Pre-Earnings Briefing",
        tldr=f"Next up: {nxt.ticker} in {nxt.days_away} day(s) ({nxt.portfolio_weight_pct}% position weight).",
        summary_bullets=bullets,
        metrics=metrics,
        next_steps=steps,
        tab_labels={
            "summary": "💠 Calendar",
            "numbers": "📊 Exposure",
            "steps": "✅ Prep",
        },
    )


def queue_imminent_earnings_alerts(db: Session, settings: Settings) -> int:
    """Create 1-time deduplicated alerts for held stocks reporting within 48 hours."""
    items = fetch_upcoming_held_earnings(db, settings, days_ahead=2)
    created = 0
    for it in items:
        dedup_key = hashlib.sha256(f"EARNINGS_48H|{it.ticker}|{it.report_date.isoformat()}".encode()).hexdigest()
        if db.query(Alert).filter_by(dedup_key=dedup_key).first() is not None:
            continue
        db.add(
            Alert(
                dedup_key=dedup_key,
                severity=AlertSeverity.HIGH,
                alert_type="earnings_prebrief",
                ticker=it.ticker,
                title=f"Earnings in {it.days_away}d: {it.ticker} ({it.portfolio_weight_pct}% weight)",
                why_it_matters=(
                    f"{it.ticker} reports on {it.report_date.isoformat()}. "
                    f"Position: ${it.position_value_usd:,.2f} (P&L ${it.unrealised_pnl_usd:+,.2f}). "
                    f"Est EPS: {it.eps_estimate or 'N/A'}."
                ),
                action_required=f"Run /thesis {it.ticker} and /earnings_brief to prepare.",
            )
        )
        created += 1
    if created:
        db.commit()
    return created
