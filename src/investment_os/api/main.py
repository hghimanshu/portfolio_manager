"""FastAPI service: healthchecks and internal system status."""

import html
from datetime import UTC, datetime
from typing import Annotated, Any

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from investment_os import __version__
from investment_os.core.config import Settings, get_settings
from investment_os.core.logging import configure_logging
from investment_os.core.pause import PauseController
from investment_os.db.base import get_db
from investment_os.db.models import Holding, PortfolioSnapshot, SecurityMaster, UserFeedback
from investment_os.engines.analytics import evaluate_goal_trajectory, evaluate_us_estate_tax
from investment_os.engines.multi_asset import evaluate_multi_asset_allocation
from investment_os.engines.portfolio import compute_provisional_xirr
from investment_os.engines.risk import (
    compute_statistical_risk_metrics,
    evaluate_diversification,
    evaluate_portfolio_risk,
)

settings = get_settings()
configure_logging(settings.log_level)

app = FastAPI(
    title="Investment OS API",
    version=__version__,
    description="Decision-support & investment research backend (zero trading capability).",
)


def _check_admin_token(
    cfg: Annotated[Settings, Depends(get_settings)],
    authorization: str | None = Header(default=None),
) -> None:
    if cfg.api_admin_token:
        expected = f"Bearer {cfg.api_admin_token}"
        if authorization != expected:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing admin token.",
            )


