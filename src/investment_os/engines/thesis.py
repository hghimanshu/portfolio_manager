"""Living Investment Thesis & Invalidation Tracker (stored in user_preferences).

Maintains a structured Bull Case, Bear Case, Invalidation Trigger, and Conviction level
for each holding so decisions stay thesis-driven rather than emotional.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.bot.tab_ui import MetricRow, TabbedAnswer
from investment_os.db.models import Holding, PortfolioSnapshot, UserPreference

PREF_KEY = "investment_theses"


class StockThesis(BaseModel):
    ticker: str
    conviction: str = "Medium"  # High | Medium | Low
    bull_case: str
    bear_case: str
    invalidation_trigger: str
    updated_at: str
    source: str = "user_or_ai"


def load_all_theses(db: Session) -> dict[str, StockThesis]:
    pref = db.query(UserPreference).filter_by(key=PREF_KEY).first()
    if pref is None or not isinstance(pref.value, dict):
        return {}
    out: dict[str, StockThesis] = {}
    for k, v in pref.value.items():
        if isinstance(v, dict):
            out[k.upper()] = StockThesis.model_validate(v)
    return out


def save_thesis(
    db: Session,
    ticker: str,
    *,
    bull_case: str,
    bear_case: str,
    invalidation_trigger: str,
    conviction: str = "Medium",
    source: str = "user_or_ai",
) -> StockThesis:
    sym = ticker.strip().upper()
    all_t = load_all_theses(db)
    entry = StockThesis(
        ticker=sym,
        conviction=conviction,
        bull_case=bull_case.strip(),
        bear_case=bear_case.strip(),
        invalidation_trigger=invalidation_trigger.strip(),
        updated_at=datetime.now(UTC).date().isoformat(),
        source=source,
    )
    all_t[sym] = entry
    payload = {k: v.model_dump(mode="json") for k, v in all_t.items()}
    pref = db.query(UserPreference).filter_by(key=PREF_KEY).first()
    if pref is None:
        db.add(UserPreference(key=PREF_KEY, value=payload))
    else:
        pref.value = payload
    db.commit()
    return entry


def build_thesis_tabbed_card(db: Session, thesis: StockThesis) -> TabbedAnswer:
    """Build a 3-tab living thesis card paired with current holding metrics."""
    snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    holding = (
        db.query(Holding).filter_by(snapshot_id=snap.id, ticker=thesis.ticker).first()
        if snap is not None
        else None
    )

    metrics: list[MetricRow] = [
        MetricRow(label="Conviction", value=thesis.conviction),
        MetricRow(label="Last Reviewed", value=thesis.updated_at),
    ]
    if holding is not None:
        mv = holding.market_value_usd or Decimal(0)
        pnl = holding.unrealised_pnl_usd or Decimal(0)
        metrics.append(MetricRow(label="Current Value", value=f"${mv:,.2f}"))
        metrics.append(MetricRow(label="Unrealised P&L", value=f"${pnl:+,.2f}"))

    return TabbedAnswer(
        title=f"💠 Living Thesis · {thesis.ticker}",
        tldr=f"Conviction: {thesis.conviction} · Updated {thesis.updated_at}",
        summary_bullets=[
            f"Bull Case: {thesis.bull_case}",
            f"Bear Case: {thesis.bear_case}",
        ],
        metrics=metrics,
        next_steps=[
            f"Invalidation Trigger: {thesis.invalidation_trigger}",
            f"Update anytime with /thesis_set {thesis.ticker} <trigger>",
        ],
        tab_labels={
            "summary": "💠 Thesis",
            "numbers": "📊 Position",
            "steps": "⚠️ Invalidation",
        },
    )
