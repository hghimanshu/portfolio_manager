"""Recurring SIP Schedule & Live Mark-to-Market (MTM) Valuation Engine.

Strictly deterministic Decimal arithmetic (zero float for money).
Never overwrites verified broker Holding or Transaction rows — provisional SIP estimates
and live MTM prices are computed as a transparent overlay that auto-reconciles to 0
whenever a fresh official INDmoney .xlsx snapshot is uploaded.
"""

from __future__ import annotations

import calendar
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    FxRate,
    Holding,
    MarketPrice,
    PortfolioSnapshot,
    SecurityMaster,
    UserPreference,
)

SIP_PREF_KEY = "recurring_sip_schedule"

KNOWN_ETF_TICKERS = {
    "SGOL",
    "COPX",
    "ARKK",
    "TQQQ",
    "USD",
    "QQQ",
    "SPY",
    "VOO",
    "VTI",
    "SMH",
    "GLD",
    "SLV",
    "IBIT",
}


class SipRule(BaseModel):
    id: str
    ticker: str
    company_name: str
    amount: Decimal
    currency: str = "INR"  # "INR" or "USD"
    frequency: str = "monthly"  # "weekly" or "monthly"
    next_installment_date: date
    active: bool = True
    asset_class: str = "us_stock"  # "us_stock" | "etf" | "in_mf"
    created_at: str


