"""Tests for Phase 5 Recommendation Engine."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from investment_os.db.models import AuditLog, Recommendation, RecommendationAction
from investment_os.engines.recommendations import (
    RecommendationDraft,
    ScopeViolationError,
    format_recommendation_telegram,
    publish_recommendation,
)
from investment_os.ingestion.pipeline import ImportPipeline

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def _make_draft(**overrides) -> RecommendationDraft:
    base = {
        "ticker": "NVDA",
        "company_name": "NVIDIA Corporation",
        "action": RecommendationAction.WATCH,
        "verified_price_usd": Decimal("125.57"),
        "price_timestamp": datetime(2026, 12, 11, 21, 0, tzinfo=UTC),
        "entry_exit_conditions": "Consider adding only below $115 with intact data center guidance.",
        "suggested_allocation_text": "Conditional: max 10-15% of US equity sleeve after risk check.",
        "thesis": "Leading GPU platform with strong software moat and enterprise AI demand.",
        "fundamental_evidence": "Sustained revenue growth and strong free cash flow generation per 10-Q.",
        "valuation_assessment": "Moderate premium vs semiconductor peers; wait for margin of safety.",
        "time_horizon": "3-5 years",
        "confidence": "MEDIUM",
        "risk_factors": "Customer concentration, export controls, cyclical capex digestion.",
        "invalidation_criteria": "Sustained gross margin compression below 60% or loss of CUDA moat.",
        "concentration_impact": "Adds to Technology/Semiconductor exposure.",
        "tax_implications": "FY2026-27 (New Tax Regime): foreign equity STCG/LTCG per versioned tax_rules; CA review recommended.",
        "source_urls": ["https://www.sec.gov/edgar/browse/?CIK=0001045810"],
        "data_freshness": "Verified closing quote < 24h old.",
        "agent_consensus_summary": "Research Scout constructive; Risk Manager flags tech overlap.",
    }
    base.update(overrides)
    return RecommendationDraft(**base)


@pytest.mark.parametrize("excluded", ["TQQQ", "SGOL", "USD", "COPX", "VZLA"])
def test_excludes_non_phase1_tickers(db_session, tmp_path, excluded):
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)
    with pytest.raises(ScopeViolationError):
        publish_recommendation(db_session, _make_draft(ticker=excluded))


def test_rejects_missing_evidence_or_invalid_price():
    with pytest.raises(ValidationError):
        _make_draft(verified_price_usd=Decimal(0))
    with pytest.raises(ValidationError):
        _make_draft(source_urls=[])
    with pytest.raises(ValidationError):
        _make_draft(price_timestamp=datetime(2026, 12, 11, 21, 0))  # naive datetime rejected


def test_publish_supersedes_challenges_risk_and_audits(db_session, tmp_path):
    ImportPipeline(db_session, archive_dir=tmp_path / "archive").import_file(FILE_HOLDINGS)

    r1 = publish_recommendation(db_session, _make_draft(action=RecommendationAction.WATCH))
    assert r1.status == "active"

    r2 = publish_recommendation(
        db_session,
        _make_draft(action=RecommendationAction.BUY, proposed_amount_usd=Decimal(5000)),
    )
    db_session.refresh(r1)
    assert r1.status == "superseded"
    assert r2.status == "active"
    assert "RISK CHALLENGE" in r2.concentration_impact
    assert "Disagreement" in r2.agent_consensus_summary

    assert db_session.query(Recommendation).count() == 2
    audit = db_session.query(AuditLog).filter_by(action="publish_recommendation").all()
    assert len(audit) == 2

    text = format_recommendation_telegram(r2, "NVIDIA Corporation")
    assert "BUY: NVDA (NVIDIA Corporation)" in text
    assert "Execute any trade manually." in text
