"""FastAPI service: healthchecks and internal system status."""

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Annotated, Any

import redis
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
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
    build_viz_quant,
    build_viz_router,
    build_viz_supervisor,
    build_viz_tax,
    build_viz_tax_filing,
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


SESSION_COOKIE_NAME = "inv_os_admin"


def _session_cookie_digest(admin_token: str) -> str:
    return hmac.new(
        admin_token.encode("utf-8"),
        b"investment_os_dashboard_session_v1",
        hashlib.sha256,
    ).hexdigest()


def _is_valid_admin_request(
    cfg: Settings,
    authorization: str | None,
    session_cookie: str | None,
) -> bool:
    if not cfg.api_admin_token:
        return True
    expected_header = f"Bearer {cfg.api_admin_token}"
    if authorization and hmac.compare_digest(authorization, expected_header):
        return True
    return bool(
        session_cookie
        and hmac.compare_digest(session_cookie, _session_cookie_digest(cfg.api_admin_token))
    )


def _check_admin_token(
    cfg: Annotated[Settings, Depends(get_settings)],
    authorization: str | None = Header(default=None),
    inv_os_admin: str | None = Cookie(default=None),
) -> None:
    if not _is_valid_admin_request(cfg, authorization, inv_os_admin):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing admin token.",
        )


class SessionUnlockRequest(BaseModel):
    token: str


@app.post("/api/auth/session")
def unlock_dashboard_session(
    body: SessionUnlockRequest,
    response: Response,
    cfg: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Verify API_ADMIN_TOKEN once and set an HttpOnly SameSite=Lax browser cookie."""
    if not cfg.api_admin_token:
        return {"status": "ok", "unlocked": True, "auth_required": False}
    if not hmac.compare_digest(body.token.strip(), cfg.api_admin_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin token.",
        )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=_session_cookie_digest(cfg.api_admin_token),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 7,
        path="/",
    )
    return {"status": "ok", "unlocked": True, "auth_required": True}


@app.post("/api/auth/logout")
def lock_dashboard_session(response: Response) -> dict[str, Any]:
    """Clear the HttpOnly dashboard session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "ok", "unlocked": False}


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
def read_only_dashboard(
    db: Annotated[Session, Depends(get_db)],
    cfg: Annotated[Settings, Depends(get_settings)],
    inv_os_admin: str | None = Cookie(default=None),
) -> HTMLResponse:
    """Private read-only Obsidian Mint interactive dashboard (bound to 127.0.0.1 / Tailscale)."""
    unlocked = _is_valid_admin_request(cfg, None, inv_os_admin)
    payload = {
        "auth": {"required": bool(cfg.api_admin_token), "unlocked": unlocked},
        "overview": build_viz_overview(db),
        "allocation": build_viz_allocation(db),
        "holdings": build_viz_holdings(db),
        "performance": build_viz_performance(db),
        "tax": build_viz_tax(db),
        "supervisor": build_viz_supervisor(db),
        "quant": build_viz_quant(db),
        "tax_filing": build_viz_tax_filing(db),
    }
    return HTMLResponse(content=render_obsidian_mint_dashboard(payload))
