"""Phase 9 Multi-Asset Net Worth, Currency Split & Asset-Class Allocation Engine."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    FxRate,
    Holding,
    PortfolioSnapshot,
    SecurityMaster,
    UserPreference,
)

ASSET_LABELS = {
    AssetClass.US_EQUITY: "🇺🇸 US Individual Stocks",
    AssetClass.ETF: "🪙 US ETFs (Sector / Leveraged)",
    AssetClass.IN_EQUITY: "🇮🇳 Indian Equities",
    AssetClass.IN_MF: "📈 Indian Mutual Funds",
    AssetClass.COMMODITY: "🥇 Gold & Silver",
    AssetClass.CASH_FX: "💵 Cash & FX",
    AssetClass.UNCLASSIFIED: "📦 Other",
}


class AssetBucket(BaseModel):
    asset_class: str
    label: str
    value_inr: Decimal
    weight_pct: Decimal
    positions_count: int


class MultiAssetSummary(BaseModel):
    phase_9_enabled: bool
    usd_inr_rate: Decimal | None = None
    total_net_worth_inr: Decimal = Decimal(0)
    usd_exposure_pct: Decimal = Decimal(0)
    inr_exposure_pct: Decimal = Decimal(0)
    goal_target_inr: Decimal = Decimal(50000000)
    goal_progress_pct: Decimal = Decimal(0)
    buckets: list[AssetBucket] = Field(default_factory=list)
    missing_sleeves: list[str] = Field(default_factory=list)


def enable_phase_9(db: Session) -> None:
    """Persist user's explicit Phase 9 approval in user_preferences."""
    pref = db.query(UserPreference).filter_by(key="phase_9_enabled").first()
    if pref is None:
        db.add(UserPreference(key="phase_9_enabled", value={"enabled": True}))
    else:
        pref.value = {"enabled": True}
    db.commit()


def evaluate_multi_asset_allocation(db: Session, fallback_usd_inr: Decimal = Decimal("85.00")) -> MultiAssetSummary:
    """Aggregate latest US + Indian snapshots into unified INR allocation & currency split."""
    pref = db.query(UserPreference).filter_by(key="phase_9_enabled").first()
    p9_enabled = bool(pref.value.get("enabled", False)) if pref else False

    latest_fx = (
        db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.rate_date.desc()).first()
    )
    fx_rate = latest_fx.rate if latest_fx else fallback_usd_inr

    # Take latest snapshot per source (so US INDmoney snapshot and Indian broker snapshot combine cleanly!)
    all_snaps = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .all()
    )
    latest_by_source: dict[str, PortfolioSnapshot] = {}
    for snap in all_snaps:
        if snap.source not in latest_by_source:
            latest_by_source[snap.source] = snap

    secs = {s.ticker: s for s in db.query(SecurityMaster).all()}
    bucket_inr: dict[AssetClass, Decimal] = defaultdict(Decimal)
    bucket_counts: dict[AssetClass, int] = defaultdict(int)
    usd_inr_total = Decimal(0)
    inr_native_total = Decimal(0)

    for snap in latest_by_source.values():
        holdings = db.query(Holding).filter_by(snapshot_id=snap.id).all()
        for h in holdings:
            if h.market_value_usd is None:
                continue
            sec = secs.get(h.ticker)
            cls = sec.asset_class if sec else AssetClass.UNCLASSIFIED
            # Treat SGOL / Gold / Silver ETFs under COMMODITY for clearer multi-asset reporting
            if sec and ("gold" in sec.company_name.lower() or "silver" in sec.company_name.lower()):
                cls = AssetClass.COMMODITY

            if sec and sec.currency == "INR":
                val_inr = h.market_value_usd
                inr_native_total += val_inr
            else:
                val_inr = h.market_value_usd * fx_rate
                usd_inr_total += val_inr

            bucket_inr[cls] += val_inr
            bucket_counts[cls] += 1

    total_inr = (usd_inr_total + inr_native_total).quantize(Decimal(1))
    usd_pct = ((usd_inr_total / total_inr) * Decimal(100)).quantize(Decimal("0.1")) if total_inr > 0 else Decimal(0)
    inr_pct = ((inr_native_total / total_inr) * Decimal(100)).quantize(Decimal("0.1")) if total_inr > 0 else Decimal(0)
    goal_target = Decimal(50000000)
    goal_pct = ((total_inr / goal_target) * Decimal(100)).quantize(Decimal("0.1")) if total_inr > 0 else Decimal(0)

    buckets = [
        AssetBucket(
            asset_class=cls.value,
            label=ASSET_LABELS.get(cls, cls.value),
            value_inr=val.quantize(Decimal(1)),
            weight_pct=((val / total_inr) * Decimal(100)).quantize(Decimal("0.1")) if total_inr > 0 else Decimal(0),
            positions_count=bucket_counts[cls],
        )
        for cls, val in sorted(bucket_inr.items(), key=lambda x: x[1], reverse=True)
    ]

    missing: list[str] = []
    if AssetClass.IN_EQUITY not in bucket_inr:
        missing.append("Indian Equities (upload Zerodha/Groww/INDmoney CSV)")
    if AssetClass.IN_MF not in bucket_inr:
        missing.append("Indian Mutual Funds (upload MF holdings CSV)")

    return MultiAssetSummary(
        phase_9_enabled=p9_enabled,
        usd_inr_rate=fx_rate,
        total_net_worth_inr=total_inr,
        usd_exposure_pct=usd_pct,
        inr_exposure_pct=inr_pct,
        goal_target_inr=goal_target,
        goal_progress_pct=goal_pct,
        buckets=buckets,
        missing_sleeves=missing,
    )
