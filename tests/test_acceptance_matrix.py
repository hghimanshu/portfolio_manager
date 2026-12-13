"""Phase 7 end-to-end acceptance matrix covering Criteria 1-19.

Criterion #20 (cloud uptime with local MacBook switched off) is verified operationally in Phase 8.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from investment_os.agents.specialists import run_all_agents
from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.core.pause import PauseController
from investment_os.db.base import get_db
from investment_os.db.models import (
    AuditLog,
    CorporateAction,
    CorporateActionStatus,
    DataIssue,
    Transaction,
)
from investment_os.db.seeds.tax_rules import seed_tax_rules
from investment_os.engines.portfolio import reconcile_latest_snapshot
from investment_os.ingestion.pipeline import ImportPipeline
from investment_os.reporting.reports import build_daily_report, build_weekly_report

IMPORTS_DIR = Path(__file__).resolve().parents[1] / "data" / "imports"
FILE_FULL = IMPORTS_DIR / "4559536_ALL_20190101_20261211_v13.xlsx"
FILE_2027 = IMPORTS_DIR / "4559536_ALL_2027_v13.xlsx"
FILE_HOLDINGS = IMPORTS_DIR / "4559536_ALL_20261211_v13.xlsx"


def test_admin_token_enforcement_on_system_status(db_session):
    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="super-secret-token")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)
        assert client.get("/system/status").status_code == 401
        assert client.get("/system/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok = client.get("/system/status", headers={"Authorization": "Bearer super-secret-token"})
        assert ok.status_code == 200
        assert ok.json()["trading_enabled"] is False
    finally:
        app.dependency_overrides.clear()


def test_no_destructive_or_trading_api_routes():
    for route in app.routes:
        methods = getattr(route, "methods", set())
        path = getattr(route, "path", "").lower()
        assert "DELETE" not in methods, f"Unexpected DELETE route: {path}"
        for forbidden in ("order", "trade", "buy", "sell", "withdraw", "transfer", "brokerage"):
            assert forbidden not in path, f"Forbidden route keyword '{forbidden}' in {path}"


def test_end_to_end_pipeline_audit_and_pause(db_session, tmp_path):
    seed_tax_rules(db_session)
    pipeline = ImportPipeline(db_session, archive_dir=tmp_path / "archive")

    r_full = pipeline.import_file(FILE_FULL)
    r_sub = pipeline.import_file(FILE_2027)
    r_hold = pipeline.import_file(FILE_HOLDINGS)

    assert r_full.rows_inserted == 380
    assert r_sub.rows_inserted == 0
    assert r_sub.rows_skipped_duplicate == 91
    assert r_hold.rows_inserted == 12
    assert db_session.query(Transaction).count() == 380

    # Commission discrepancy from 2027 subset MUST be retained
    assert db_session.query(DataIssue).filter_by(issue_code="COMMISSION_MISMATCH").count() == 1

    summary = reconcile_latest_snapshot(db_session, persist_findings=True)
    assert summary.snapshot_available is True
    assert summary.xirr_status == "UNAVAILABLE"
    assert db_session.query(CorporateAction).filter_by(status=CorporateActionStatus.PROPOSED).count() > 0
    assert db_session.query(CorporateAction).filter_by(status=CorporateActionStatus.CONFIRMED).count() == 0

    results = run_all_agents(db_session, trigger="acceptance_test")
    assert len(results) == 9
    assert all(r.status == "success" for r in results.values())

    daily = build_daily_report(db_session)
    weekly = build_weekly_report(db_session)
    assert "INVESTMENT OS — DAILY REPORT" in daily
    assert "INVESTMENT OS — WEEKLY REPORT" in weekly
    assert "PROVISIONAL" in weekly

    # Pause halts subsequent agent runs cleanly without deleting any data
    PauseController(db_session).pause_all(actor="user:1")
    paused_results = run_all_agents(db_session, trigger="acceptance_pause_test")
    assert all(r.status == "skipped_paused" for r in paused_results.values())
    assert db_session.query(Transaction).count() == 380
    assert db_session.query(AuditLog).count() >= 4
