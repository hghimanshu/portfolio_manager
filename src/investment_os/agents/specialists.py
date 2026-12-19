"""Implementation of all 9 specialist agents (A1-A9) for Investment OS."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from investment_os.agents.base import AgentResult, BaseAgent
from investment_os.db.models import (
    Alert,
    AlertSeverity,
    CorporateAction,
    CorporateActionStatus,
    DataIssue,
    DataIssueStatus,
    FxRate,
    InvestorProfile,
    NewsEvent,
    SecurityMaster,
    TaxRule,
    Transaction,
    UserFeedback,
)
from investment_os.engines.portfolio import reconcile_latest_snapshot
from investment_os.engines.risk import evaluate_portfolio_risk
from investment_os.providers.freshness import check_data_freshness


class PortfolioManagerAgent(BaseAgent):
    """A1: Reconciles ledger vs snapshot, flags mismatches and unavailable XIRR."""

    agent_id = "portfolio_manager"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        summary = reconcile_latest_snapshot(self._db, persist_findings=False)
        mismatches = [r.ticker for r in summary.reconciliation if r.status == "MISMATCH"]
        gaps: list[str] = []
        if not summary.snapshot_available:
            gaps.append("No live holdings snapshot imported yet.")
        if summary.xirr_status == "UNAVAILABLE":
            gaps.append(f"XIRR unavailable: {summary.xirr_reason}")
        if mismatches:
            gaps.append(f"Ledger/snapshot quantity mismatch for: {', '.join(mismatches)}.")

        msg = (
            f"Snapshot: {'available (' + str(summary.snapshot_date) + ')' if summary.snapshot_available else 'MISSING'} | "
            f"Positions: {summary.positions_count} | Mismatches: {len(mismatches)} | XIRR: {summary.xirr_status}."
        )
        return AgentResult(
            agent_id=self.agent_id,
            summary=msg,
            confidence="HIGH" if (summary.snapshot_available and not mismatches) else "MEDIUM",
            data_gaps=gaps,
            escalate_to_orchestrator=bool(mismatches or not summary.snapshot_available),
            payload=summary.model_dump(mode="json"),
        )


class UsMarketIntelAgent(BaseAgent):
    """A2: Summarizes latest cached FX and US macro environment."""

    agent_id = "us_market_intel"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        latest_fx = (
            self._db.query(FxRate)
            .filter_by(pair="USD/INR")
            .order_by(FxRate.rate_date.desc())
            .first()
        )
        gaps: list[str] = []
        payload: dict[str, Any] = {}
        if latest_fx:
            payload["usd_inr_spot"] = str(latest_fx.rate)
            payload["usd_inr_date"] = latest_fx.rate_date.isoformat()
            payload["usd_inr_source"] = latest_fx.source_url
        else:
            gaps.append("No cached USD/INR FX rate in database.")
        gaps.append("Live FRED / index feed requires configured API keys and scheduled ingestion.")

        return AgentResult(
            agent_id=self.agent_id,
            summary="US market macro pulse generated from cached verified data only.",
            confidence="MEDIUM" if latest_fx else "LOW",
            data_gaps=gaps,
            assumptions=["Separates verified macro prints from analyst interpretation."],
            payload=payload,
        )


class StockResearchScoutAgent(BaseAgent):
    """A3: Evaluates ONLY Phase 1 individual US equities (excludes ETFs/leveraged/unclassified)."""

    agent_id = "stock_research_scout"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        universe = (
            self._db.query(SecurityMaster)
            .filter_by(in_phase1_universe=True, is_active=True)
            .order_by(SecurityMaster.ticker.asc())
            .all()
        )
        tickers = [s.ticker for s in universe]
        excluded = [
            s.ticker
            for s in self._db.query(SecurityMaster).filter_by(in_phase1_universe=False).all()
        ]
        from investment_os.db.models import CompanyFundamental

        fund_rows = (
            self._db.query(CompanyFundamental)
            .filter(CompanyFundamental.ticker.in_(tickers))
            .order_by(CompanyFundamental.fetched_at.desc())
            .all()
            if tickers
            else []
        )
        latest_pe: dict[str, str] = {}
        for fr in fund_rows:
            if fr.ticker not in latest_pe and fr.pe_ratio is not None:
                latest_pe[fr.ticker] = f"{fr.pe_ratio:.1f}x"

        sec_filings = (
            self._db.query(NewsEvent)
            .filter_by(event_type="sec_filing")
            .order_by(NewsEvent.event_timestamp.desc())
            .limit(10)
            .all()
        )
        gaps = []
        if not latest_pe:
            gaps.append("No persisted FMP fundamentals yet — run weekly fundamentals sync.")
        if not sec_filings:
            gaps.append("No persisted SEC EDGAR filings yet — run weekly filings sync.")

        llm_note = self._llm.generate(
            system_prompt="You are an equity research analyst. Never invent prices or promote hype.",
            user_prompt=(
                f"Phase 1 US stock universe: {', '.join(tickers)}. "
                f"Persisted P/E ratios: {latest_pe or 'none'}. "
                f"Recent SEC filings: {[f.headline for f in sec_filings[:5]]}."
            ),
            tier="cloud_primary",
        )
        return AgentResult(
            agent_id=self.agent_id,
            summary=(
                f"Phase 1 research scope verified: {len(tickers)} equities | "
                f"Fundamentals: {len(latest_pe)}/{len(tickers)} | SEC filings tracked: {len(sec_filings)}."
            ),
            confidence="HIGH" if (latest_pe and sec_filings) else "MEDIUM",
            data_gaps=gaps,
            payload={
                "in_scope_tickers": tickers,
                "excluded_tickers": sorted(excluded),
                "pe_ratios": latest_pe,
                "sec_filings_count": len(sec_filings),
                "llm_available": llm_note.available,
            },
            tokens_used=llm_note.tokens_used,
        )


class PortfolioRiskManagerAgent(BaseAgent):
    """A4: Deterministic concentration, sector overlap, and leveraged ETF risk check."""

    agent_id = "portfolio_risk_manager"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        risk = evaluate_portfolio_risk(self._db)
        gaps: list[str] = []
        if not risk.snapshot_available:
            gaps.append("Holdings snapshot required for portfolio risk metrics.")
        has_high = any(w.severity == "HIGH" for w in risk.warnings)
        summary = (
            f"Largest: {risk.largest_position_ticker} ({risk.largest_position_pct}%) | "
            f"Leveraged ETF exposure: {risk.leveraged_exposure_pct}% | Warnings: {len(risk.warnings)}."
            if risk.snapshot_available
            else "Risk evaluation unavailable: no holdings snapshot."
        )
        return AgentResult(
            agent_id=self.agent_id,
            summary=summary,
            confidence="HIGH" if risk.snapshot_available else "LOW",
            data_gaps=gaps,
            escalate_to_orchestrator=has_high,
            payload=risk.model_dump(mode="json"),
        )


class IndiaUsTaxStrategistAgent(BaseAgent):
    """A5: Reads versioned `tax_rules` DB table (never hardcoded tax rates)."""

    agent_id = "india_us_tax_strategist"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        fy = str(context.get("financial_year", "FY2026-27"))
        regime_row = self._db.query(InvestorProfile).filter_by(field_key="tax_regime").first()
        tax_regime = str(regime_row.field_value.get("value", "Unknown")) if regime_row else "Unknown"

        rules = self._db.query(TaxRule).filter_by(financial_year=fy).all()
        rule_sources = [
            {
                "rule_code": r.rule_code,
                "source_name": r.official_source_name,
                "source_url": r.official_source_url,
                "confidence": r.confidence,
                "requires_ca_review": r.requires_ca_review,
            }
            for r in rules
        ]
        gaps: list[str] = []
        for missing_key in ("lrs_remittance_details", "carried_forward_capital_losses"):
            row = self._db.query(InvestorProfile).filter_by(field_key=missing_key).first()
            if row is None or row.field_value.get("value") is None:
                gaps.append(f"Profile field '{missing_key}' is not yet confirmed.")
        if not rules:
            gaps.append(f"No versioned tax_rules found for {fy}.")

        ca_review = any(r.requires_ca_review for r in rules) or not rules
        return AgentResult(
            agent_id=self.agent_id,
            summary=f"Tax review for {fy} ({tax_regime}): {len(rules)} versioned rules loaded; CA review recommended={ca_review}.",
            confidence="MEDIUM" if rules else "LOW",
            data_gaps=gaps,
            assumptions=[
                f"Applicable Financial Year: {fy}",
                f"Tax Regime: {tax_regime}",
                "INR tax computations require SBI TTBR (Rule 115), not spot FX.",
            ],
            escalate_to_orchestrator=bool(gaps),
            payload={
                "financial_year": fy,
                "tax_regime": tax_regime,
                "rule_sources": rule_sources,
                "ca_review_recommended": ca_review,
            },
        )


class EventAlertMonitorAgent(BaseAgent):
    """A6: Scans recent news_events and creates deduplicated high-signal alerts."""

    agent_id = "event_alert_monitor"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=72)
        recent_events = (
            self._db.query(NewsEvent)
            .filter(NewsEvent.event_timestamp >= cutoff)
            .all()
        )
        created = 0
        for ev in recent_events:
            dedup_key = f"news:{ev.ticker or 'MACRO'}:{ev.content_hash[:16]}"
            exists = (
                self._db.query(Alert)
                .filter(Alert.dedup_key == dedup_key, Alert.created_at >= cutoff)
                .first()
            )
            if exists is not None:
                continue
            self._db.add(
                Alert(
                    ticker=ev.ticker,
                    severity=AlertSeverity.INFO,
                    alert_type=ev.event_type,
                    dedup_key=dedup_key,
                    title=ev.headline[:250],
                    why_it_matters=ev.summary[:500] or "Recent holding/macro event detected.",
                    action_required="Review source link and assess impact on thesis.",
                    sent_via_telegram=False,
                )
            )
            created += 1
        if created:
            self._db.commit()

        return AgentResult(
            agent_id=self.agent_id,
            summary=f"Scanned {len(recent_events)} recent events; created {created} deduplicated alerts.",
            confidence="HIGH",
            payload={"events_scanned": len(recent_events), "alerts_created": created},
        )


class BehaviourAnalystAgent(BaseAgent):
    """A7: Evaluates decision patterns & Decision Journal coverage."""

    agent_id = "behaviour_analyst"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        total_txns = self._db.query(Transaction).count()
        sells = self._db.query(Transaction).filter_by(txn_type="SELL").count()
        journals = (
            self._db.query(UserFeedback)
            .filter_by(feedback_type="decision_journal")
            .order_by(UserFeedback.created_at.desc())
            .all()
        )
        journal_count = len(journals)
        gaps = (
            ["Log trade theses with /journal <TICKER> <reason> to unlock full behavioural scoring."]
            if journal_count == 0
            else []
        )
        return AgentResult(
            agent_id=self.agent_id,
            summary=(
                f"Reviewed {total_txns} trades ({sells} sells) & {journal_count} Decision Journal entry(ies)."
            ),
            confidence="HIGH" if journal_count >= 3 else ("MEDIUM" if total_txns else "LOW"),
            data_gaps=gaps,
            payload={
                "total_transactions": total_txns,
                "sell_transactions": sells,
                "journal_entries": journal_count,
                "recent_journal_notes": [j.user_note for j in journals[:5]],
            },
        )


class ComplianceAuditAgent(BaseAgent):
    """A8: Audits data freshness, open discrepancies, proposed splits, and missing profile fields."""

    agent_id = "compliance_audit"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        freshness = check_data_freshness(self._db)
        open_issues = self._db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count()
        proposed_splits = (
            self._db.query(CorporateAction)
            .filter_by(status=CorporateActionStatus.PROPOSED)
            .count()
        )
        unconfirmed_profile = (
            self._db.query(InvestorProfile)
            .filter_by(needs_reconfirmation=True)
            .count()
        )
        gaps: list[str] = []
        if freshness.has_stale_or_missing:
            gaps.append("One or more Phase 1 market prices or USD/INR FX rates are STALE or MISSING.")
        if open_issues > 0:
            gaps.append(f"{open_issues} open data discrepancy issue(s) require review.")
        if proposed_splits > 0:
            gaps.append(f"{proposed_splits} proposed corporate action(s) await user confirmation.")

        return AgentResult(
            agent_id=self.agent_id,
            summary=(
                f"Audit: open_issues={open_issues}, proposed_splits={proposed_splits}, "
                f"unconfirmed_profile={unconfirmed_profile}, stale_or_missing_data={freshness.has_stale_or_missing}."
            ),
            confidence="HIGH",
            data_gaps=gaps,
            escalate_to_orchestrator=bool(gaps),
            payload={
                "open_issues": open_issues,
                "proposed_corporate_actions": proposed_splits,
                "unconfirmed_profile_fields": unconfirmed_profile,
                "freshness_has_issues": freshness.has_stale_or_missing,
            },
        )


class ChiefInvestmentStrategistAgent(BaseAgent):
    """A9: Coordinates specialist outputs, surfaces disagreements, never gives unlicensed advice."""

    agent_id = "chief_strategist"

    def execute(self, context: dict[str, Any]) -> AgentResult:
        specialist_results: list[AgentResult] = context.get("specialist_results", [])
        escalations = [r.agent_id for r in specialist_results if r.escalate_to_orchestrator]
        all_gaps: list[str] = []
        for r in specialist_results:
            all_gaps.extend(f"[{r.agent_id}] {g}" for g in r.data_gaps)

        disagreements: list[str] = []
        if "portfolio_risk_manager" in escalations and any(
            r.agent_id == "stock_research_scout" for r in specialist_results
        ):
            disagreements.append(
                "Risk Manager raised HIGH warnings (concentration or leveraged ETF exposure). "
                "New BUY/ADD ideas must pass concentration review before acting."
            )

        summary = (
            f"Synthesized {len(specialist_results)} specialist reports | "
            f"Escalations: {len(escalations)} ({', '.join(escalations) or 'none'}) | "
            f"Advisory only — not a licensed financial advisor."
        )
        return AgentResult(
            agent_id=self.agent_id,
            summary=summary,
            confidence="MEDIUM" if not escalations else "LOW",
            data_gaps=all_gaps,
            assumptions=["Investment OS provides research and decision support only; user executes all trades."],
            escalate_to_orchestrator=False,
            payload={
                "escalations": escalations,
                "disagreements": disagreements,
                "advisory_disclaimer": "Not a SEBI/SEC registered investment advisor. No guaranteed returns.",
            },
        )


def run_all_agents(db, llm=None, redis_client=None, trigger: str = "scheduled") -> dict[str, AgentResult]:
    """Run specialists A1-A8, then orchestrator A9 with their outputs."""
    specialists: list[BaseAgent] = [
        PortfolioManagerAgent(db, llm, redis_client),
        UsMarketIntelAgent(db, llm, redis_client),
        StockResearchScoutAgent(db, llm, redis_client),
        PortfolioRiskManagerAgent(db, llm, redis_client),
        IndiaUsTaxStrategistAgent(db, llm, redis_client),
        EventAlertMonitorAgent(db, llm, redis_client),
        BehaviourAnalystAgent(db, llm, redis_client),
        ComplianceAuditAgent(db, llm, redis_client),
    ]
    results: dict[str, AgentResult] = {}
    collected: list[AgentResult] = []
    for agent in specialists:
        res = agent.run(trigger=trigger)
        results[agent.agent_id] = res
        collected.append(res)

    orchestrator = ChiefInvestmentStrategistAgent(db, llm, redis_client)
    results[orchestrator.agent_id] = orchestrator.run(
        context={"specialist_results": collected},
        trigger=trigger,
    )
    return results
