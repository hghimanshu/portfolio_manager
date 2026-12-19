"""FastAPI service: healthchecks and internal system status."""

from datetime import UTC, datetime
from typing import Annotated, Any

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from investment_os import __version__
from investment_os.api.dashboard_html import render_obsidian_mint_dashboard
from investment_os.api.viz import (
    build_viz_allocation,
    build_viz_holdings,
    build_viz_overview,
    build_viz_performance,
    build_viz_router,
    build_viz_supervisor,
    build_viz_tax,
)
from investment_os.core.config import Settings, get_settings
from investment_os.core.logging import configure_logging
from investment_os.core.pause import PauseController
from investment_os.db.base import get_db
from investment_os.db.models import SecurityMaster, UserFeedback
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


app.include_router(build_viz_router(_check_admin_token))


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
    """Private read-only Obsidian Mint interactive dashboard (bound to 127.0.0.1 / Tailscale)."""
    payload = {
        "overview": build_viz_overview(db),
        "allocation": build_viz_allocation(db),
        "holdings": build_viz_holdings(db),
        "performance": build_viz_performance(db),
        "tax": build_viz_tax(db),
        "supervisor": build_viz_supervisor(db),
    }
    return HTMLResponse(content=render_obsidian_mint_dashboard(payload))
