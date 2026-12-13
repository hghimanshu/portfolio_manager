"""Deterministic Phase 9+ analytics: Goal Trajectory, Trade Simulator, Tax-Loss Harvesting, US Estate Tax & Split Confirmation."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AuditLog,
    CorporateAction,
    CorporateActionStatus,
    DataIssue,
    DataIssueStatus,
    EpistemicType,
    FxRate,
    Holding,
    InvestorProfile,
    PortfolioSnapshot,
    SecurityMaster,
    Transaction,
    TxnType,
)
from investment_os.engines.multi_asset import evaluate_multi_asset_allocation
from investment_os.engines.portfolio import reconcile_latest_snapshot
from investment_os.engines.risk import challenge_proposed_buy

US_ESTATE_TAX_THRESHOLD_USD = Decimal(60000)


class GoalProjection(BaseModel):
    current_net_worth_inr: Decimal
    monthly_sip_inr: Decimal
    target_inr: Decimal
    target_year: int
    years_left: Decimal
    projected_12pct_inr: Decimal
    projected_15pct_inr: Decimal
    projected_18pct_inr: Decimal
    required_monthly_sip_at_15pct_inr: Decimal
    note: str


class TradeSimulation(BaseModel):
    side: Literal["BUY", "SELL"]
    ticker: str
    amount_or_qty: Decimal
    current_mv_usd: Decimal
    projected_weight_pct: Decimal
    risk_challenged: bool
    risk_note: str
    tax_note: str


class HarvestCandidate(BaseModel):
    ticker: str
    unrealised_loss_usd: Decimal
    unrealised_loss_inr: Decimal
    market_value_usd: Decimal


class TaxHarvestReport(BaseModel):
    usd_inr_rate: Decimal
    total_harvestable_loss_usd: Decimal
    total_harvestable_loss_inr: Decimal
    candidates: list[HarvestCandidate] = Field(default_factory=list)
    note: str


class UsEstateTaxReport(BaseModel):
    us_situs_value_usd: Decimal
    threshold_usd: Decimal = US_ESTATE_TAX_THRESHOLD_USD
    used_pct: Decimal
    headroom_usd: Decimal
    risk_level: Literal["LOW", "WATCH", "HIGH"]
    guidance: str


def _future_value(pv: float, pmt_monthly: float, annual_rate: float, years: float) -> Decimal:
    r_m = annual_rate / 12.0
    n = max(1, round(years * 12))
    fv_pv = pv * ((1.0 + r_m) ** n)
    fv_sip = pmt_monthly * (((1.0 + r_m) ** n - 1.0) / r_m)
    return Decimal(str(round(fv_pv + fv_sip)))


def evaluate_goal_trajectory(db: Session, today: date | None = None) -> GoalProjection:
    """Project ₹5 Cr (2030) goal trajectory from tracked/profile net worth + monthly SIP."""
    ref = today or date.today()
    ma = evaluate_multi_asset_allocation(db)

    goal_row = db.query(InvestorProfile).filter_by(field_key="investment_goal").first()
    target_inr = Decimal(str(goal_row.field_value.get("target_inr", 50000000))) if goal_row else Decimal(50000000)
    target_year = int(goal_row.field_value.get("target_year", 2030)) if goal_row else 2030

    sip_row = db.query(InvestorProfile).filter_by(field_key="monthly_investable_inr").first()
    monthly_sip = Decimal(str(sip_row.field_value.get("value", 50000))) if sip_row else Decimal(50000)

    approx_row = db.query(InvestorProfile).filter_by(field_key="approx_total_portfolio_inr").first()
    approx_total = Decimal(str(approx_row.field_value.get("value", 3000000))) if approx_row else Decimal(3000000)

    # Use tracked multi-asset net worth if larger than profile estimate, otherwise profile total
    base_nw = max(ma.total_net_worth_inr, approx_total)
    years_left = max(Decimal("0.5"), Decimal(str(round((date(target_year, 12, 31) - ref).days / 365.25, 2))))

    yf = float(years_left)
    pv = float(base_nw)
    pmt = float(monthly_sip)
    p12 = _future_value(pv, pmt, 0.12, yf)
    p15 = _future_value(pv, pmt, 0.15, yf)
    p18 = _future_value(pv, pmt, 0.18, yf)

    # Required monthly SIP at 15% CAGR to hit target_inr
    r_m = 0.15 / 12.0
    n = max(1, round(yf * 12))
    shortfall = max(0.0, float(target_inr) - pv * ((1.0 + r_m) ** n))
    req_sip = Decimal(str(round(shortfall * r_m / (((1.0 + r_m) ** n) - 1.0))))

    return GoalProjection(
        current_net_worth_inr=base_nw,
        monthly_sip_inr=monthly_sip,
        target_inr=target_inr,
        target_year=target_year,
        years_left=years_left,
        projected_12pct_inr=p12,
        projected_15pct_inr=p15,
        projected_18pct_inr=p18,
        required_monthly_sip_at_15pct_inr=req_sip,
        note=(
            f"Base net worth uses ₹{base_nw:,} (tracked US+India vs profile ₹30L). "
            "Increase SIP annually or add Indian assets via /assets for exact tracking."
        ),
    )


def simulate_trade(
    db: Session,
    side: Literal["BUY", "SELL"],
    ticker: str,
    amount_or_qty: Decimal,
    today: date | None = None,
) -> TradeSimulation:
    """Preview concentration & Indian FIFO STCG/LTCG impact before executing manually."""
    sym = ticker.strip().upper()
    ref = today or date.today()
    latest = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if latest is None or not latest.total_value_usd:
        return TradeSimulation(
            side=side,
            ticker=sym,
            amount_or_qty=amount_or_qty,
            current_mv_usd=Decimal(0),
            projected_weight_pct=Decimal(0),
            risk_challenged=True,
            risk_note="No holdings snapshot loaded.",
            tax_note="Unavailable without snapshot.",
        )

    existing = db.query(Holding).filter_by(snapshot_id=latest.id, ticker=sym).first()
    cur_mv = existing.market_value_usd if (existing and existing.market_value_usd) else Decimal(0)

    if side == "BUY":
        res = challenge_proposed_buy(db, sym, amount_or_qty)
        return TradeSimulation(
            side="BUY",
            ticker=sym,
            amount_or_qty=amount_or_qty,
            current_mv_usd=cur_mv,
            projected_weight_pct=Decimal(str(res["projected_weight_pct"])),
            risk_challenged=bool(res["challenged"]),
            risk_note=str(res["reason"]),
            tax_note="Buying creates a new FIFO tax lot (24-month holding period for foreign equity LTCG; verify FY rules).",
        )

    # SELL: treat amount_or_qty as USD value to trim (or cap at cur_mv)
    sell_usd = min(amount_or_qty, cur_mv)
    new_mv = max(Decimal(0), cur_mv - sell_usd)
    new_total = max(Decimal(1), latest.total_value_usd - sell_usd)
    proj_pct = ((new_mv / new_total) * Decimal(100)).quantize(Decimal("0.01"))

    buys = (
        db.query(Transaction)
        .filter_by(ticker=sym, txn_type=TxnType.BUY)
        .order_by(Transaction.trade_date.asc())
        .all()
    )
    ltcg_lots = sum(1 for b in buys if (ref - b.trade_date).days >= 730)
    stcg_lots = len(buys) - ltcg_lots
    near_ltcg = [b for b in buys if 670 <= (ref - b.trade_date).days < 730]

    if near_ltcg:
        days_to_wait = 730 - (ref - near_ltcg[0].trade_date).days
        tax_note = (
            f"FIFO check: {ltcg_lots} LTCG lot(s) (>=24m), {stcg_lots} STCG lot(s). "
            f"Tip: a lot crosses 24 months in ~{days_to_wait} day(s) — verify with CA before selling!"
        )
    else:
        tax_note = (
            f"FIFO check: {ltcg_lots} LTCG lot(s) (>=24m), {stcg_lots} STCG lot(s) (<24m, slab-taxed). "
            "Convert INR gain using SBI TTBR (Rule 115) and confirm with CA."
        )

    return TradeSimulation(
        side="SELL",
        ticker=sym,
        amount_or_qty=sell_usd,
        current_mv_usd=cur_mv,
        projected_weight_pct=proj_pct,
        risk_challenged=False,
        risk_note=f"Trimming ${sell_usd:,.2f} reduces {sym} weight to {proj_pct}% of portfolio.",
        tax_note=tax_note,
    )


def scan_tax_loss_harvesting(
    db: Session, fallback_usd_inr: Decimal = Decimal("92.42")
) -> TaxHarvestReport:
    """Identify unrealized losing positions for potential March-31 Indian tax-loss harvesting."""
    latest = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    fx = db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.rate_date.desc()).first()
    rate = fx.rate if fx else fallback_usd_inr

    if latest is None:
        return TaxHarvestReport(
            usd_inr_rate=rate,
            total_harvestable_loss_usd=Decimal(0),
            total_harvestable_loss_inr=Decimal(0),
            note="No holdings snapshot loaded.",
        )

    holdings = (
        db.query(Holding)
        .filter_by(snapshot_id=latest.id)
        .order_by(Holding.unrealised_pnl_usd.asc())
        .all()
    )
    candidates: list[HarvestCandidate] = []
    tot_usd = Decimal(0)
    for h in holdings:
        if h.unrealised_pnl_usd is not None and h.unrealised_pnl_usd < Decimal(-25):
            loss_usd = abs(h.unrealised_pnl_usd).quantize(Decimal("0.01"))
            loss_inr = (loss_usd * rate).quantize(Decimal(1))
            candidates.append(
                HarvestCandidate(
                    ticker=h.ticker,
                    unrealised_loss_usd=loss_usd,
                    unrealised_loss_inr=loss_inr,
                    market_value_usd=(h.market_value_usd or Decimal(0)).quantize(Decimal("0.01")),
                )
            )
            tot_usd += loss_usd

    tot_inr = (tot_usd * rate).quantize(Decimal(1))
    return TaxHarvestReport(
        usd_inr_rate=rate,
        total_harvestable_loss_usd=tot_usd,
        total_harvestable_loss_inr=tot_inr,
        candidates=candidates,
        note=(
            "Indian IT rules allow offsetting booked capital losses against gains and carrying forward "
            "up to 8 Assessment Years (if ITR is filed before due date). Confirm STCL vs LTCL rules with CA."
        ),
    )


def evaluate_us_estate_tax(db: Session) -> UsEstateTaxReport:
    """Measure US-situs equity/ETF exposure against the $60,000 NRA US estate tax threshold."""
    latest = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    val = (latest.total_value_usd or Decimal(0)).quantize(Decimal("0.01")) if latest else Decimal(0)
    used_pct = ((val / US_ESTATE_TAX_THRESHOLD_USD) * Decimal(100)).quantize(Decimal("0.1"))
    headroom = max(Decimal(0), US_ESTATE_TAX_THRESHOLD_USD - val).quantize(Decimal("0.01"))

    if val >= Decimal(50000):
        level: Literal["LOW", "WATCH", "HIGH"] = "HIGH"
        guidance = "Approaching/above $60k NRA threshold! Consult a cross-border tax advisor & consider Ireland-domiciled UCITS ETFs."
    elif val >= Decimal(35000):
        level = "WATCH"
        guidance = "Mid-way to $60k limit. Plan future US SIPs with Ireland UCITS ETFs (CSPX/VWRA) if crossing $60k."
    else:
        level = "LOW"
        guidance = f"Well below the $60,000 NRA threshold (${headroom:,.0f} headroom remaining)."

    return UsEstateTaxReport(
        us_situs_value_usd=val,
        used_pct=used_pct,
        headroom_usd=headroom,
        risk_level=level,
        guidance=guidance,
    )


KNOWN_HISTORICAL_SPLITS: list[tuple[str, str, Decimal, Decimal, date, str]] = [
    ("NVDA", "SPLIT", Decimal(10), Decimal(1), date(2024, 6, 10), "NVIDIA 10-for-1 split (Jun 2024)"),
    ("GSAT", "REVERSE_SPLIT", Decimal(1), Decimal(15), date(2025, 2, 10), "Globalstar 1-for-15 reverse split (Feb 2025)"),
    ("TQQQ", "SPLIT", Decimal(2), Decimal(1), date(2025, 11, 20), "ProShares TQQQ 2-for-1 split (Nov 2025)"),
    ("USD", "SPLIT", Decimal(2), Decimal(1), date(2024, 11, 20), "ProShares USD 2-for-1 split (Nov 2024)"),
    ("USD", "SPLIT", Decimal(2), Decimal(1), date(2025, 11, 15), "ProShares USD 2-for-1 split (Nov 2025)"),
]


def confirm_known_splits(db: Session, actor: str) -> dict[str, int]:
    """User-approved confirmation of the 5 known historical splits & auto-resolve matched issues."""
    now = datetime.now(UTC)
    confirmed_added = 0

    for ticker, action_type, r_new, r_old, ex_dt, desc in KNOWN_HISTORICAL_SPLITS:
        if db.get(SecurityMaster, ticker) is None:
            continue
        existing = (
            db.query(CorporateAction)
            .filter_by(ticker=ticker, ex_date=ex_dt, status=CorporateActionStatus.CONFIRMED)
            .first()
        )
        if existing is None:
            db.add(
                CorporateAction(
                    ticker=ticker,
                    action_type=action_type,
                    ratio_new=r_new,
                    ratio_old=r_old,
                    ex_date=ex_dt,
                    status=CorporateActionStatus.CONFIRMED,
                    epistemic_type=EpistemicType.USER_PROVIDED,
                    source_name="user_confirmed_split",
                    evidence={"description": desc},
                    decided_by=actor,
                    decided_at=now,
                )
            )
            confirmed_added += 1

    # Mark old PROPOSED actions for these tickers as resolved/rejected so they don't duplicate
    proposed = (
        db.query(CorporateAction)
        .filter(
            CorporateAction.ticker.in_(["NVDA", "GSAT", "TQQQ", "USD"]),
            CorporateAction.status == CorporateActionStatus.PROPOSED,
        )
        .all()
    )
    for p in proposed:
        p.status = CorporateActionStatus.REJECTED
        p.decided_by = actor
        p.decided_at = now

    db.commit()

    # Re-reconcile and auto-resolve any QUANTITY_MISMATCH that now matches!
    summary = reconcile_latest_snapshot(db, persist_findings=False)
    matched_tickers = {r.ticker for r in summary.reconciliation if r.status == "MATCHED"}
    resolved_issues = 0
    for issue in db.query(DataIssue).filter_by(issue_code="QUANTITY_MISMATCH", status=DataIssueStatus.OPEN).all():
        if issue.ticker in matched_tickers:
            issue.status = DataIssueStatus.RESOLVED
            issue.resolved_at = now
            issue.resolution_note = "Resolved after user confirmed historical splits."
            resolved_issues += 1

    db.add(
        AuditLog(
            actor=actor,
            action="confirm_known_splits",
            entity_type="corporate_actions",
            entity_id="batch_splits",
            details={"confirmed_added": confirmed_added, "resolved_issues": resolved_issues},
        )
    )
    db.commit()
    return {"confirmed_added": confirmed_added, "resolved_issues": resolved_issues}
