"""Tests for Phase 4: BaseAgent, all 9 specialist agents, risk engine, and versioned tax rules."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from investment_os.agents.base import AgentResult, BaseAgent
from investment_os.agents.specialists import (
    IndiaUsTaxStrategistAgent,
    StockResearchScoutAgent,
    run_all_agents,
)
from investment_os.core.pause import PauseController
from investment_os.db.models import (
    AgentExecution,
    AgentExecutionStatus,
    AgentOutput,
    TaxRule,
)
from investment_os.db.seeds.tax_rules import seed_tax_rules
from investment_os.engines.risk import (
    challenge_proposed_buy,
    evaluate_diversification,
    evaluate_portfolio_risk,
)
from investment_os.ingestion.pipeline import ImportPipeline

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


class _FlakyAgent(BaseAgent):
    agent_id = "flaky_test_agent"

    def __init__(self, db, should_fail: bool) -> None:
        super().__init__(db)
        self.should_fail = should_fail

    def execute(self, context: dict[str, Any]) -> AgentResult:
        if self.should_fail:
            raise RuntimeError("Upstream timeout")
        return AgentResult(agent_id=self.agent_id, summary="Recovered cleanly.")


def test_agent_respects_global_pause(db_session):
    PauseController(db_session).pause_all(actor="user:1")
    res = StockResearchScoutAgent(db_session).run()
    assert res.status == "skipped_paused"

    execs = db_session.query(AgentExecution).filter_by(agent_id="stock_research_scout").all()
    assert len(execs) == 1
    assert execs[0].status == AgentExecutionStatus.SKIPPED_PAUSED
    assert db_session.query(AgentOutput).count() == 0


def test_agent_recovers_safely_after_failure(db_session):
    res_fail = _FlakyAgent(db_session, should_fail=True).run()
    assert res_fail.status == "failed"
    assert res_fail.escalate_to_orchestrator is True

    res_ok = _FlakyAgent(db_session, should_fail=False).run()
    assert res_ok.status == "success"

    statuses = [
        e.status for e in db_session.query(AgentExecution).filter_by(agent_id="flaky_test_agent").all()
    ]
    assert statuses == [AgentExecutionStatus.FAILED, AgentExecutionStatus.SUCCESS]


def test_tax_rules_seed_and_agent_5_compliance(db_session):
    seed_tax_rules(db_session)
    seed_tax_rules(db_session)  # idempotent
    assert db_session.query(TaxRule).count() == 6

    res = IndiaUsTaxStrategistAgent(db_session).run(context={"financial_year": "FY2026-27"})
    assert res.status == "success"
    assert res.payload["financial_year"] == "FY2026-27"
    assert res.payload["tax_regime"] == "New Tax Regime"
    assert len(res.payload["rule_sources"]) == 6
    assert res.payload["ca_review_recommended"] is True
    assert any("lrs_remittance_details" in g for g in res.data_gaps)


def test_risk_engine_flags_leveraged_etfs_and_challenges_buy(db_session, tmp_path):
    pipeline = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    pipeline.import_file(FILE_FULL)
    pipeline.import_file(FILE_HOLDINGS)

    risk = evaluate_portfolio_risk(db_session)
    assert risk.snapshot_available is True
    assert set(risk.leveraged_tickers) == {"TQQQ", "USD"}
    assert risk.leveraged_exposure_pct > Decimal(0)
    assert any(w.code == "LEVERAGED_EXPOSURE" for w in risk.warnings)

    # Oversized BUY in NVDA should be challenged
    challenge = challenge_proposed_buy(db_session, "NVDA", Decimal(5000))
    assert challenge["challenged"] is True

    # Modest BUY in NVDA should pass concentration check
    ok = challenge_proposed_buy(db_session, "NVDA", Decimal(100))
    assert ok["challenged"] is False

    div = evaluate_diversification(db_session)
    assert div.snapshot_available is True
    assert div.positions_count == 12
    assert div.effective_positions_n > Decimal(0)
    assert div.total_leverage_multiplier > Decimal(1)
    assert any("Big Tech" in c.cluster_name for c in div.clusters)
    assert any("Metals" in c.cluster_name for c in div.clusters)


def test_all_9_agents_run_end_to_end(db_session, tmp_path):
    seed_tax_rules(db_session)
    pipeline = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    pipeline.import_file(FILE_FULL)
    pipeline.import_file(FILE_HOLDINGS)

    results = run_all_agents(db_session)
    assert len(results) == 9
    assert all(r.status == "success" for r in results.values())

    scout = results["stock_research_scout"]
    assert set(scout.payload["in_scope_tickers"]) == {
        "AAPL", "AMZN", "GOOG", "GRAB", "GSAT", "MSFT", "NVDA"
    }
    for excluded in ("TQQQ", "SGOL", "USD", "COPX", "VZLA"):
        assert excluded in scout.payload["excluded_tickers"]

    orchestrator = results["chief_strategist"]
    assert "portfolio_risk_manager" in orchestrator.payload["escalations"]
    assert len(orchestrator.payload["disagreements"]) > 0

    assert db_session.query(AgentExecution).count() == 9
    assert db_session.query(AgentOutput).count() == 9