def _shift_month(d: date, months: int) -> date:
    """Shift a date by `months` calendar months, clamping day to month-end."""
    total_months = (d.year * 12 + (d.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def compute_upcoming_installment(rule: SipRule, as_of: date | None = None) -> date:
    """Advance `next_installment_date` if it has already passed so UI always shows next run."""
    today = as_of or datetime.now(UTC).date()
    cur = rule.next_installment_date
    step = 0
    while cur < today and step < 520:
        cur = cur + timedelta(days=7) if rule.frequency == "weekly" else _shift_month(cur, 1)
        step += 1
    return cur


def count_sip_runs_between(
    rule: SipRule,
    after_date: date,
    up_to_date: date | None = None,
) -> list[date]:
    """Return exact scheduled SIP dates `d` with `after_date < d <= up_to_date`."""
    if not rule.active:
        return []
    end = up_to_date or datetime.now(UTC).date()
    if end <= after_date:
        return []

    anchor = rule.next_installment_date
    dates: list[date] = []

    if rule.frequency == "weekly":
        # Walk backwards from anchor to find earliest run > after_date
        cur = anchor
        while cur > end:
            cur -= timedelta(days=7)
        while cur > after_date:
            dates.append(cur)
            cur -= timedelta(days=7)
        # Also walk forward in case anchor <= end
        cur_fwd = anchor + timedelta(days=7)
        while cur_fwd <= end:
            if cur_fwd > after_date:
                dates.append(cur_fwd)
            cur_fwd += timedelta(days=7)
    else:
        # Monthly schedule anchored to `anchor.day`
        offset = 0
        cur = anchor
        while cur > end and offset > -120:
            offset -= 1
            cur = _shift_month(anchor, offset)
        while cur > after_date and offset > -120:
            dates.append(cur)
            offset -= 1
            cur = _shift_month(anchor, offset)
        offset_fwd = 1
        cur_fwd = _shift_month(anchor, offset_fwd)
        while cur_fwd <= end and offset_fwd < 120:
            if cur_fwd > after_date:
                dates.append(cur_fwd)
            offset_fwd += 1
            cur_fwd = _shift_month(anchor, offset_fwd)

    return sorted(set(dates))


def _ensure_security_exists(
    db: Session,
    ticker: str,
    company_name: str,
    asset_class: str,
) -> None:
    sym = ticker.strip().upper()
    existing = db.query(SecurityMaster).filter_by(ticker=sym).first()
    if existing is not None:
        return
    if asset_class == "in_mf":
        ac = AssetClass.INDIAN_MF
        currency = "INR"
        exchange = "AMFI"
    elif asset_class == "etf" or sym in KNOWN_ETF_TICKERS:
        ac = AssetClass.ETF
        currency = "USD"
        exchange = "US"
    else:
        ac = AssetClass.US_EQUITY
        currency = "USD"
        exchange = "US"

    db.add(
        SecurityMaster(
            ticker=sym,
            company_name=company_name or sym,
            exchange=exchange,
            asset_class=ac,
            currency=currency,
            in_phase1_universe=False,
            is_leveraged=sym in {"TQQQ", "USD"},
            is_active=True,
        )
    )
    db.flush()


def list_sip_rules(db: Session, active_only: bool = False) -> list[SipRule]:
    pref = db.query(UserPreference).filter_by(key=SIP_PREF_KEY).first()
    if pref is None or not isinstance(pref.value, dict):
        return []
    raw = pref.value.get("sips", [])
    rules = [SipRule.model_validate(item) for item in raw if isinstance(item, dict)]
    if active_only:
        rules = [r for r in rules if r.active]
    return rules


def _save_sip_rules(db: Session, rules: list[SipRule]) -> None:
    payload = {"sips": [r.model_dump(mode="json") for r in rules]}
    pref = db.query(UserPreference).filter_by(key=SIP_PREF_KEY).first()
    if pref is None:
        db.add(UserPreference(key=SIP_PREF_KEY, value=payload))
    else:
        pref.value = payload
    db.commit()


def upsert_sip_rule(
    db: Session,
    *,
    ticker: str,
    amount: Decimal,
    frequency: str,
    next_installment_date: date,
    currency: str = "INR",
    company_name: str | None = None,
    asset_class: str | None = None,
    active: bool = True,
) -> SipRule:
    sym = ticker.strip().upper()
    freq = frequency.strip().lower()
    if freq not in ("weekly", "monthly"):
        raise ValueError("Frequency must be 'weekly' or 'monthly'.")
    cur = currency.strip().upper()
    if cur not in ("INR", "USD"):
        raise ValueError("Currency must be 'INR' or 'USD'.")
    if amount <= 0:
        raise ValueError("SIP amount must be positive.")

    ac = asset_class or ("etf" if sym in KNOWN_ETF_TICKERS else "us_stock")
    name = (company_name or sym).strip()
    _ensure_security_exists(db, sym, name, ac)

    rules = list_sip_rules(db)
    now_iso = datetime.now(UTC).isoformat()
    updated: SipRule | None = None
    for idx, existing in enumerate(rules):
        if existing.ticker == sym and existing.frequency == freq:
            updated = SipRule(
                id=existing.id,
                ticker=sym,
                company_name=name if company_name else existing.company_name,
                amount=amount,
                currency=cur,
                frequency=freq,
                next_installment_date=next_installment_date,
                active=active,
                asset_class=ac,
                created_at=existing.created_at,
            )
            rules[idx] = updated
            break

    if updated is None:
        updated = SipRule(
            id=uuid.uuid4().hex[:8],
            ticker=sym,
            company_name=name,
            amount=amount,
            currency=cur,
            frequency=freq,
            next_installment_date=next_installment_date,
            active=active,
            asset_class=ac,
            created_at=now_iso,
        )
        rules.append(updated)

    _save_sip_rules(db, rules)
    return updated


def remove_sip_rule(db: Session, rule_id_or_ticker: str) -> bool:
    key = rule_id_or_ticker.strip().upper()
    rules = list_sip_rules(db)
    kept = [r for r in rules if r.id.upper() != key and r.ticker.upper() != key]
    if len(kept) == len(rules):
        return False
    _save_sip_rules(db, kept)
    return True


def import_sip_schedule_csv(db: Session, csv_text_or_path: str | Path) -> dict[str, Any]:
    """Import/upsert SIP rules from a CSV file path or raw CSV string."""
    if isinstance(csv_text_or_path, Path) or (
        isinstance(csv_text_or_path, str) and "\n" not in csv_text_or_path and Path(csv_text_or_path).exists()
    ):
        text = Path(csv_text_or_path).read_text(encoding="utf-8-sig")
    else:
        text = str(csv_text_or_path)

    reader = csv.DictReader(io.StringIO(text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV must contain a header row (ticker,amount,currency,frequency,next_installment_date).")
    headers = {h.strip().lower() for h in reader.fieldnames if h}
    if not {"ticker", "amount", "frequency"}.issubset(headers):
        raise ValueError("Not a SIP schedule CSV (requires ticker, amount, frequency columns).")

    imported: list[SipRule] = []
    for raw_row in reader:
        row = {k.strip().lower(): (v or "").strip() for k, v in raw_row.items() if k}
        ticker = row.get("ticker", "").upper()
        if not ticker:
            continue
        try:
            amount = Decimal(row["amount"].replace("₹", "").replace("$", "").replace(",", ""))
        except (InvalidOperation, KeyError) as exc:
            raise ValueError(f"Invalid SIP amount for {ticker}") from exc
        freq = row.get("frequency", "monthly").lower()
        cur = row.get("currency", "INR").upper() or "INR"
        next_str = row.get("next_installment_date") or row.get("next_date") or ""
        next_dt = date.fromisoformat(next_str) if next_str else datetime.now(UTC).date()
        name = row.get("company_name") or row.get("name") or ticker
        ac = row.get("asset_class") or None
        active = row.get("active", "true").lower() not in ("false", "0", "no", "paused")
        imported.append(
            upsert_sip_rule(
                db,
                ticker=ticker,
                amount=amount,
                frequency=freq,
                next_installment_date=next_dt,
                currency=cur,
                company_name=name,
                asset_class=ac,
                active=active,
            )
        )
    return {"imported_count": len(imported), "tickers": [r.ticker for r in imported]}


def get_latest_usd_inr_rate(db: Session) -> Decimal:
    fx = (
        db.query(FxRate)
        .filter_by(pair="USD/INR")
        .order_by(FxRate.rate_date.desc(), FxRate.fetched_at.desc())
        .first()
    )
    return fx.rate if fx is not None and fx.rate > 0 else Decimal("85.00")


def get_latest_market_prices(db: Session) -> dict[str, MarketPrice]:
    """Return latest MarketPrice row per ticker."""
    rows = db.query(MarketPrice).order_by(MarketPrice.price_timestamp.desc()).all()
    latest: dict[str, MarketPrice] = {}
    for mp in rows:
        if mp.ticker not in latest:
            latest[mp.ticker] = mp
    return latest


def summarize_sip_commitments(rules: list[SipRule], usd_inr_rate: Decimal, as_of: date | None = None) -> dict[str, Any]:
    """Summarize weekly & monthly SIP cashflow commitments in INR and USD."""
    weekly_inr = Decimal(0)
    monthly_inr = Decimal(0)
    items: list[dict[str, Any]] = []
    for r in rules:
        if not r.active:
            continue
        amt_inr = r.amount if r.currency == "INR" else (r.amount * usd_inr_rate)
        if r.frequency == "weekly":
            weekly_inr += amt_inr
        else:
            monthly_inr += amt_inr
        upcoming = compute_upcoming_installment(r, as_of=as_of)
        items.append(
            {
                "id": r.id,
                "ticker": r.ticker,
                "company_name": r.company_name,
                "amount": float(r.amount),
                "currency": r.currency,
                "amount_inr": float(amt_inr.quantize(Decimal("0.01"))),
                "frequency": r.frequency,
                "next_installment_date": upcoming.isoformat(),
                "asset_class": r.asset_class,
                "active": r.active,
            }
        )

    # 4.333 weeks per month for annualized monthly commitment estimate
    monthly_equiv_inr = (weekly_inr * Decimal("4.3333") + monthly_inr).quantize(Decimal("0.01"))
    monthly_equiv_usd = (monthly_equiv_inr / usd_inr_rate).quantize(Decimal("0.01")) if usd_inr_rate > 0 else Decimal(0)
    return {
        "active_count": len(items),
        "weekly_total_inr": float(weekly_inr.quantize(Decimal("0.01"))),
        "monthly_only_total_inr": float(monthly_inr.quantize(Decimal("0.01"))),
        "monthly_equivalent_inr": float(monthly_equiv_inr),
        "monthly_equivalent_usd": float(monthly_equiv_usd),
        "usd_inr_rate": float(usd_inr_rate),
        "sips": sorted(items, key=lambda x: (x["next_installment_date"], x["ticker"])),
    }


def compute_live_mtm_overlay(
    db: Session,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Compute Live Mark-to-Market + Provisional SIP Estimates on top of verified snapshots.

    Returns per-ticker overlay keyed by uppercase ticker plus portfolio-level deltas.
    """
    today = as_of or datetime.now(UTC).date()
    usd_inr = get_latest_usd_inr_rate(db)
    prices = get_latest_market_prices(db)
    rules = list_sip_rules(db, active_only=True)
    rules_by_ticker: dict[str, list[SipRule]] = {}
    for r in rules:
        rules_by_ticker.setdefault(r.ticker.upper(), []).append(r)

    us_snap = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    us_snap_date = us_snap.snapshot_date if us_snap else today
    us_holdings = (
        db.query(Holding).filter_by(snapshot_id=us_snap.id).all() if us_snap else []
    )
    held_tickers = {h.ticker.upper() for h in us_holdings}

    per_ticker: dict[str, dict[str, Any]] = {}
    snap_total_usd = Decimal(0)
    live_mtm_total_usd = Decimal(0)
    live_invested_total_usd = Decimal(0)
    snap_invested_total_usd = Decimal(0)
    est_sip_added_usd = Decimal(0)
    est_sip_runs_total = 0
    latest_quote_ts: datetime | None = None

    for h in us_holdings:
        sym = h.ticker.upper()
        qty = h.quantity or Decimal(0)
        mv = h.market_value_usd or Decimal(0)
        inv = h.invested_value_usd or Decimal(0)
        snap_price = (mv / qty) if qty > 0 else Decimal(0)

        mp = prices.get(sym)
        if mp is not None and mp.close > 0:
            live_price = mp.close
            price_source = mp.source_name
            if latest_quote_ts is None or mp.price_timestamp > latest_quote_ts:
                latest_quote_ts = mp.price_timestamp
        else:
            live_price = snap_price
            price_source = "snapshot"

        # Count scheduled SIP runs strictly after us_snap_date up to today
        sip_runs = 0
        sip_invested_usd = Decimal(0)
        upcoming_dates: list[str] = []
        for rule in rules_by_ticker.get(sym, []):
            runs = count_sip_runs_between(rule, us_snap_date, today)
            sip_runs += len(runs)
            amt_usd = rule.amount if rule.currency == "USD" else (rule.amount / usd_inr)
            sip_invested_usd += amt_usd * Decimal(len(runs))
            upcoming_dates.append(compute_upcoming_installment(rule, today).isoformat())

        est_sip_shares = (sip_invested_usd / live_price) if (sip_invested_usd > 0 and live_price > 0) else Decimal(0)
        live_qty = qty + est_sip_shares
        live_mv = (live_qty * live_price).quantize(Decimal("0.01"))
        live_inv = (inv + sip_invested_usd).quantize(Decimal("0.01"))
        live_pnl = (live_mv - live_inv).quantize(Decimal("0.01"))
        live_pnl_pct = ((live_pnl / live_inv) * Decimal(100)).quantize(Decimal("0.1")) if live_inv > 0 else Decimal(0)

        snap_total_usd += mv
        snap_invested_total_usd += inv
        live_mtm_total_usd += live_mv
        live_invested_total_usd += live_inv
        est_sip_added_usd += sip_invested_usd
        est_sip_runs_total += sip_runs

        per_ticker[sym] = {
            "ticker": sym,
            "snapshot_price": float(snap_price.quantize(Decimal("0.01"))),
            "live_price": float(live_price.quantize(Decimal("0.01"))),
            "price_source": price_source,
            "sip_runs_since_snapshot": sip_runs,
            "est_sip_invested_usd": float(sip_invested_usd.quantize(Decimal("0.01"))),
            "est_sip_shares": float(est_sip_shares.quantize(Decimal("0.0001"))),
            "live_quantity": float(live_qty.quantize(Decimal("0.0001"))),
            "live_invested_usd": float(live_inv),
            "live_market_value_usd": float(live_mv),
            "live_unrealised_pnl_usd": float(live_pnl),
            "live_pnl_pct": float(live_pnl_pct),
            "next_sip_date": min(upcoming_dates) if upcoming_dates else None,
        }

    # Include new SIP-only US tickers (e.g. ARKK, SNDK) not yet in the latest snapshot
    new_sip_holdings: list[dict[str, Any]] = []
    for sym, sym_rules in rules_by_ticker.items():
        if sym in held_tickers:
            continue
        if all(r.asset_class == "in_mf" for r in sym_rules):
            continue
        mp = prices.get(sym)
        live_price = mp.close if (mp is not None and mp.close > 0) else Decimal(0)
        if mp is not None and (latest_quote_ts is None or mp.price_timestamp > latest_quote_ts):
            latest_quote_ts = mp.price_timestamp

        sip_runs = 0
        sip_invested_usd = Decimal(0)
        upcoming_dates = []
        for rule in sym_rules:
            runs = count_sip_runs_between(rule, us_snap_date, today)
            sip_runs += len(runs)
            amt_usd = rule.amount if rule.currency == "USD" else (rule.amount / usd_inr)
            sip_invested_usd += amt_usd * Decimal(len(runs))
            upcoming_dates.append(compute_upcoming_installment(rule, today).isoformat())

        est_shares = (sip_invested_usd / live_price) if (sip_invested_usd > 0 and live_price > 0) else Decimal(0)
        live_mv = sip_invested_usd.quantize(Decimal("0.01"))
        live_mtm_total_usd += live_mv
        live_invested_total_usd += live_mv
        est_sip_added_usd += sip_invested_usd
        est_sip_runs_total += sip_runs

        first_rule = sym_rules[0]
        entry = {
            "ticker": sym,
            "company_name": first_rule.company_name,
            "group": "etf" if first_rule.asset_class == "etf" else "us_stock",
            "asset_class": first_rule.asset_class,
            "live_price": float(live_price.quantize(Decimal("0.01"))),
            "price_source": mp.source_name if mp else "pending_quote",
            "sip_runs_since_snapshot": sip_runs,
            "est_sip_invested_usd": float(sip_invested_usd.quantize(Decimal("0.01"))),
            "est_sip_shares": float(est_shares.quantize(Decimal("0.0001"))),
            "live_market_value_usd": float(live_mv),
            "next_sip_date": min(upcoming_dates) if upcoming_dates else None,
        }
        per_ticker[sym] = entry
        new_sip_holdings.append(entry)

    mtm_delta_usd = (live_mtm_total_usd - snap_total_usd).quantize(Decimal("0.01"))
    return {
        "as_of": today.isoformat(),
        "snapshot_date": us_snap_date.isoformat(),
        "quote_as_of": latest_quote_ts.isoformat() if latest_quote_ts else None,
        "usd_inr_rate": float(usd_inr),
        "snapshot_total_usd": float(snap_total_usd.quantize(Decimal("0.01"))),
        "live_mtm_total_usd": float(live_mtm_total_usd.quantize(Decimal("0.01"))),
        "live_mtm_total_inr": float((live_mtm_total_usd * usd_inr).quantize(Decimal("0.01"))),
        "mtm_delta_usd": float(mtm_delta_usd),
        "est_sip_added_usd": float(est_sip_added_usd.quantize(Decimal("0.01"))),
        "est_sip_runs_total": est_sip_runs_total,
        "per_ticker": per_ticker,
        "new_sip_holdings": new_sip_holdings,
        "sip_summary": summarize_sip_commitments(rules, usd_inr, as_of=today),
    }
