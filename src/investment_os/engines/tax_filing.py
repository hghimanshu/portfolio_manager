"""Tier 2 India–US Tax Filing Engine (Strictly Decimal Arithmetic, Zero Hardcoded Permanent Rates).

Provides:
1. FIFO 24-Month LTCG Holding-Period Countdown per open US tax lot.
2. LRS Remittance & 20% TCS Tracker (₹10L annual FY threshold).
3. Calendar-Year Schedule FA (ITR-2 Table A3) Peak / Initial / Closing Value computation & CA CSV export.

Always includes applicable FY/CY, conversion basis, and CA review notice per AGENTS.md.
"""

from __future__ import annotations

import calendar
import csv
import io
import uuid
from collections import defaultdict, deque
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import (
    FxRate,
    Holding,
    MarketPrice,
    PortfolioSnapshot,
    SecurityMaster,
    TaxRule,
    Transaction,
    TxnType,
    UserPreference,
)
from investment_os.engines.sip_schedule import get_latest_usd_inr_rate

LRS_PREF_KEY = "lrs_remittances_ledger"


def _add_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    y = total // 12
    m = (total % 12) + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


def _get_ltcg_months_from_rules(db: Session) -> tuple[int, str]:
    """Read US equity LTCG holding period from versioned `tax_rules` table."""
    rule = (
        db.query(TaxRule)
        .filter(TaxRule.rule_name.ilike("%ltcg%"))
        .order_by(TaxRule.effective_from.desc())
        .first()
    )
    if rule and isinstance(rule.parameters, dict) and rule.parameters.get("holding_months"):
        return int(rule.parameters["holding_months"]), f"{rule.rule_name} ({rule.financial_year})"
    return 24, "Finance Act 2024 foreign equity LTCG rule (24 months; verify with CA)"


def _get_lrs_tcs_threshold_inr(db: Session) -> tuple[Decimal, Decimal, str]:
    """Read LRS TCS threshold & rate from versioned `tax_rules` table."""
    rule = (
        db.query(TaxRule)
        .filter(TaxRule.rule_name.ilike("%lrs%") | TaxRule.rule_name.ilike("%tcs%"))
        .order_by(TaxRule.effective_from.desc())
        .first()
    )
    if rule and isinstance(rule.parameters, dict):
        thresh = Decimal(str(rule.parameters.get("threshold_inr", "1000000")))
        rate = Decimal(str(rule.parameters.get("tcs_rate_pct", "20")))
        return thresh, rate, f"{rule.rule_name} ({rule.financial_year})"
    return Decimal(1000000), Decimal(20), "Income Tax Act Sec 206C(1G) LRS TCS (₹10L threshold, 20%; verify with CA)"


# ---------------------------------------------------------------------------
# 1. FIFO 24-Month LTCG Holding-Period Countdown
# ---------------------------------------------------------------------------


class OpenTaxLotView(BaseModel):
    ticker: str
    acquired_date: date
    ltcg_unlock_date: date
    remaining_qty: Decimal
    cost_basis_usd: Decimal
    current_value_usd: Decimal
    unrealised_gain_usd: Decimal
    days_held: int
    days_to_ltcg: int
    status: str  # LTCG_ELIGIBLE | UNLOCKING_SOON | STCG


class TickerLtcgSummary(BaseModel):
    ticker: str
    total_open_lots: int
    ltcg_qty: Decimal
    stcg_qty: Decimal
    ltcg_value_usd: Decimal
    stcg_value_usd: Decimal
    next_unlock_date: date | None = None
    days_to_next_unlock: int | None = None


class FifoLtcgReport(BaseModel):
    as_of: date
    holding_months_rule: int
    rule_source: str
    total_ltcg_value_usd: Decimal = Decimal(0)
    total_stcg_value_usd: Decimal = Decimal(0)
    unlocking_within_60d_count: int = 0
    unlocking_soon_lots: list[OpenTaxLotView] = Field(default_factory=list)
    by_ticker: list[TickerLtcgSummary] = Field(default_factory=list)
    ca_disclaimer: str = (
        "FIFO lot estimates derived from imported INDmoney trades. Confirm split adjustments "
        "and exact SBI TTBR acquisition FX with your Chartered Accountant before selling."
    )