@app.get("/health")
def health(
    db: Annotated[Session, Depends(get_db)],
    cfg: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Check PostgreSQL and Redis connectivity."""
    db_ok = False
    redis_ok = False

    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except SQLAlchemyError:
        db_ok = False

    try:
        client = redis.from_url(cfg.redis_url, socket_connect_timeout=2)
        redis_ok = bool(client.ping())
    except (redis.RedisError, OSError):
        redis_ok = False

    overall = "ok" if (db_ok and redis_ok) else "degraded"
    return {
        "status": overall,
        "version": __version__,
        "timestamp": datetime.now(UTC).isoformat(),
        "checks": {"postgres": db_ok, "redis": redis_ok},
    }


@app.get("/system/status", dependencies=[Depends(_check_admin_token)])
def system_status(
    db: Annotated[Session, Depends(get_db)],
    cfg: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Return global pause state and Phase 1 universe configuration."""
    try:
        r_client = redis.from_url(cfg.redis_url, socket_connect_timeout=2)
    except (redis.RedisError, OSError):
        r_client = None

    pause_ctrl = PauseController(db=db, redis_client=r_client)
    in_scope = [
        row.ticker
        for row in db.query(SecurityMaster).filter_by(in_phase1_universe=True, is_active=True).all()
    ]
    return {
        "global_paused": pause_ctrl.is_global_paused(),
        "phase_1_universe": sorted(in_scope),
        "trading_enabled": False,
    }


@app.get("/api/dashboard/summary", dependencies=[Depends(_check_admin_token)])
def dashboard_summary(db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
    """Read-only JSON summary for the Investment OS private web dashboard."""
    ma = evaluate_multi_asset_allocation(db)
    risk = evaluate_portfolio_risk(db)
    div = evaluate_diversification(db)
    stat = compute_statistical_risk_metrics(db)
    xirr = compute_provisional_xirr(db)
    goal = evaluate_goal_trajectory(db)
    estate = evaluate_us_estate_tax(db)
    journals = (
        db.query(UserFeedback)
        .filter_by(feedback_type="decision_journal")
        .order_by(UserFeedback.created_at.desc())
        .limit(10)
        .all()
    )
    return {
        "trading_enabled": False,
        "multi_asset": ma.model_dump(mode="json"),
        "provisional_xirr": xirr.model_dump(mode="json"),
        "risk": risk.model_dump(mode="json"),
        "diversification": div.model_dump(mode="json"),
        "statistical_risk": stat.model_dump(mode="json"),
        "goal": goal.model_dump(mode="json"),
        "us_estate_tax": estate.model_dump(mode="json"),
        "decision_journal": [
            {"note": j.user_note, "created_at": j.created_at.isoformat()} for j in journals
        ],
    }


@app.get("/dashboard", response_class=HTMLResponse)
def read_only_dashboard(db: Annotated[Session, Depends(get_db)]) -> HTMLResponse:
    """Private read-only dark-mode web dashboard (bound to 127.0.0.1 / Tailscale only)."""
    from investment_os.engines.supervisor import run_supervisor_audit

    ma = evaluate_multi_asset_allocation(db)
    risk = evaluate_portfolio_risk(db)
    div = evaluate_diversification(db)
    xirr = compute_provisional_xirr(db)
    goal = evaluate_goal_trajectory(db)
    estate = evaluate_us_estate_tax(db)
    sup = run_supervisor_audit(db)

    latest_snaps = (
        db.query(PortfolioSnapshot)
        .order_by(PortfolioSnapshot.snapshot_date.desc(), PortfolioSnapshot.created_at.desc())
        .all()
    )
    seen_src: set[str] = set()
    holdings_rows_html: list[str] = []
    secs = {s.ticker: s for s in db.query(SecurityMaster).all()}
    for snap in latest_snaps:
        if snap.source in seen_src:
            continue
        seen_src.add(snap.source)
        for h in db.query(Holding).filter_by(snapshot_id=snap.id).order_by(Holding.market_value_usd.desc()).all():
            sec = secs.get(h.ticker)
            cur = "₹" if (sec and sec.currency == "INR") else "$"
            pnl_val = h.unrealised_pnl_usd or 0
            pnl_cls = "pos" if pnl_val >= 0 else "neg"
            holdings_rows_html.append(
                f"<tr><td><b>{html.escape(h.ticker)}</b></td>"
                f"<td>{html.escape(sec.asset_class.value if sec else 'other')}</td>"
                f"<td>{h.quantity:.4f}</td>"
                f"<td>{cur}{h.market_value_usd:,.2f}</td>"
                f"<td class='{pnl_cls}'>{cur}{pnl_val:+,.2f}</td></tr>"
            )

    bucket_bars = "".join(
        f"<div class='bar-row'><span>{html.escape(b.label)} ({b.weight_pct}%)</span>"
        f"<div class='track'><div class='fill' style='width:{min(100, float(b.weight_pct))}%'></div></div>"
        f"<span>₹{b.value_inr:,}</span></div>"
        for b in ma.buckets
    )
    warnings_html = "".join(
        f"<li><b>[{html.escape(w.severity)}]</b> {html.escape(w.message)}</li>"
        for w in risk.warnings
    ) or "<li>No active risk warnings.</li>"

    sup_cls = "pos" if sup.overall_status == "HEALTHY" else ("warn" if sup.overall_status == "DEGRADED" else "neg")
    agent_pills = "".join(
        f"<span class='pill {'pill-ok' if a.status == 'HEALTHY' else ('pill-warn' if a.status in ('DEGRADED', 'IDLE') else 'pill-err')}'>"
        f"{html.escape(a.label)} · {html.escape(a.status)}</span>"
        for a in sup.agents
    )
    feed_pills = "".join(
        f"<span class='pill {'pill-ok' if f.status == 'HEALTHY' else ('pill-warn' if f.status == 'STALE' else 'pill-err')}'>"
        f"{html.escape(f.feed_name)} ({html.escape(f.age_label)})</span>"
        for f in sup.feeds
    )

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Investment OS — Obsidian Mint Dashboard</title>
<style>
  :root {{
    --bg:#070D12; --card:#0D161D; --elev:#13202A; --border:#1C2F3B;
    --accent:#2DD4BF; --mint:#34D399; --amber:#FBBF24; --coral:#FB7185;
    --text:#F0FDFA; --muted:#8BA3B0;
  }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Inter', sans-serif; background:var(--bg); color:var(--text); margin:0; padding:24px; }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  h1 {{ display:flex; align-items:center; gap:12px; font-weight:700; letter-spacing:-.02em; }}
  h3 {{ margin-top:0; color:var(--accent); font-size:15px; text-transform:uppercase; letter-spacing:.06em; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:14px; margin:18px 0; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px; }}
  .k {{ font-size:11px; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }}
  .v {{ font-size:24px; font-weight:700; margin-top:6px; color:var(--text); }}
  .sub {{ font-size:13px; color:var(--muted); margin-top:4px; }}
  .bar-row {{ display:grid; grid-template-columns:240px 1fr 110px; gap:10px; align-items:center; margin:10px 0; font-size:14px; }}
  .track {{ background:var(--elev); height:10px; border-radius:99px; overflow:hidden; }}
  .fill {{ background:linear-gradient(90deg, var(--accent), var(--mint)); height:100%; border-radius:99px; }}
  table {{ width:100%; border-collapse:collapse; font-size:14px; }}
  th {{ color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; letter-spacing:.04em; }}
  th,td {{ text-align:left; padding:10px 8px; border-bottom:1px solid var(--border); }}
  .pos {{ color:var(--mint); }} .warn {{ color:var(--amber); }} .neg {{ color:var(--coral); }}
  .badge {{ display:inline-block; background:rgba(45,212,191,0.12); color:var(--accent); border:1px solid rgba(45,212,191,0.3); padding:4px 12px; border-radius:99px; font-size:12px; font-weight:500; }}
  .pills {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }}
  .pill {{ font-size:12px; padding:4px 10px; border-radius:99px; border:1px solid var(--border); background:var(--elev); }}
  .pill-ok {{ color:var(--mint); border-color:rgba(52,211,153,0.35); }}
  .pill-warn {{ color:var(--amber); border-color:rgba(251,191,36,0.35); }}
  .pill-err {{ color:var(--coral); border-color:rgba(251,113,133,0.35); }}
</style></head><body><div class="wrap">
  <h1>💠 Investment OS <span class="badge">Read-Only · Zero Trading Permissions</span></h1>
  <div class="card" style="margin-bottom:16px">
    <h3>System Mission Control — <span class="{sup_cls}">{html.escape(sup.overall_status)}</span> ({sup.healthy_agents}/{sup.total_agents} Agents Healthy)</h3>
    <div class="pills">{agent_pills}</div>
    <div class="pills" style="margin-top:8px">{feed_pills}</div>
  </div>
  <div class="grid">
    <div class="card"><div class="k">Tracked Net Worth (INR)</div><div class="v">₹{ma.total_net_worth_inr:,}</div><div class="sub">USD {ma.usd_exposure_pct}% · INR {ma.inr_exposure_pct}%</div></div>
    <div class="card"><div class="k">Provisional US XIRR</div><div class="v">{f"{xirr.xirr_pct:+.2f}% p.a." if xirr.xirr_pct is not None else "UNAVAILABLE"}</div><div class="sub">Trade-only ex-dividends</div></div>
    <div class="card"><div class="k">Diversification (Effective N)</div><div class="v">{div.effective_positions_n} / {div.positions_count}</div><div class="sub">Leverage {div.total_leverage_multiplier}x · HHI {div.hhi_index}</div></div>
    <div class="card"><div class="k">US Estate Tax ($60k Limit)</div><div class="v">{estate.used_pct}% used</div><div class="sub">${estate.headroom_usd:,.0f} headroom · Goal {goal.target_year}</div></div>
  </div>
  <div class="card" style="margin-bottom:16px"><h3>Multi-Asset Allocation</h3>{bucket_bars or "<p>No holdings loaded.</p>"}</div>
  <div class="card" style="margin-bottom:16px"><h3>Risk Radar</h3><ul>{warnings_html}</ul></div>
  <div class="card"><h3>All Tracked Holdings</h3><table><thead><tr><th>Ticker</th><th>Class</th><th>Qty</th><th>Market Value</th><th>Unrealised P&amp;L</th></tr></thead><tbody>{"".join(holdings_rows_html) or "<tr><td colspan='5'>No holdings yet.</td></tr>"}</tbody></table></div>
</div></body></html>"""
    return HTMLResponse(content=page)
