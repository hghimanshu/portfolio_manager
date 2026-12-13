"""Phase 5 Recommendation Engine: 16-field contract, universe gatekeeper & audit trail."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from investment_os.db.models import (
    AuditLog,
    Recommendation,
    RecommendationAction,
    SecurityMaster,
)
from investment_os.engines.risk import challenge_proposed_buy


class ScopeViolationError(ValueError):
    """Raised when a ticker outside the Phase 1 stock universe is submitted."""


class RecommendationDraft(BaseModel):
    """Strict 16-field recommendation payload enforced before publishing."""

    ticker: str = Field(min_length=1)
    company_name: str = Field(min_length=1)
    action: RecommendationAction
    verified_price_usd: Decimal = Field(gt=Decimal(0))
    price_timestamp: datetime
    entry_exit_conditions: str = Field(min_length=5)
    suggested_allocation_text: str = Field(min_length=5)
    thesis: str = Field(min_length=10)
    fundamental_evidence: str = Field(min_length=10)
    valuation_assessment: str = Field(min_length=5)
    time_horizon: str = Field(min_length=3)
    confidence: Literal["HIGH", "MEDIUM", "LOW"]
    risk_factors: str = Field(min_length=5)
    invalidation_criteria: str = Field(min_length=5)
    concentration_impact: str = Field(min_length=5)
    tax_implications: str = Field(min_length=10)
    source_urls: list[str] = Field(min_length=1)
    data_freshness: str = Field(min_length=5)
    agent_consensus_summary: str = Field(min_length=5)
    proposed_amount_usd: Decimal | None = None

    @field_validator("ticker")
    @classmethod
    def upper_ticker(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("price_timestamp")
    @classmethod
    def require_tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("price_timestamp must be timezone-aware.")
        return v

    @field_validator("source_urls")
    @classmethod
    def validate_urls(cls, urls: list[str]) -> list[str]:
        for url in urls:
            if not url.startswith(("http://", "https://")):
                raise ValueError(f"Invalid source URL: {url}")
        return urls


def publish_recommendation(
    db: Session,
    draft: RecommendationDraft,
    actor: str = "agent:chief_strategist",
) -> Recommendation:
    """Validate scope, apply Risk Manager BUY check, supersede old rec, and audit."""
    sec = db.get(SecurityMaster, draft.ticker)
    if sec is None or not sec.in_phase1_universe:
        raise ScopeViolationError(
            f"Ticker '{draft.ticker}' is excluded from the Phase 1 US individual-stock "
            "recommendation universe."
        )

    concentration_note = draft.concentration_impact
    consensus_note = draft.agent_consensus_summary

    if (
        draft.action in (RecommendationAction.STRONG_BUY, RecommendationAction.BUY, RecommendationAction.ADD)
        and draft.proposed_amount_usd is not None
    ):
        challenge = challenge_proposed_buy(db, draft.ticker, draft.proposed_amount_usd)
        if challenge["challenged"]:
            concentration_note = f"{concentration_note} | RISK CHALLENGE: {challenge['reason']}"
            consensus_note = f"{consensus_note} | Disagreement: Risk Manager challenged BUY."

    # Mark any prior active recommendation for this ticker as superseded
    prior = (
        db.query(Recommendation)
        .filter_by(ticker=draft.ticker, status="active")
        .all()
    )
    for old in prior:
        old.status = "superseded"

    rec = Recommendation(
        ticker=draft.ticker,
        action=draft.action,
        verified_price_usd=draft.verified_price_usd,
        price_timestamp=draft.price_timestamp,
        entry_exit_conditions=draft.entry_exit_conditions,
        suggested_allocation_text=draft.suggested_allocation_text,
        thesis=draft.thesis,
        fundamental_evidence=draft.fundamental_evidence,
        valuation_assessment=draft.valuation_assessment,
        time_horizon=draft.time_horizon,
        confidence=draft.confidence,
        risk_factors=draft.risk_factors,
        invalidation_criteria=draft.invalidation_criteria,
        concentration_impact=concentration_note,
        tax_implications=draft.tax_implications,
        source_urls=draft.source_urls,
        data_freshness=draft.data_freshness,
        agent_consensus_summary=consensus_note,
        status="active",
    )
    db.add(rec)
    db.flush()

    db.add(
        AuditLog(
            actor=actor,
            action="publish_recommendation",
            entity_type="recommendations",
            entity_id=str(rec.id),
            details={
                "ticker": rec.ticker,
                "action": rec.action.value,
                "verified_price_usd": str(rec.verified_price_usd),
                "confidence": rec.confidence,
                "superseded_count": len(prior),
            },
        )
    )
    db.commit()
    db.refresh(rec)
    return rec


def format_recommendation_telegram(rec: Recommendation, company_name: str | None = None) -> str:
    """Format a recommendation for Telegram (explicitly advisory; manual execution only)."""
    label = rec.action.value.replace("_", " ")
    name = f" ({company_name})" if company_name else ""
    return (
        f"{label}: {rec.ticker}{name}\n"
        f"Verified Price: ${rec.verified_price_usd} (as of {rec.price_timestamp.isoformat()})\n"
        f"Conditions: {rec.entry_exit_conditions}\n"
        f"Sizing: {rec.suggested_allocation_text}\n"
        f"Horizon: {rec.time_horizon} | Confidence: {rec.confidence}\n"
        f"Thesis: {rec.thesis}\n"
        f"Fundamentals: {rec.fundamental_evidence}\n"
        f"Valuation: {rec.valuation_assessment}\n"
        f"Risks: {rec.risk_factors}\n"
        f"Invalidation: {rec.invalidation_criteria}\n"
        f"Concentration: {rec.concentration_impact}\n"
        f"India-US Tax: {rec.tax_implications}\n"
        f"Freshness: {rec.data_freshness}\n"
        f"Sources: {', '.join(rec.source_urls)}\n"
        "Note: Research decision-support only. Execute any trade manually."
    )