def compute_fifo_ltcg_countdown(db: Session, as_of: date | None = None) -> FifoLtcgReport:
    """Replay verified BUY/SELL trades via FIFO to classify every open lot as LTCG vs STCG."""
    today = as_of or datetime.now(UTC).date()
    hold_months, rule_src = _get_ltcg_months_from_rules(db)

    txns = (
        db.query(Transaction)
        .filter(Transaction.txn_type.in_([TxnType.BUY, TxnType.SELL]))
        .order_by(Transaction.trade_date.asc(), Transaction.id.asc())
        .all()
    )

    # Latest known price per ticker (live MarketPrice or latest snapshot implied price)
    price_map: dict[str, Decimal] = {}
    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    held_tickers: set[str] = set()
    if us_snap is not None:
        for h in db.query(Holding).filter_by(snapshot_id=us_snap.id).all():
            sym = h.ticker.upper()
            held_tickers.add(sym)
            if h.quantity and h.quantity > 0 and h.market_value_usd:
                price_map[sym] = h.market_value_usd / h.quantity

    for mp in db.query(MarketPrice).order_by(MarketPrice.price_timestamp.desc()).all():
        sym = mp.ticker.upper()
        if sym not in price_map and mp.close and mp.close > 0:
            price_map[sym] = mp.close

    # FIFO queues per ticker: each lot is [acquired_date, remaining_qty, unit_cost_usd]
    queues: dict[str, deque[list[Any]]] = defaultdict(deque)
    for t in txns:
        sym = t.ticker.upper()
        if t.txn_type == TxnType.BUY and t.quantity > 0:
            total_cost = t.gross_amount_usd + (t.commission_usd or Decimal(0))
            unit_cost = total_cost / t.quantity
            queues[sym].append([t.trade_date, t.quantity, unit_cost])
        elif t.txn_type == TxnType.SELL and t.quantity > 0:
            to_sell = t.quantity
            q = queues[sym]
            while to_sell > Decimal("0.00000001") and q:
                lot = q[0]
                if lot[1] <= to_sell:
                    to_sell -= lot[1]
                    q.popleft()
                else:
                    lot[1] -= to_sell
                    to_sell = Decimal(0)

    total_ltcg_val = Decimal(0)
    total_stcg_val = Decimal(0)
    unlocking_soon: list[OpenTaxLotView] = []
    by_ticker: list[TickerLtcgSummary] = []

    for sym in sorted(queues.keys()):
        if held_tickers and sym not in held_tickers:
            continue
        q = queues[sym]
        if not q:
            continue
        px = price_map.get(sym, Decimal(0))
        ltcg_qty = Decimal(0)
        stcg_qty = Decimal(0)
        ltcg_val = Decimal(0)
        stcg_val = Decimal(0)
        next_unlock: date | None = None
        min_days: int | None = None
        open_cnt = 0

        for acq_dt, rem_qty, unit_cost in q:
            if rem_qty <= Decimal("0.0001"):
                continue
            open_cnt += 1
            unlock_dt = _add_months(acq_dt, hold_months)
            days_held = max(0, (today - acq_dt).days)
            days_left = max(0, (unlock_dt - today).days)
            cost_val = (rem_qty * unit_cost).quantize(Decimal("0.01"))
            cur_val = (rem_qty * px).quantize(Decimal("0.01")) if px > 0 else cost_val
            gain = (cur_val - cost_val).quantize(Decimal("0.01"))

            if days_left == 0:
                status = "LTCG_ELIGIBLE"
                ltcg_qty += rem_qty
                ltcg_val += cur_val
            else:
                status = "UNLOCKING_SOON" if days_left <= 60 else "STCG"
                stcg_qty += rem_qty
                stcg_val += cur_val
                if min_days is None or days_left < min_days:
                    min_days = days_left
                    next_unlock = unlock_dt
                if days_left <= 60:
                    unlocking_soon.append(
                        OpenTaxLotView(
                            ticker=sym,
                            acquired_date=acq_dt,
                            ltcg_unlock_date=unlock_dt,
                            remaining_qty=rem_qty.quantize(Decimal("0.0001")),
                            cost_basis_usd=cost_val,
                            current_value_usd=cur_val,
                            unrealised_gain_usd=gain,
                            days_held=days_held,
                            days_to_ltcg=days_left,
                            status=status,
                        )
                    )

        if open_cnt == 0:
            continue
        total_ltcg_val += ltcg_val
        total_stcg_val += stcg_val
        by_ticker.append(
            TickerLtcgSummary(
                ticker=sym,
                total_open_lots=open_cnt,
                ltcg_qty=ltcg_qty.quantize(Decimal("0.0001")),
                stcg_qty=stcg_qty.quantize(Decimal("0.0001")),
                ltcg_value_usd=ltcg_val.quantize(Decimal("0.01")),
                stcg_value_usd=stcg_val.quantize(Decimal("0.01")),
                next_unlock_date=next_unlock,
                days_to_next_unlock=min_days,
            )
        )

    unlocking_soon.sort(key=lambda x: (x.days_to_ltcg, x.ticker))
    return FifoLtcgReport(
        as_of=today,
        holding_months_rule=hold_months,
        rule_source=rule_src,
        total_ltcg_value_usd=total_ltcg_val.quantize(Decimal("0.01")),
        total_stcg_value_usd=total_stcg_val.quantize(Decimal("0.01")),
        unlocking_within_60d_count=len(unlocking_soon),
        unlocking_soon_lots=unlocking_soon[:15],
        by_ticker=by_ticker,
    )


