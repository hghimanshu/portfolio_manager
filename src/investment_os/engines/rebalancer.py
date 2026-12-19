"""12-Month SIP Drift Projection & Tax-Free Rebalancing Simulator (Decimal arithmetic).

Projects how active recurring SIPs will shift portfolio bucket weights over the next
12 months (pure cashflow projection — zero fabricated market return assumptions) and
computes how to rebalance strictly via incoming SIP cashflows (zero selling / zero tax).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import UserPreference
from investment_os.engines.multi_asset import evaluate_multi_asset_allocation
from investment_os.engines.sip_schedule import (
    get_latest_usd_inr_rate,
    list_sip_rules,
)

TARGET_ALLOC_PREF_KEY = "target_allocation_weights"

DEFAULT_TARGETS_PCT: dict[str, Decimal] = {
    "US Individual Stocks": Decimal("45.0"),
    "Indian Mutual Funds": Decimal("25.0"),
    "Gold & Silver": Decimal("15.0"),
    "US ETFs (Sector / Leveraged)": Decimal("15.0"),
}

COMMODITY_TICKERS = {"SGOL", "GLD", "SLV", "VZLA", "COPX"}


class BucketDriftRow(BaseModel):
    bucket: str
    current_value_inr: Decimal
    current_weight_pct: Decimal
    monthly_sip_inr: Decimal
    projected_12m_value_inr: Decimal
    projected_12m_weight_pct: Decimal
    target_weight_pct: Decimal
    drift_12m_pct: Decimal  # projected_12m - target (+ = overweight)
    recommended_monthly_sip_inr: Decimal
    sip_delta_inr: Decimal  # recommended - current_monthly_sip
    action_note: str


class SipRebalanceReport(BaseModel):
    current_net_worth_inr: Decimal
    total_monthly_sip_inr: Decimal
    projected_12m_net_worth_inr: Decimal
    rows: list[BucketDriftRow] = Field(default_factory=list)
    summary_advice: list[str] = Field(default_factory=list)


def _normalize_bucket_label(raw: str) -> str:
    low = raw.lower()
    if "gold" in low or "silver" in low:
        return "Gold & Silver"
    if "indian" in low or "mutual" in low:
        return "Indian Mutual Funds"
    if "etf" in low or "leveraged" in low:
        return "US ETFs (Sector / Leveraged)"
    return "US Individual Stocks"


def _classify_sip_bucket(ticker: str, asset_class: str) -> str:
    sym = ticker.upper()
    if asset_class == "in_mf":
        return "Indian Mutual Funds"
    if sym in COMMODITY_TICKERS:
        return "Gold & Silver"
    if asset_class == "etf":
        return "US ETFs (Sector / Leveraged)"
    return "US Individual Stocks"


def load_target_weights(db: Session) -> dict[str, Decimal]:
    pref = db.query(UserPreference).filter_by(key=TARGET_ALLOC_PREF_KEY).first()
    if pref and isinstance(pref.value, dict) and pref.value.get("targets"):
        return {k: Decimal(str(v)) for k, v in pref.value["targets"].items()}
    return dict(DEFAULT_TARGETS_PCT)


def compute_sip_drift_and_rebalance(db: Session) -> SipRebalanceReport:
    """Compute current vs 12m-projected weights and tax-free SIP rebalancing shifts."""
    ma = evaluate_multi_asset_allocation(db)
    usd_inr = get_latest_usd_inr_rate(db)
    targets = load_target_weights(db)
    sips = list_sip_rules(db, active_only=True)

    current_by_bucket: dict[str, Decimal] = {k: Decimal(0) for k in targets}
    for b in ma.buckets:
        key = _normalize_bucket_label(b.label)
        current_by_bucket[key] = current_by_bucket.get(key, Decimal(0)) + b.value_inr

    monthly_sip_by_bucket: dict[str, Decimal] = {k: Decimal(0) for k in current_by_bucket}
    for r in sips:
        bkt = _classify_sip_bucket(r.ticker, r.asset_class)
        amt_inr = r.amount if r.currency == "INR" else (r.amount * usd_inr)
        monthly_amt = (amt_inr * Decimal("4.3333")) if r.frequency == "weekly" else amt_inr
        monthly_sip_by_bucket[bkt] = monthly_sip_by_bucket.get(bkt, Decimal(0)) + monthly_amt

    total_current = sum(current_by_bucket.values(), Decimal(0))
    total_monthly_sip = sum(monthly_sip_by_bucket.values(), Decimal(0))
    annual_sip = total_monthly_sip * Decimal(12)
    projected_12m_total = total_current + annual_sip

    # Compute tax-free optimal annual SIP allocation to approach targets without selling
    underweight_gaps: dict[str, Decimal] = {}
    for bkt, cur_val in current_by_bucket.items():
        tgt_pct = targets.get(bkt, Decimal(0))
        desired_12m_val = projected_12m_total * (tgt_pct / Decimal(100))
        gap = max(Decimal(0), desired_12m_val - cur_val)
        underweight_gaps[bkt] = gap

    total_gap = sum(underweight_gaps.values(), Decimal(0))
    rows: list[BucketDriftRow] = []
    advice: list[str] = []

    for bkt in targets:
        cur_val = current_by_bucket.get(bkt, Decimal(0))
        cur_sip = monthly_sip_by_bucket.get(bkt, Decimal(0))
        proj_val = cur_val + (cur_sip * Decimal(12))
        tgt_pct = targets[bkt]

        cur_wt = ((cur_val / total_current) * Decimal(100)).quantize(Decimal("0.1")) if total_current > 0 else Decimal(0)
        proj_wt = (
            ((proj_val / projected_12m_total) * Decimal(100)).quantize(Decimal("0.1"))
            if projected_12m_total > 0
            else Decimal(0)
        )
        drift = (proj_wt - tgt_pct).quantize(Decimal("0.1"))

        if total_monthly_sip > 0 and total_gap > 0:
            rec_sip = (total_monthly_sip * (underweight_gaps[bkt] / total_gap)).quantize(Decimal(1))
        else:
            rec_sip = (total_monthly_sip * (tgt_pct / Decimal(100))).quantize(Decimal(1))
        sip_delta = (rec_sip - cur_sip).quantize(Decimal(1))

        if drift > Decimal("4.0"):
            note = f"Overweight by +{drift}% in 12m — trim SIP by ₹{abs(sip_delta):,.0f}/mo (no selling needed)"
            if sip_delta < -Decimal(1000):
                advice.append(
                    f"Trim {bkt} SIPs by ~₹{abs(sip_delta):,.0f}/mo (projected {proj_wt}% vs {tgt_pct}% target)."
                )
        elif drift < Decimal("-4.0"):
            note = f"Underweight by {drift}% in 12m — boost SIP by +₹{max(Decimal(0), sip_delta):,.0f}/mo"
            if sip_delta > Decimal(1000):
                advice.append(
                    f"Redirect +₹{sip_delta:,.0f}/mo of SIPs into {bkt} (projected {proj_wt}% vs {tgt_pct}% target)."
                )
        else:
            note = "On track within ±4% of target"

        rows.append(
            BucketDriftRow(
                bucket=bkt,
                current_value_inr=cur_val.quantize(Decimal(1)),
                current_weight_pct=cur_wt,
                monthly_sip_inr=cur_sip.quantize(Decimal(1)),
                projected_12m_value_inr=proj_val.quantize(Decimal(1)),
                projected_12m_weight_pct=proj_wt,
                target_weight_pct=tgt_pct,
                drift_12m_pct=drift,
                recommended_monthly_sip_inr=rec_sip,
                sip_delta_inr=sip_delta,
                action_note=note,
            )
        )

    if not advice:
        advice.append("Your current SIP split keeps all buckets within ±4% of target over 12 months.")

    return SipRebalanceReport(
        current_net_worth_inr=total_current.quantize(Decimal(1)),
        total_monthly_sip_inr=total_monthly_sip.quantize(Decimal(1)),
        projected_12m_net_worth_inr=projected_12m_total.quantize(Decimal(1)),
        rows=rows,
        summary_advice=advice,
    )


def rebalance_report_to_dict(rep: SipRebalanceReport) -> dict[str, Any]:
    return {
        "current_net_worth_inr": float(rep.current_net_worth_inr),
        "total_monthly_sip_inr": float(rep.total_monthly_sip_inr),
        "projected_12m_net_worth_inr": float(rep.projected_12m_net_worth_inr),
        "summary_advice": rep.summary_advice,
        "rows": [
            {
                "bucket": r.bucket,
                "current_value_inr": float(r.current_value_inr),
                "current_weight_pct": float(r.current_weight_pct),
                "monthly_sip_inr": float(r.monthly_sip_inr),
                "projected_12m_value_inr": float(r.projected_12m_value_inr),
                "projected_12m_weight_pct": float(r.projected_12m_weight_pct),
                "target_weight_pct": float(r.target_weight_pct),
                "drift_12m_pct": float(r.drift_12m_pct),
                "recommended_monthly_sip_inr": float(r.recommended_monthly_sip_inr),
                "sip_delta_inr": float(r.sip_delta_inr),
                "action_note": r.action_note,
            }
            for r in rep.rows
        ],
    }
