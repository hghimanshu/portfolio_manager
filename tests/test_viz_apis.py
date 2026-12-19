"""Tests for all 6 read-only /api/viz/* endpoints and the interactive Obsidian Mint dashboard."""

from __future__ import annotations

from fastapi.testclient import TestClient

from investment_os.api.main import app
from investment_os.core.config import Settings, get_settings
from investment_os.db.base import get_db
from investment_os.ingestion.pipeline import ImportPipeline
from tests.fixtures import get_full_file, get_holdings_file


def test_all_viz_apis_and_interactive_dashboard(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(get_full_file())
    p.import_file(get_holdings_file())

    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)

        r_ov = client.get("/api/viz/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["trading_enabled"] is False
        assert r_ov.json()["positions_count"] == 12

        r_al = client.get("/api/viz/allocation")
        assert r_al.status_code == 200
        assert len(r_al.json()["buckets"]) >= 1
        assert len(r_al.json()["clusters"]) >= 1

        r_h = client.get("/api/viz/holdings")
        assert r_h.status_code == 200
        assert r_h.json()["count"] == 12

        r_p = client.get("/api/viz/performance")
        assert r_p.status_code == 200
        assert len(r_p.json()["monthly_flows"]) >= 1
        assert len(r_p.json()["pnl_attribution"]) == 12

        r_t = client.get("/api/viz/tax")
        assert r_t.status_code == 200
        assert "estate_tax" in r_t.json()
        assert len(r_t.json()["harvest_candidates"]) >= 1

        r_s = client.get("/api/viz/supervisor")
        assert r_s.status_code == 200
        assert r_s.json()["total_agents"] == 9

        r_dash = client.get("/dashboard")
        assert r_dash.status_code == 200
        assert "Investment OS" in r_dash.text
        assert "chart.js" in r_dash.text
        assert "#14B8A6" in r_dash.text
        assert "#2B7A6B" in r_dash.text
        assert "themeToggleBtn" in r_dash.text
        assert "/api/viz/overview" in r_dash.text
    finally:
        app.dependency_overrides.clear()


def test_dashboard_session_cookie_unlock_and_logout(db_session, tmp_path):
    p = ImportPipeline(db_session, archive_dir=tmp_path / "archive")
    p.import_file(get_full_file())
    p.import_file(get_holdings_file())

    def override_db():
        yield db_session

    def override_settings():
        return Settings(API_ADMIN_TOKEN="super-secret-test-token")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings
    try:
        client = TestClient(app)

        # 1. Locked by default (401 without header or cookie)
        assert client.get("/api/viz/overview").status_code == 401

        # 2. Wrong token fails with 401
        r_bad = client.post("/api/auth/session", json={"token": "wrong-token"})
        assert r_bad.status_code == 401
        assert client.get("/api/viz/overview").status_code == 401

        # 3. Correct token sets HttpOnly cookie and unlocks /api/viz/*
        r_ok = client.post("/api/auth/session", json={"token": "super-secret-test-token"})
        assert r_ok.status_code == 200
        assert r_ok.json()["unlocked"] is True
        assert "httponly" in r_ok.headers.get("set-cookie", "").lower()

        r_ov = client.get("/api/viz/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["trading_enabled"] is False

        # 4. Dashboard reflects unlocked state
        r_dash = client.get("/dashboard")
        assert r_dash.status_code == 200
        assert '"unlocked": true' in r_dash.text

        # 5. Logout clears cookie and locks /api/viz/* again
        r_out = client.post("/api/auth/logout")
        assert r_out.status_code == 200
        assert client.get("/api/viz/overview").status_code == 401

        # 6. Bearer header still works directly
        r_bearer = client.get(
            "/api/viz/overview",
            headers={"Authorization": "Bearer super-secret-test-token"},
        )
        assert r_bearer.status_code == 200
    finally:
        app.dependency_overrides.clear()