# ---------------------------------------------------------------------------
# 2. LRS Remittance & 20% TCS Tracker
# ---------------------------------------------------------------------------


class LrsRemittanceEntry(BaseModel):
    id: str
    remittance_date: date
    amount_inr: Decimal
    fx_rate: Decimal
    usd_received: Decimal
    tcs_paid_inr: Decimal = Decimal(0)
    bank_fee_inr: Decimal = Decimal(0)
    note: str = ""
    created_at: str


def _current_indian_fy(today: date) -> tuple[str, date, date]:
    start_year = today.year if today.month >= 4 else today.year - 1
    return (
        f"FY{start_year}-{str(start_year + 1)[-2:]}",
        date(start_year, 4, 1),
        date(start_year + 1, 3, 31),
    )


def list_lrs_remittances(db: Session) -> list[LrsRemittanceEntry]:
    pref = db.query(UserPreference).filter_by(key=LRS_PREF_KEY).first()
    if pref is None or not isinstance(pref.value, dict):
        return []
    raw = pref.value.get("entries", [])
    items = [LrsRemittanceEntry.model_validate(x) for x in raw if isinstance(x, dict)]
    return sorted(items, key=lambda x: x.remittance_date, reverse=True)


def _save_lrs_remittances(db: Session, entries: list[LrsRemittanceEntry]) -> None:
    payload = {"entries": [e.model_dump(mode="json") for e in entries]}
    pref = db.query(UserPreference).filter_by(key=LRS_PREF_KEY).first()
    if pref is None:
        db.add(UserPreference(key=LRS_PREF_KEY, value=payload))
    else:
        pref.value = payload
    db.commit()


def add_lrs_remittance(
    db: Session,
    *,
    remittance_date: date,
    amount_inr: Decimal,
    fx_rate: Decimal,
    tcs_paid_inr: Decimal = Decimal(0),
    bank_fee_inr: Decimal = Decimal(0),
    note: str = "",
) -> LrsRemittanceEntry:
    if amount_inr <= 0 or fx_rate <= 0:
        raise ValueError("Amount INR and FX rate must be positive.")
    usd_val = (amount_inr / fx_rate).quantize(Decimal("0.01"))
    entry = LrsRemittanceEntry(
        id=uuid.uuid4().hex[:8],
        remittance_date=remittance_date,
        amount_inr=amount_inr.quantize(Decimal("0.01")),
        fx_rate=fx_rate.quantize(Decimal("0.0001")),
        usd_received=usd_val,
        tcs_paid_inr=tcs_paid_inr.quantize(Decimal("0.01")),
        bank_fee_inr=bank_fee_inr.quantize(Decimal("0.01")),
        note=note.strip(),
        created_at=datetime.now(UTC).isoformat(),
    )
    entries = list_lrs_remittances(db)
    entries.append(entry)
    _save_lrs_remittances(db, entries)
    return entry


def delete_lrs_remittance(db: Session, entry_id: str) -> bool:
    entries = list_lrs_remittances(db)
    kept = [e for e in entries if e.id != entry_id.strip()]
    if len(kept) == len(entries):
        return False
    _save_lrs_remittances(db, kept)
    return True


