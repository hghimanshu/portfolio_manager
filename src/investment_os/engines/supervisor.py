"""Watchdog / Supervisor Orchestrator for Investment OS.

Continuously monitors all 9 specialist agents, data feeds, and core infrastructure
deterministically (0 LLM tokens when healthy) and alerts the user only when something
breaks, stalls, or goes stale.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from investment_os.bot.tab_ui import MetricRow, TabbedAnswer
from investment_os.core.config import Settings, get_settings
from investment_os.core.pause import PauseController
from investment_os.db.models import (
    AgentExecution,
    AgentExecutionStatus,
    Alert,
    AlertSeverity,
    DataIssue,
    DataIssueStatus,
    FxRate,
    MarketPrice,
    NewsEvent,
    PortfolioSnapshot,
)
from investment_os.providers.llm.clients import build_llm_client

ALL_AGENTS: list[tuple[str, str]] = [
    ("portfolio_manager", "A1 Portfolio"),
    ("us_market_intelligence", "A2 US Market"),
    ("stock_research_scout", "A3 Stock Scout"),
    ("portfolio_risk_manager", "A4 Risk Mgr"),
    ("india_us_tax_strategist", "A5 India–US Tax"),
    ("corporate_event_monitor", "A6 Event Monitor"),
    ("investor_behaviour_analyst", "A7 Behaviour"),
    ("compliance_audit", "A8 Compliance"),
    ("chief_investment_strategist", "A9 Strategist"),
]


class AgentHealthRow(BaseModel):
    agent_name: str
    label: str
    status: str  # HEALTHY | DEGRADED | FAILED | IDLE
    age_label: str
    detail: str


class FeedHealthRow(BaseModel):
    feed_name: str
    status: str  # HEALTHY | STALE | MISSING
    age_label: str
    detail: str


class SupervisorReport(BaseModel):
    overall_status: str  # HEALTHY | DEGRADED | CRITICAL
    checked_at: datetime
    healthy_agents: int
    total_agents: int = 9
    agents: list[AgentHealthRow] = Field(default_factory=list)
    feeds: list[FeedHealthRow] = Field(default_factory=list)
    infra: dict[str, str] = Field(default_factory=dict)
    anomalies: list[str] = Field(default_factory=list)
    is_paused: bool = False


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _format_age(dt: datetime | None, now: datetime) -> str:
    dt_u = _utc(dt)
    if dt_u is None:
        return "never"
    delta = now - dt_u
    secs = max(0, int(delta.total_seconds()))
    if secs < 60:
        return f"{secs}s ago"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m ago"
    hrs = mins // 60
    if hrs < 48:
        return f"{hrs}h ago"
    return f"{hrs // 24}d ago"


def run_supervisor_audit(
    db: Session,
    *,
    redis_client: Any = None,
    settings: Settings | None = None,
) -> SupervisorReport:
    """Audit all 9 specialist agents, data feeds, and core infra (0 LLM tokens)."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    anomalies: list[str] = []

    # 1. Core Infrastructure checks
    infra: dict[str, str] = {}
    try:
        db.execute(text("SELECT 1"))
        infra["PostgreSQL"] = "🟢 Connected"
    except SQLAlchemyError as exc:  # pragma: no cover - defensive
        infra["PostgreSQL"] = f"🔴 Error ({str(exc)[:40]})"
        anomalies.append("Database health check failed.")

    if redis_client is not None:
        try:
            redis_client.ping()
            infra["Redis"] = "🟢 Connected"
        except (RedisError, OSError):
            infra["Redis"] = "🟡 Unreachable (fallback active)"
            anomalies.append("Redis ping failed — using in-memory fallback.")
    else:
        infra["Redis"] = "🟡 Not attached"

    llm_client = build_llm_client(cfg)
    llm_name = getattr(llm_client, "provider_name", "none")
    infra["AI Brain"] = (
        f"🟢 {llm_name.title()}"
        if llm_name != "null"
        else "🔴 No LLM key configured"
    )
    if llm_name == "null":
        anomalies.append("No LLM API key configured (NullLLMClient active).")

    is_paused = PauseController(db=db, redis_client=redis_client).is_global_paused()
    infra["Scheduler"] = "🟡 PAUSED (/resume_all)" if is_paused else "🟢 Active"

    open_issues = db.query(DataIssue).filter_by(status=DataIssueStatus.OPEN).count()
    infra["Data Issues"] = "🟢 0 open" if open_issues == 0 else f"🟡 {open_issues} open"

    # 2. Specialist Agents Audit (all 9)
    agent_rows: list[AgentHealthRow] = []
    healthy_agents = 0
    failed_agents = 0
    stale_cutoff = now - timedelta(hours=36)

    for agent_key, label in ALL_AGENTS:
        last_exec = (
            db.query(AgentExecution)
            .filter_by(agent_id=agent_key)
            .order_by(AgentExecution.started_at.desc())
            .first()
        )
        if last_exec is None:
            agent_rows.append(
                AgentHealthRow(
                    agent_name=agent_key,
                    label=label,
                    status="IDLE",
                    age_label="never",
                    detail="Not run yet (tap /review to initialize)",
                )
            )
            continue

        age = _format_age(last_exec.started_at, now)
        started_u = _utc(last_exec.started_at)
        if last_exec.status == AgentExecutionStatus.FAILED:
            failed_agents += 1
            err = (last_exec.error_detail or "Unknown error")[:65]
            agent_rows.append(
                AgentHealthRow(
                    agent_name=agent_key,
                    label=label,
                    status="FAILED",
                    age_label=age,
                    detail=err,
                )
            )
            anomalies.append(f"{label} failed ({age}): {err}")
        elif last_exec.status == AgentExecutionStatus.SKIPPED_PAUSED:
            agent_rows.append(
                AgentHealthRow(
                    agent_name=agent_key,
                    label=label,
                    status="DEGRADED",
                    age_label=age,
                    detail="Skipped while paused",
                )
            )
        elif started_u and started_u < stale_cutoff and not is_paused:
            agent_rows.append(
                AgentHealthRow(
                    agent_name=agent_key,
                    label=label,
                    status="DEGRADED",
                    age_label=age,
                    detail="Stale (>36h since last run)",
                )
            )
            anomalies.append(f"{label} has not run in >36h (last: {age}).")
        else:
            healthy_agents += 1
            agent_rows.append(
                AgentHealthRow(
                    agent_name=agent_key,
                    label=label,
                    status="HEALTHY",
                    age_label=age,
                    detail="OK",
                )
            )

    # 3. Data Feeds Freshness Audit
    feeds: list[FeedHealthRow] = []

    latest_px = db.query(MarketPrice).order_by(MarketPrice.fetched_at.desc()).first()
    if latest_px is None:
        feeds.append(FeedHealthRow(feed_name="US Market Quotes", status="MISSING", age_label="never", detail="Run /sync_market"))
        anomalies.append("No US market prices synced yet.")
    else:
        px_age = _format_age(latest_px.fetched_at, now)
        is_stale = (_utc(latest_px.fetched_at) or now) < now - timedelta(hours=36)
        feeds.append(
            FeedHealthRow(
                feed_name="US Market Quotes",
                status="STALE" if is_stale else "HEALTHY",
                age_label=px_age,
                detail=f"{latest_px.ticker} @ ${latest_px.close}",
            )
        )
        if is_stale and not is_paused:
            anomalies.append(f"US Market Quotes are stale (last synced {px_age}).")

    latest_fx = db.query(FxRate).filter_by(pair="USD/INR").order_by(FxRate.fetched_at.desc()).first()
    if latest_fx is None:
        feeds.append(FeedHealthRow(feed_name="USD/INR FX", status="MISSING", age_label="never", detail="No FX rate cached"))
    else:
        fx_age = _format_age(latest_fx.fetched_at, now)
        feeds.append(
            FeedHealthRow(
                feed_name="USD/INR FX",
                status="HEALTHY",
                age_label=fx_age,
                detail=f"₹{latest_fx.rate}/$",
            )
        )

    latest_news = db.query(NewsEvent).order_by(NewsEvent.fetched_at.desc()).first()
    if latest_news is None:
        feeds.append(FeedHealthRow(feed_name="Holdings News", status="MISSING", age_label="never", detail="Run /sync_market"))
    else:
        n_age = _format_age(latest_news.fetched_at, now)
        feeds.append(
            FeedHealthRow(
                feed_name="Holdings News",
                status="HEALTHY",
                age_label=n_age,
                detail=f"{latest_news.source_name}",
            )
        )

    latest_us = (
        db.query(PortfolioSnapshot)
        .filter_by(source="indmoney_holdings_report")
        .order_by(PortfolioSnapshot.snapshot_date.desc())
        .first()
    )
    if latest_us is None:
        feeds.append(FeedHealthRow(feed_name="US Holdings Snapshot", status="MISSING", age_label="never", detail="Upload INDmoney .xlsx"))
    else:
        days_old = (now.date() - latest_us.snapshot_date).days
        st = "STALE" if days_old > 14 else "HEALTHY"
        feeds.append(
            FeedHealthRow(
                feed_name="US Holdings Snapshot",
                status=st,
                age_label=f"{days_old}d old",
                detail=f"as of {latest_us.snapshot_date}",
            )
        )

    # Overall status verdict
    if failed_agents > 0 or llm_name == "null" or infra["PostgreSQL"].startswith("🔴"):
        overall = "CRITICAL"
    elif anomalies:
        overall = "DEGRADED"
    else:
        overall = "HEALTHY"

    return SupervisorReport(
        overall_status=overall,
        checked_at=now,
        healthy_agents=healthy_agents,
        agents=agent_rows,
        feeds=feeds,
        infra=infra,
        anomalies=anomalies,
        is_paused=is_paused,
    )


