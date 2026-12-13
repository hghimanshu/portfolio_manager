"""Deterministic portfolio reconciliation and summary engine.

Strict epistemic rules:
- Never infers live holdings from historical buy transactions when no holdings snapshot exists.
- Applies ONLY CONFIRMED corporate actions to ledger quantities.
- Surfaces price discontinuities as PROPOSED corporate actions (never auto-applied).
- Labels XIRR as UNAVAILABLE until complete cash-flow/dividend/LRS history is provided.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AlertSeverity,
    CorporateAction,
    CorporateActionStatus,
    DataIssue,
    DataIssueStatus,
    EpistemicType,
    Holding,
    PortfolioSnapshot,
    SecurityMaster,
    Transaction,
    TxnType,
)

# Quantities differing by <= 1e-6 shares are floating-point rounding noise in broker exports.
QTY_MISMATCH_TOLERANCE = Decimal("0.000001")

# Consecutive-trade price ratio thresholds suggesting a possible split or reverse split.
SPLIT_JUMP_HIGH = Decimal("1.70")
SPLIT_JUMP_LOW = Decimal("0.55")


class TickerReconciliation(BaseModel):
    ticker: str
    ledger_qty: Decimal
    snapshot_qty: Decimal | None
    diff_qty: Decimal | None
    status: str  # MATCHED | MISMATCH | NO_SNAPSHOT | CLOSED
    in_phase1_universe: bool
    is_leveraged: bool


class PortfolioSummary(BaseModel):
    snapshot_available: bool
    snapshot_date: date | None = None
    total_market_value_usd: Decimal | None = None
    positions_count: int = 0
    xirr_status: str = "UNAVAILABLE"
    xirr_reason: str = (
        "Complete cash-flow series (LRS remittances, cash balances, dividends, and any "
        "unreported transfers) is not yet confirmed."
    )
    reconciliation: list[TickerReconciliation] = Field(default_factory=list)
    open_issues_count: int = 0
    proposed_corporate_actions_count: int = 0


def compute_ledger_quantities(db: Session) -> dict[str, Decimal]:
    """Compute net share quantities per ticker from transactions + CONFIRMED corporate actions."""
    txns = (
        db.query(Transaction)
        .order_by(Transaction.trade_date.asc(), Transaction.created_at.asc())
        .all()
    )
    confirmed_actions = (
        db.query(CorporateAction)
        .filter_by(status=CorporateActionStatus.CONFIRMED)
        .order_by(CorporateAction.ex_date.asc())
        .all()
    )
    actions_by_ticker: dict[str, list[CorporateAction]] = defaultdict(list)
    for act in confirmed_actions:
        if act.ex_date is not None:
            actions_by_ticker[act.ticker].append(act)

    qty: dict[str, Decimal] = defaultdict(Decimal)
    for t in txns:
        delta = t.quantity if t.txn_type == TxnType.BUY else -t.quantity if t.txn_type == TxnType.SELL else Decimal(0)
        for act in actions_by_ticker.get(t.ticker, []):
            if act.ex_date is not None and t.trade_date < act.ex_date:
                delta = delta * (act.ratio_new / act.ratio_old)
        qty[t.ticker] += delta
    return dict(qty)


def detect_split_candidates(db: Session, ticker: str) -> list[dict[str, Any]]:
    """Detect consecutive-trade price jumps suggesting a possible split/reverse split."""
    txns = (
        db.query(Transaction)
        .filter_by(ticker=ticker)
        .order_by(Transaction.trade_date.asc())
        .all()
    )
    candidates: list[dict[str, Any]] = []
    prev: Transaction | None = None
    for t in txns:
        if prev is not None and prev.price_usd > 0:
            ratio = t.price_usd / prev.price_usd
            if ratio >= SPLIT_JUMP_HIGH or ratio <= SPLIT_JUMP_LOW:
                candidates.append(
                    {
                        "ticker": ticker,
                        "window_start": prev.trade_date.isoformat(),
                        "window_end": t.trade_date.isoformat(),
                        "prev_price_usd": str(prev.price_usd),
                        "next_price_usd": str(t.price_usd),
                        "price_ratio": str(ratio.quantize(Decimal("0.001"))),
                    }
                )
        prev = t
    return candidates


def reconcile_latest_snapshot(db: Session, persist_findings: bool = True) -> PortfolioSummary:
    """Reconcile transaction ledger against the latest Holdings Report snapshot."""
    ledger = compute_ledger_quantities(db)
    latest_snapshot = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )

    securities = {s.ticker: s for s in db.query(SecurityMaster).all()}

    if latest_snapshot is None:
        recs = [
            TickerReconciliation(
                ticker=t,
                ledger_qty=q,
                snapshot_qty=None,
                diff_qty=None,
                status="NO_SNAPSHOT",
                in_phase1_universe=securities[t].in_phase1_universe if t in securities else False,
                is_leveraged=securities[t].is_leveraged if t in securities else False,
            )
            for t, q in sorted(ledger.items())
            if abs(q) > QTY_MISMATCH_TOLERANCE
        ]
        return PortfolioSummary(
            snapshot_available=False,
            reconciliation=recs,
            open_issues_count=db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count(),
            proposed_corporate_actions_count=db.query(CorporateAction)
            .filter_by(status=CorporateActionStatus.PROPOSED)
            .count(),
        )

    holdings_rows = db.query(Holding).filter_by(snapshot_id=latest_snapshot.id).all()
    snap_qty = {h.ticker: h.quantity for h in holdings_rows}
    all_tickers = sorted(set(ledger.keys()) | set(snap_qty.keys()))

    recs: list[TickerReconciliation] = []
    for ticker in all_tickers:
        l_qty = ledger.get(ticker, Decimal(0))
        s_qty = snap_qty.get(ticker)
        sec = securities.get(ticker)

        if s_qty is None:
            if abs(l_qty) <= QTY_MISMATCH_TOLERANCE:
                status = "CLOSED"
                diff = Decimal(0)
            else:
                status = "MISMATCH"
                diff = -l_qty
        else:
            diff = s_qty - l_qty
            status = "MATCHED" if abs(diff) <= QTY_MISMATCH_TOLERANCE else "MISMATCH"

        recs.append(
            TickerReconciliation(
                ticker=ticker,
                ledger_qty=l_qty,
                snapshot_qty=s_qty,
                diff_qty=diff,
                status=status,
                in_phase1_universe=sec.in_phase1_universe if sec else False,
                is_leveraged=sec.is_leveraged if sec else False,
            )
        )

        if status == "MISMATCH" and persist_findings:
            issue_key = f"QUANTITY_MISMATCH:{ticker}:{latest_snapshot.snapshot_date.isoformat()}"
            if (
                db.query(DataIssue)
                .filter_by(issue_key=issue_key, status=DataIssueStatus.OPEN)
                .first()
                is None
            ):
                split_clues = detect_split_candidates(db, ticker)
                db.add(
                    DataIssue(
                        issue_key=issue_key,
                        issue_code="QUANTITY_MISMATCH",
                        severity=AlertSeverity.HIGH,
                        ticker=ticker,
                        title=f"Quantity mismatch for {ticker} (ledger vs snapshot)",
                        description=(
                            f"Unadjusted ledger quantity is {l_qty}, while holdings snapshot "
                            f"({latest_snapshot.snapshot_date}) reports {s_qty} (diff: {diff:+}). "
                            "Likely cause: unrecorded stock split/reverse split or missing trade history. "
                            "NOT silently reconciled."
                        ),
                        details={
                            "ledger_qty": str(l_qty),
                            "snapshot_qty": str(s_qty) if s_qty is not None else None,
                            "diff_qty": str(diff),
                            "split_clues": split_clues,
                        },
                        status=DataIssueStatus.OPEN,
                    )
                )
                for clue in split_clues:
                    action_type = "REVERSE_SPLIT" if Decimal(clue["price_ratio"]) >= SPLIT_JUMP_HIGH else "SPLIT"
                    w_start = date.fromisoformat(clue["window_start"])
                    w_end = date.fromisoformat(clue["window_end"])
                    existing_act = (
                        db.query(CorporateAction)
                        .filter_by(ticker=ticker, window_start=w_start, window_end=w_end)
                        .first()
                    )
                    if existing_act is None:
                        db.add(
                            CorporateAction(
                                ticker=ticker,
                                action_type=action_type,
                                ratio_new=Decimal(1),
                                ratio_old=Decimal(1),
                                ex_date=None,
                                window_start=w_start,
                                window_end=w_end,
                                status=CorporateActionStatus.PROPOSED,
                                epistemic_type=EpistemicType.AGENT_ASSUMPTION,
                                source_name="reconciliation_price_jump_detector",
                                evidence=clue,
                            )
                        )

    if persist_findings:
        db.commit()

    return PortfolioSummary(
        snapshot_available=True,
        snapshot_date=latest_snapshot.snapshot_date,
        total_market_value_usd=latest_snapshot.total_value_usd,
        positions_count=len(holdings_rows),
        reconciliation=recs,
        open_issues_count=db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count(),
        proposed_corporate_actions_count=db.query(CorporateAction)
        .filter_by(status=CorporateActionStatus.PROPOSED)
        .count(),
    )


class ProvisionalXirr(BaseModel):
    """Trade-only annualized XIRR (explicitly labeled PROVISIONAL)."""

    status: str  # PROVISIONAL | UNAVAILABLE
    xirr_pct: Decimal | None = None
    first_trade_date: date | None = None
    as_of_date: date | None = None
    cash_flows_count: int = 0
    note: str


def _xnpv(rate: float, flows: list[tuple[date, float]], t0: date) -> float:
    return sum(cf / ((1.0 + rate) ** ((d - t0).days / 365.0)) for d, cf in flows)


def compute_provisional_xirr(db: Session) -> ProvisionalXirr:
    """Compute trade-only USD XIRR using recorded BUY/SELL flows + latest snapshot value.

    Explicitly labeled PROVISIONAL because INDmoney trade exports exclude dividends,
    idle cash balances, and INR->USD LRS remittance FX/fees.
    """
    latest_snap = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if latest_snap is None or latest_snap.total_value_usd is None or latest_snap.total_value_usd <= 0:
        return ProvisionalXirr(
            status="UNAVAILABLE",
            note="Requires a Holdings Report snapshot to establish ending portfolio value.",
        )

    txns = (
        db.query(Transaction)
        .filter(Transaction.txn_type.in_([TxnType.BUY, TxnType.SELL]))
        .order_by(Transaction.trade_date.asc())
        .all()
    )
    if not txns:
        return ProvisionalXirr(
            status="UNAVAILABLE",
            note="Requires historical trade records to compute cash flows.",
        )

    flows: list[tuple[date, float]] = []
    for t in txns:
        if t.txn_type == TxnType.BUY:
            flows.append((t.trade_date, -float(t.net_amount_usd)))
        elif t.txn_type == TxnType.SELL:
            flows.append((t.trade_date, float(t.net_amount_usd)))
    flows.append((latest_snap.snapshot_date, float(latest_snap.total_value_usd)))

    t0 = flows[0][0]
    if (latest_snap.snapshot_date - t0).days < 1:
        return ProvisionalXirr(
            status="UNAVAILABLE",
            note="Trade history span is less than 1 day.",
        )

    # Bracketed bisection over [-95%, +500%] — guaranteed convergence when root exists
    lo, hi = -0.95, 5.0
    f_lo = _xnpv(lo, flows, t0)
    f_hi = _xnpv(hi, flows, t0)
    if f_lo * f_hi > 0:
        return ProvisionalXirr(
            status="UNAVAILABLE",
            note="Cash flows do not bracket a valid annualized IRR.",
        )

    for _ in range(100):
        mid = (lo + hi) / 2.0
        f_mid = _xnpv(mid, flows, t0)
        if abs(f_mid) < 1e-6 or (hi - lo) < 1e-7:
            pct = Decimal(str(round(mid * 100.0, 2)))
            return ProvisionalXirr(
                status="PROVISIONAL",
                xirr_pct=pct,
                first_trade_date=t0,
                as_of_date=latest_snap.snapshot_date,
                cash_flows_count=len(flows),
                note="Trade-only USD XIRR (excludes dividends, idle cash & LRS/FX fees).",
            )
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo = mid
            f_lo = f_mid

    return ProvisionalXirr(status="UNAVAILABLE", note="XIRR solver did not converge.")