def compute_lrs_tcs_summary(db: Session, as_of: date | None = None) -> dict[str, Any]:
    today = as_of or datetime.now(UTC).date()
    fy_label, fy_start, fy_end = _current_indian_fy(today)
    threshold_inr, tcs_rate_pct, rule_src = _get_lrs_tcs_threshold_inr(db)

    all_entries = list_lrs_remittances(db)
    fy_entries = [e for e in all_entries if fy_start <= e.remittance_date <= fy_end]

    fy_total_inr = sum((e.amount_inr for e in fy_entries), Decimal(0))
    fy_total_usd = sum((e.usd_received for e in fy_entries), Decimal(0))
    fy_tcs_paid = sum((e.tcs_paid_inr for e in fy_entries), Decimal(0))
    fy_fees = sum((e.bank_fee_inr for e in fy_entries), Decimal(0))
    headroom = max(Decimal(0), threshold_inr - fy_total_inr)
    used_pct = (
        min(Decimal(100), (fy_total_inr / threshold_inr) * Decimal(100)).quantize(Decimal("0.1"))
        if threshold_inr > 0
        else Decimal(0)
    )

    return {
        "financial_year": fy_label,
        "fy_start": fy_start.isoformat(),
        "fy_end": fy_end.isoformat(),
        "rule_source": rule_src,
        "tcs_threshold_inr": float(threshold_inr),
        "tcs_rate_pct": float(tcs_rate_pct),
        "fy_remitted_inr": float(fy_total_inr.quantize(Decimal("0.01"))),
        "fy_remitted_usd": float(fy_total_usd.quantize(Decimal("0.01"))),
        "headroom_before_tcs_inr": float(headroom.quantize(Decimal("0.01"))),
        "used_pct": float(used_pct),
        "tcs_triggered": fy_total_inr > threshold_inr,
        "fy_tcs_paid_inr": float(fy_tcs_paid.quantize(Decimal("0.01"))),
        "fy_bank_fees_inr": float(fy_fees.quantize(Decimal("0.01"))),
        "entry_count": len(fy_entries),
        "entries": [e.model_dump(mode="json") for e in all_entries[:20]],
    }


# ---------------------------------------------------------------------------
# 3. Calendar-Year Schedule FA (ITR-2 Table A3) & 1-Click CA CSV Export
# ---------------------------------------------------------------------------


def _get_sbi_ttbr_or_spot_fx(db: Session) -> tuple[Decimal, str]:
    sbi = (
        db.query(FxRate)
        .filter_by(pair="USD/INR", rate_type="sbi_ttbr")
        .order_by(FxRate.rate_date.desc())
        .first()
    )
    if sbi is not None and sbi.rate > 0:
        return sbi.rate, f"SBI TTBR ({sbi.rate_date.isoformat()})"
    spot = get_latest_usd_inr_rate(db)
    return spot, "Latest Spot USD/INR (confirm SBI TTBR per Rule 115 with CA)"


