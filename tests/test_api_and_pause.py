"""Tests for FastAPI endpoints and PauseController."""

from fastapi.testclient import TestClient

from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.core.pause import PauseController
from investment_os.db.base import get_db
from investment_os.db.models import AuditLog


def test_pause_controller_global_and_per_agent(db_session):
    ctrl = PauseController(db=db_session, redis_client=None)
    assert ctrl.is_global_paused() is False
    assert ctrl.is_agent_paused("stock_research_scout") is False

    ctrl.pause_all(actor="user:123")
    assert ctrl.is_global_paused() is True
    assert ctrl.is_agent_paused("stock_research_scout") is True

    ctrl.resume_all(actor="user:123")
    assert ctrl.is_global_paused() is False
    assert ctrl.is_agent_paused("stock_research_scout") is False

    ctrl.pause_agent("stock_research_scout", actor="user:123")
    assert ctrl.is_global_paused() is False
    assert ctrl.is_agent_paused("stock_research_scout") is True
    assert ctrl.is_agent_paused("portfolio_manager") is False

    logs = db_session.query(AuditLog).all()
    assert len(logs) == 3


def test_fastapi_system_status_and_health(db_session):
    def override_get_db():
        yield db_session

    def override_get_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = override_get_settings
    try:
        client = TestClient(app)
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["checks"]["postgres"] is True

        status_resp = client.get("/system/status")
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["trading_enabled"] is False
        assert body["global_paused"] is False
        assert "NVDA" in body["phase_1_universe"]
        assert "TQQQ" not in body["phase_1_universe"]
    finally:
        app.dependency_overrides.clear()
