"""Celery application configuration, Beat schedules, and pause-aware Telegram auto-push tasks."""

import asyncio

from celery import Celery
from celery.schedules import crontab

from investment_os.bot.notify import send_telegram_to_allowed_users
from investment_os.core.config import get_settings
from investment_os.core.pause import PauseController
from investment_os.db.base import get_session_factory

settings = get_settings()

celery_app = Celery(
    "investment_os",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "scheduled-agent-sweep": {
            "task": "investment_os.run_agents",
            "schedule": crontab(hour=7, minute=0, day_of_week="mon-fri"),
        },
        "daily-telegram-report": {
            "task": "investment_os.generate_daily_report",
            "schedule": crontab(hour=8, minute=30),
        },
        "weekly-telegram-report": {
            "task": "investment_os.generate_weekly_report",
            "schedule": crontab(hour=10, minute=0, day_of_week="sun"),
        },
        "intraday-alert-dispatch": {
            "task": "investment_os.dispatch_alerts",
            "schedule": crontab(minute=0, hour="*/4"),
        },
        "daily-amfi-mf-reprice": {
            "task": "investment_os.reprice_indian_mfs",
            "schedule": crontab(hour=22, minute=30, day_of_week="mon-fri"),
        },
        "supervisor-watchdog-sweep": {
            "task": "investment_os.supervisor_watchdog",
            "schedule": crontab(minute="*/30"),
        },
        "daily-earnings-prebrief": {
            "task": "investment_os.earnings_prebrief_check",
            "schedule": crontab(hour=8, minute=0, day_of_week="mon-fri"),
        },
        "weekly-fundamentals-and-ohlcv": {
            "task": "investment_os.sync_fundamentals_and_ohlcv",
            "schedule": crontab(hour=6, minute=30, day_of_week="sun"),
        },
    },
)


@celery_app.task(name="investment_os.health_ping")
def health_ping() -> str:
    """Simple healthcheck task for Celery worker verification."""
    return "pong"


@celery_app.task(name="investment_os.sync_fundamentals_and_ohlcv")
def sync_fundamentals_and_ohlcv_task() -> dict[str, object]:
    """Weekly backfill of historical OHLCV bars + FMP fundamentals + SEC EDGAR filings."""
    from investment_os.providers.market.ohlcv import backfill_historical_ohlcv
    from investment_os.providers.sync import sync_fundamentals_and_filings

    cfg = get_settings()
    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        ohlcv = asyncio.run(backfill_historical_ohlcv(db))
        ff = asyncio.run(sync_fundamentals_and_filings(db, cfg))
        return {"status": "ok", "ohlcv": ohlcv, "fundamentals_filings": ff}


@celery_app.task(name="investment_os.run_agents")
def run_agents_task() -> dict[str, str]:
    """Sync live market data and run all 9 specialist agents unless global pause is active."""
    from investment_os.agents.specialists import run_all_agents
    from investment_os.providers.sync import sync_phase1_market_data

    cfg = get_settings()
    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        asyncio.run(sync_phase1_market_data(db, cfg))
        results = run_all_agents(db, trigger="scheduled")
        return {k: v.status for k, v in results.items()}


@celery_app.task(name="investment_os.generate_daily_report")
def generate_daily_report_task() -> dict[str, object]:
    """Build daily report and push directly to allowlisted Telegram users unless paused."""
    from investment_os.reporting.reports import build_daily_report

    cfg = get_settings()
    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        report = build_daily_report(db)
        sent = send_telegram_to_allowed_users(report, cfg, parse_mode="HTML")
        return {"status": "sent" if sent else "ready", "sent_count": sent}


@celery_app.task(name="investment_os.generate_weekly_report")
def generate_weekly_report_task() -> dict[str, object]:
    """Build 14-section weekly report and push directly to Telegram unless paused."""
    from investment_os.reporting.reports import build_weekly_report

    cfg = get_settings()
    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        report = build_weekly_report(db)
        sent = send_telegram_to_allowed_users(report, cfg, parse_mode="HTML")
        return {"status": "sent" if sent else "ready", "sent_count": sent}


@celery_app.task(name="investment_os.dispatch_alerts")
def dispatch_alerts_task() -> dict[str, object]:
    """Dispatch pending high-signal deduplicated alerts every 4 hours unless paused."""
    from investment_os.reporting.reports import dispatch_pending_alerts

    cfg = get_settings()

    async def _send(text: str) -> None:
        send_telegram_to_allowed_users(text, cfg, parse_mode="HTML")

    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused", "sent": 0}
        sent = asyncio.run(dispatch_pending_alerts(db, _send))
        return {"status": "ok", "sent": sent}


@celery_app.task(name="investment_os.reprice_indian_mfs")
def reprice_indian_mfs_task() -> dict[str, object]:
    """Reprice held Indian Mutual Funds daily from official AMFI NAVs unless paused."""
    from investment_os.providers.india.amfi import reprice_indian_mfs_from_amfi

    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        return asyncio.run(reprice_indian_mfs_from_amfi(db))


@celery_app.task(name="investment_os.supervisor_watchdog")
def supervisor_watchdog_task() -> dict[str, object]:
    """Run deterministic Watchdog Supervisor + Custom Price Alerts every 30 min (0 LLM tokens)."""
    from investment_os.engines.price_alerts import evaluate_price_alerts
    from investment_os.engines.supervisor import (
        persist_supervisor_alert_if_needed,
        run_supervisor_audit,
    )
    from investment_os.reporting.reports import dispatch_pending_alerts

    cfg = get_settings()

    async def _send(text: str) -> None:
        send_telegram_to_allowed_users(text, cfg, parse_mode="HTML")

    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        report = run_supervisor_audit(db, settings=cfg)
        persist_supervisor_alert_if_needed(db, report)
        fired_prices = evaluate_price_alerts(db)
        sent = asyncio.run(dispatch_pending_alerts(db, _send))
        return {
            "overall_status": report.overall_status,
            "anomalies": len(report.anomalies),
            "price_alerts_fired": len(fired_prices),
            "notifications_sent": sent,
        }


@celery_app.task(name="investment_os.earnings_prebrief_check")
def earnings_prebrief_check_task() -> dict[str, object]:
    """Queue 48h pre-earnings alerts for held US equities on weekday mornings."""
    from investment_os.engines.earnings_brief import queue_imminent_earnings_alerts

    cfg = get_settings()
    with get_session_factory()() as db:
        if PauseController(db).is_global_paused():
            return {"status": "skipped_paused"}
        queued = queue_imminent_earnings_alerts(db, cfg)
        return {"status": "ok", "queued_earnings_alerts": queued}