def build_schedule_fa_export(db: Session, calendar_year: int | None = None) -> dict[str, Any]:
    """Compute ITR-2 Schedule FA (Table A3) initial, peak, closing & dividend values for a Calendar Year."""
    cy = calendar_year or datetime.now(UTC).date().year
    cy_start = date(cy, 1, 1)
    cy_end = date(cy, 12, 31)
    fx_rate, fx_basis = _get_sbi_ttbr_or_spot_fx(db)

    secs = {s.ticker.upper(): s for s in db.query(SecurityMaster).all()}
    txns = (
        db.query(Transaction)
        .filter(Transaction.trade_date <= cy_end)
        .order_by(Transaction.trade_date.asc())
        .all()
    )

    # Group trades & dividends per ticker
    by_ticker_txns: dict[str, list[Transaction]] = defaultdict(list)
    for t in txns:
        by_ticker_txns[t.ticker.upper()].append(t)

    # Latest verified snapshot as closing reference
    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    snap_holdings = (
        {h.ticker.upper(): h for h in db.query(Holding).filter_by(snapshot_id=us_snap.id).all()}
        if us_snap
        else {}
    )

    rows: list[dict[str, Any]] = []
    for sym in sorted(set(by_ticker_txns.keys()) | set(snap_holdings.keys())):
        sec = secs.get(sym)
        if sec and sec.currency == "INR":
            continue
        t_list = by_ticker_txns.get(sym, [])
        earliest_acq: date | None = None
        qty_running = Decimal(0)
        cost_running = Decimal(0)
        dividends_cy_usd = Decimal(0)
        proceeds_cy_usd = Decimal(0)
        held_in_cy = False

        for t in t_list:
            if t.txn_type == TxnType.BUY:
                if earliest_acq is None:
                    earliest_acq = t.trade_date
                qty_running += t.quantity
                cost_running += t.gross_amount_usd
                if cy_start <= t.trade_date <= cy_end:
                    held_in_cy = True
            elif t.txn_type == TxnType.SELL:
                if cy_start <= t.trade_date <= cy_end:
                    held_in_cy = True
                    proceeds_cy_usd += t.gross_amount_usd
                qty_running = max(Decimal(0), qty_running - t.quantity)
            elif t.txn_type == TxnType.DIVIDEND and cy_start <= t.trade_date <= cy_end:
                held_in_cy = True
                dividends_cy_usd += t.gross_amount_usd
            if t.trade_date < cy_start and qty_running > Decimal("0.0001"):
                held_in_cy = True

        h = snap_holdings.get(sym)
        if h is not None and h.quantity > 0:
            held_in_cy = True
        if not held_in_cy:
            continue

        # Daily EOD prices during Calendar Year to compute peak value
        cy_prices = (
            db.query(MarketPrice.price_timestamp, MarketPrice.close)
            .filter(
                MarketPrice.ticker == sym,
                MarketPrice.price_timestamp >= datetime(cy, 1, 1, tzinfo=UTC),
                MarketPrice.price_timestamp <= datetime(cy, 12, 31, 23, 59, tzinfo=UTC),
            )
            .order_by(MarketPrice.price_timestamp.asc())
            .all()
        )
        closing_qty = h.quantity if h is not None else qty_running
        closing_val_usd = (
            (h.market_value_usd or Decimal(0))
            if h is not None
            else ((closing_qty * cy_prices[-1][1]) if cy_prices else Decimal(0))
        )
        initial_val_usd = (
            (h.invested_value_usd or Decimal(0)) if h is not None else cost_running
        )

        peak_val_usd = max(closing_val_usd, initial_val_usd)
        peak_date_str = us_snap.snapshot_date.isoformat() if us_snap else cy_end.isoformat()
        if cy_prices and closing_qty > 0:
            for ts, px in cy_prices:
                if px is not None and px > 0:
                    val = closing_qty * px
                    if val > peak_val_usd:
                        peak_val_usd = val
                        peak_date_str = ts.date().isoformat()

        rows.append(
            {
                "country": "United States of America",
                "country_code": "2",
                "ticker": sym,
                "entity_name": sec.company_name if sec else sym,
                "earliest_acquisition_date": earliest_acq.isoformat() if earliest_acq else "UNAVAILABLE",
                "closing_qty": float(closing_qty.quantize(Decimal("0.0001"))),
                "initial_value_usd": float(initial_val_usd.quantize(Decimal("0.01"))),
                "initial_value_inr": float((initial_val_usd * fx_rate).quantize(Decimal("0.01"))),
                "peak_value_usd": float(peak_val_usd.quantize(Decimal("0.01"))),
                "peak_value_inr": float((peak_val_usd * fx_rate).quantize(Decimal("0.01"))),
                "peak_date": peak_date_str,
                "closing_value_usd": float(closing_val_usd.quantize(Decimal("0.01"))),
                "closing_value_inr": float((closing_val_usd * fx_rate).quantize(Decimal("0.01"))),
                "gross_dividends_usd": float(dividends_cy_usd.quantize(Decimal("0.01"))),
                "gross_dividends_inr": float((dividends_cy_usd * fx_rate).quantize(Decimal("0.01"))),
                "gross_sale_proceeds_usd": float(proceeds_cy_usd.quantize(Decimal("0.01"))),
                "gross_sale_proceeds_inr": float((proceeds_cy_usd * fx_rate).quantize(Decimal("0.01"))),
            }
        )

    return {
        "calendar_year": cy,
        "fx_rate_used": float(fx_rate),
        "fx_basis": fx_basis,
        "count": len(rows),
        "ca_disclaimer": (
            "Provisional ITR-2 Schedule FA (Table A3) working paper. Verify exact lot-level SBI TTBR "
            "rates (Rule 115) and custodial account details (Table A2) with your Chartered Accountant."
        ),
        "rows": rows,
    }


def render_schedule_fa_csv(export_data: dict[str, Any]) -> str:
    """Serialize Schedule FA working paper into a CA-ready CSV string."""
    buf = io.StringIO()
    fieldnames = [
        "country",
        "country_code",
        "ticker",
        "entity_name",
        "earliest_acquisition_date",
        "closing_qty",
        "initial_value_usd",
        "initial_value_inr",
        "peak_value_usd",
        "peak_value_inr",
        "peak_date",
        "closing_value_usd",
        "closing_value_inr",
        "gross_dividends_usd",
        "gross_dividends_inr",
        "gross_sale_proceeds_usd",
        "gross_sale_proceeds_inr",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in export_data.get("rows", []):
        writer.writerow({k: r.get(k, "") for k in fieldnames})
    return buf.getvalue()
