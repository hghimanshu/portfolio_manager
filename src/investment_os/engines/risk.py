"""Deterministic portfolio risk engine (Decimal arithmetic only)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from investment_os.db.models import Holding, PortfolioSnapshot, SecurityMaster

SINGLE_STOCK_WARN_PCT = Decimal("25.00")
SECTOR_WARN_PCT = Decimal("40.00")


class RiskWarning(BaseModel):
    code: str
    severity: str  # HIGH | MEDIUM
    ticker: str | None = None
    message: str


class PortfolioRiskReport(BaseModel):
    snapshot_available: bool
    total_value_usd: Decimal | None = None
    largest_position_ticker: str | None = None
    largest_position_pct: Decimal | None = None
    sector_weights_pct: dict[str, Decimal] = Field(default_factory=dict)
    leveraged_exposure_pct: Decimal = Decimal(0)
    leveraged_tickers: list[str] = Field(default_factory=list)
    warnings: list[RiskWarning] = Field(default_factory=list)


def evaluate_portfolio_risk(db: Session) -> PortfolioRiskReport:
    """Evaluate concentration, sector overlap, and leveraged ETF exposure."""
    latest = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if latest is None:
        return PortfolioRiskReport(
            snapshot_available=False,
            warnings=[
                RiskWarning(
                    code="NO_HOLDINGS_SNAPSHOT",
                    severity="HIGH",
                    message="No holdings snapshot available; risk concentration cannot be calculated.",
                )
            ],
        )

    holdings = db.query(Holding).filter_by(snapshot_id=latest.id).all()
    total_mv = sum(
        (h.market_value_usd for h in holdings if h.market_value_usd is not None),
        Decimal(0),
    )
    if total_mv <= 0:
        return PortfolioRiskReport(snapshot_available=True, total_value_usd=total_mv)

    securities = {s.ticker: s for s in db.query(SecurityMaster).all()}
    sector_totals: dict[str, Decimal] = defaultdict(Decimal)
    leveraged_total = Decimal(0)
    leveraged_tickers: list[str] = []
    largest_ticker: str | None = None
    largest_pct = Decimal(0)
    warnings: list[RiskWarning] = []

    for h in holdings:
        mv = h.market_value_usd or Decimal(0)
        pct = ((mv / total_mv) * Decimal(100)).quantize(Decimal("0.01"))
        if pct > largest_pct:
            largest_pct = pct
            largest_ticker = h.ticker

        if pct > SINGLE_STOCK_WARN_PCT:
            warnings.append(
                RiskWarning(
                    code="SINGLE_STOCK_CONCENTRATION",
                    severity="HIGH",
                    ticker=h.ticker,
                    message=f"{h.ticker} is {pct}% of portfolio (exceeds {SINGLE_STOCK_WARN_PCT}% threshold).",
                )
            )

        sec = securities.get(h.ticker)
        sector_name = sec.sector if (sec and sec.sector) else "Unclassified"
        sector_totals[sector_name] += mv

        if sec and sec.is_leveraged:
            leveraged_total += mv
            leveraged_tickers.append(h.ticker)

    sector_weights = {
        k: ((v / total_mv) * Decimal(100)).quantize(Decimal("0.01"))
        for k, v in sorted(sector_totals.items())
    }
    for sector, pct in sector_weights.items():
        if pct > SECTOR_WARN_PCT:
            warnings.append(
                RiskWarning(
                    code="SECTOR_CONCENTRATION",
                    severity="HIGH",
                    message=f"Sector '{sector}' is {pct}% of portfolio (exceeds {SECTOR_WARN_PCT}% threshold).",
                )
            )

    lev_pct = ((leveraged_total / total_mv) * Decimal(100)).quantize(Decimal("0.01"))
    if lev_pct > 0:
        warnings.append(
            RiskWarning(
                code="LEVERAGED_EXPOSURE",
                severity="HIGH",
                message=(
                    f"Leveraged ETF exposure is {lev_pct}% across {', '.join(sorted(leveraged_tickers))}. "
                    "Daily-reset volatility decay applies."
                ),
            )
        )

    return PortfolioRiskReport(
        snapshot_available=True,
        total_value_usd=total_mv.quantize(Decimal("0.01")),
        largest_position_ticker=largest_ticker,
        largest_position_pct=largest_pct,
        sector_weights_pct=sector_weights,
        leveraged_exposure_pct=lev_pct,
        leveraged_tickers=sorted(leveraged_tickers),
        warnings=warnings,
    )


def challenge_proposed_buy(
    db: Session,
    ticker: str,
    proposed_amount_usd: Decimal,
) -> dict[str, str | bool | Decimal]:
    """Challenge a BUY/ADD proposal if it would breach single-stock concentration limits."""
    report = evaluate_portfolio_risk(db)
    if not report.snapshot_available or not report.total_value_usd or report.total_value_usd <= 0:
        return {
            "challenged": True,
            "reason": "Cannot verify post-trade concentration without a current holdings snapshot.",
            "projected_weight_pct": Decimal(0),
        }

    latest = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    existing = (
        db.query(Holding).filter_by(snapshot_id=latest.id, ticker=ticker.upper()).first()
        if latest
        else None
    )
    current_mv = existing.market_value_usd if (existing and existing.market_value_usd) else Decimal(0)
    new_total = report.total_value_usd + proposed_amount_usd
    projected_pct = (((current_mv + proposed_amount_usd) / new_total) * Decimal(100)).quantize(Decimal("0.01"))

    if projected_pct > SINGLE_STOCK_WARN_PCT:
        return {
            "challenged": True,
            "reason": (
                f"Proposed BUY of ${proposed_amount_usd} in {ticker.upper()} raises position weight to "
                f"{projected_pct}%, above the {SINGLE_STOCK_WARN_PCT}% single-stock threshold."
            ),
            "projected_weight_pct": projected_pct,
        }
    return {
        "challenged": False,
        "reason": f"Projected {ticker.upper()} weight of {projected_pct}% is within concentration limit.",
        "projected_weight_pct": projected_pct,
    }


# --- Diversification & Correlated Cluster Analytics ---

_FACTOR_BUCKETS: dict[str, tuple[str, Decimal]] = {
    # ticker -> (macro/factor cluster, leverage multiplier)
    "AAPL": ("US Big Tech / AI / Semis", Decimal(1)),
    "AMZN": ("US Big Tech / AI / Semis", Decimal(1)),
    "GOOG": ("US Big Tech / AI / Semis", Decimal(1)),
    "MSFT": ("US Big Tech / AI / Semis", Decimal(1)),
    "NVDA": ("US Big Tech / AI / Semis", Decimal(1)),
    "TQQQ": ("US Big Tech / AI / Semis", Decimal(3)),
    "USD": ("US Big Tech / AI / Semis", Decimal(2)),
    "SGOL": ("Metals & Commodities (Gold/Silver/Copper)", Decimal(1)),
    "VZLA": ("Metals & Commodities (Gold/Silver/Copper)", Decimal(1)),
    "COPX": ("Metals & Commodities (Gold/Silver/Copper)", Decimal(1)),
    "GSAT": ("Mid/Small-Cap Growth & Telecom/Mobility", Decimal(1)),
    "GRAB": ("Mid/Small-Cap Growth & Telecom/Mobility", Decimal(1)),
}


class ClusterExposure(BaseModel):
    cluster_name: str
    tickers: list[str]
    raw_weight_pct: Decimal
    leverage_adjusted_pct: Decimal


class DiversificationReport(BaseModel):
    snapshot_available: bool
    positions_count: int = 0
    effective_positions_n: Decimal = Decimal(0)
    hhi_index: Decimal = Decimal(0)
    top_1_pct: Decimal = Decimal(0)
    top_3_pct: Decimal = Decimal(0)
    top_5_pct: Decimal = Decimal(0)
    total_leverage_multiplier: Decimal = Decimal(1)
    clusters: list[ClusterExposure] = Field(default_factory=list)
    correlation_notes: list[str] = Field(default_factory=list)
    diversification_verdict: str = "UNAVAILABLE"


def evaluate_diversification(db: Session) -> DiversificationReport:
    """Compute HHI, Effective N, factor clusters, and leverage-adjusted overlap."""
    latest = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .first()
    )
    if latest is None:
        return DiversificationReport(snapshot_available=False)

    holdings = db.query(Holding).filter_by(snapshot_id=latest.id).all()
    total_mv = sum(
        (h.market_value_usd for h in holdings if h.market_value_usd is not None),
        Decimal(0),
    )
    if total_mv <= 0 or not holdings:
        return DiversificationReport(snapshot_available=True)

    weights: list[tuple[str, Decimal]] = []
    cluster_raw: dict[str, Decimal] = defaultdict(Decimal)
    cluster_adj: dict[str, Decimal] = defaultdict(Decimal)
    cluster_tickers: dict[str, list[str]] = defaultdict(list)
    total_adj = Decimal(0)

    for h in holdings:
        mv = h.market_value_usd or Decimal(0)
        w = (mv / total_mv) * Decimal(100)
        weights.append((h.ticker, w))
        cluster_name, mult = _FACTOR_BUCKETS.get(h.ticker, ("Other / Unclassified", Decimal(1)))
        cluster_raw[cluster_name] += w
        cluster_adj[cluster_name] += w * mult
        cluster_tickers[cluster_name].append(h.ticker)
        total_adj += w * mult

    weights.sort(key=lambda x: x[1], reverse=True)
    hhi = sum((w * w for _, w in weights), Decimal(0)).quantize(Decimal("0.1"))
    eff_n = (Decimal(10000) / hhi).quantize(Decimal("0.1")) if hhi > 0 else Decimal(0)

    top_1 = weights[0][1].quantize(Decimal("0.1"))
    top_3 = sum((w for _, w in weights[:3]), Decimal(0)).quantize(Decimal("0.1"))
    top_5 = sum((w for _, w in weights[:5]), Decimal(0)).quantize(Decimal("0.1"))
    lev_mult = (total_adj / Decimal(100)).quantize(Decimal("0.02"))

    clusters = [
        ClusterExposure(
            cluster_name=name,
            tickers=sorted(cluster_tickers[name]),
            raw_weight_pct=cluster_raw[name].quantize(Decimal("0.1")),
            leverage_adjusted_pct=cluster_adj[name].quantize(Decimal("0.1")),
        )
        for name in sorted(cluster_raw.keys(), key=lambda k: cluster_adj[k], reverse=True)
    ]

    notes: list[str] = []
    tech_cluster = next((c for c in clusters if "Big Tech" in c.cluster_name), None)
    if tech_cluster and tech_cluster.leverage_adjusted_pct >= Decimal(60):
        notes.append(
            f"High Tech/AI/Semis overlap: {tech_cluster.raw_weight_pct}% raw weight becomes "
            f"{tech_cluster.leverage_adjusted_pct}% effective exposure due to TQQQ (3x) and USD (2x). "
            "NVDA, USD, TQQQ, MSFT, AAPL, GOOG, AMZN tend to sell off together in Nasdaq drawdowns."
        )
    metals_cluster = next((c for c in clusters if "Metals" in c.cluster_name), None)
    if metals_cluster and len(metals_cluster.tickers) >= 2:
        notes.append(
            f"Correlated Metals cluster ({metals_cluster.raw_weight_pct}%): "
            f"{', '.join(metals_cluster.tickers)} all react to USD strength, real yields, and commodity cycles."
        )
    notes.append("100% USD-denominated: all holdings share common USD/INR currency exposure.")
    notes.append(
        "Statistical 60d/252d pairwise Pearson correlation (r) will unlock once daily historical price bars are loaded; "
        "above analysis uses deterministic factor-cluster overlap."
    )

    if hhi < Decimal(1500) and (not tech_cluster or tech_cluster.leverage_adjusted_pct < Decimal(75)):
        verdict = "MODERATELY DIVERSIFIED (Watch Tech/Leverage Overlap)"
    elif tech_cluster and tech_cluster.leverage_adjusted_pct >= Decimal(75):
        verdict = "CONCENTRATED IN TECH/AI (Amplified by Leveraged ETFs)"
    else:
        verdict = "MODERATELY CONCENTRATED"

    return DiversificationReport(
        snapshot_available=True,
        positions_count=len(holdings),
        effective_positions_n=eff_n,
        hhi_index=hhi,
        top_1_pct=top_1,
        top_3_pct=top_3,
        top_5_pct=top_5,
        total_leverage_multiplier=lev_mult,
        clusters=clusters,
        correlation_notes=notes,
        diversification_verdict=verdict,
    )