def _dot(status: str) -> str:
    if status == "HEALTHY":
        return "🟢"
    if status in ("DEGRADED", "STALE", "IDLE"):
        return "🟡"
    return "🔴"


def build_supervisor_tabbed_card(report: SupervisorReport) -> TabbedAnswer:
    """Format a SupervisorReport into a clean 3-tab Mission Control card (Obsidian Mint style)."""
    status_badge = {
        "HEALTHY": "🟢 ALL SYSTEMS HEALTHY",
        "DEGRADED": "🟡 ATTENTION NEEDED",
        "CRITICAL": "🔴 ACTION REQUIRED",
    }.get(report.overall_status, "🟡 CHECK")

    tldr = f"{status_badge} — {report.healthy_agents}/{report.total_agents} agents healthy."
    summary_bullets: list[str] = [
        f"{k}: {v}" for k, v in report.infra.items()
    ]
    if report.anomalies:
        summary_bullets.append(f"Issues ({len(report.anomalies)}): {report.anomalies[0]}")

    # Tab 2 (Numbers -> Agents 9/9 grid)
    agent_metrics = [
        MetricRow(
            label=f"{_dot(a.status)} {a.label}",
            value=f"{a.status} · {a.age_label}" if a.status == "HEALTHY" else f"{a.status} ({a.detail[:32]})",
        )
        for a in report.agents
    ]

    # Tab 3 (Next Steps -> Feeds & Actions)
    feed_steps = [
        f"{_dot(f.status)} {f.feed_name} — {f.detail} ({f.age_label})"
        for f in report.feeds
    ]
    if report.anomalies:
        feed_steps.append("Run /sync_market or /review to refresh stale feeds/agents.")

    return TabbedAnswer(
        title="💠 System Mission Control",
        tldr=tldr,
        summary_bullets=summary_bullets[:5],
        metrics=agent_metrics,
        next_steps=feed_steps[:5],
        tab_labels={
            "summary": "💠 Overview",
            "numbers": "🤖 Agents (9)",
            "steps": "📡 Feeds",
        },
    )


def persist_supervisor_alert_if_needed(db: Session, report: SupervisorReport) -> Alert | None:
    """Create a 6-hour deduplicated Watchdog Alert if the system is degraded or critical."""
    if report.overall_status == "HEALTHY" or not report.anomalies:
        return None
    bucket = report.checked_at.strftime("%Y-%m-%d") + f"-b{report.checked_at.hour // 6}"
    sig = "|".join(sorted(report.anomalies[:3]))
    dedup_key = hashlib.sha256(f"SUPERVISOR|{bucket}|{sig}".encode()).hexdigest()
    if db.query(Alert).filter_by(dedup_key=dedup_key).first() is not None:
        return None

    sev = AlertSeverity.CRITICAL if report.overall_status == "CRITICAL" else AlertSeverity.HIGH
    alert = Alert(
        dedup_key=dedup_key,
        severity=sev,
        alert_type="supervisor_watchdog",
        title=f"Watchdog Alert: {report.overall_status} ({len(report.anomalies)} issue(s))",
        why_it_matters=" | ".join(report.anomalies[:4]),
        action_required="Run /supervisor in Telegram to inspect affected agents & feeds.",
    )
    db.add(alert)
    db.commit()
    return alert
