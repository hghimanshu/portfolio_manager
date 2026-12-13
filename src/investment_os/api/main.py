"""FastAPI service: healthchecks and internal system status."""

from datetime import UTC, datetime
from typing import Annotated, Any

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from investment_os import __version__
from investment_os.core.config import Settings, get_settings
from investment_os.core.logging import configure_logging
from investment_os.core.pause import PauseController
from investment_os.db.base import get_db
from investment_os.db.models import SecurityMaster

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
