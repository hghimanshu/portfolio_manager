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
        assert "Obsidian Mint Dashboard" in r_dash.text
        assert "chart.js" in r_dash.text
        assert "#2DD4BF" in r_dash.text
        assert "/api/viz/overview" in r_dash.text
    finally:
        app.dependency_overrides.clear()
