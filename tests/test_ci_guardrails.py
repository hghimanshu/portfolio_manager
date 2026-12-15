"""CI architectural, security, and data-integrity guardrail tests.

Runs automatically on every push and pull request to master via GitHub Actions.
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import Float

import investment_os.db.models  # noqa: F401  # ensure all 24 tables are registered
from investment_os.api.main import app as fastapi_app
from investment_os.db.base import Base

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src" / "investment_os"


def test_ci_zero_float_columns_in_database_schema():
    """AGENTS.md Rule 5: Money & quantity columns must strictly use NUMERIC, never FLOAT."""
    float_cols = [
        f"{table.name}.{col.name}"
        for table in Base.metadata.tables.values()
        for col in table.columns
        if isinstance(col.type, Float)
    ]
    assert float_cols == [], f"Forbidden FLOAT columns detected: {float_cols}"


def test_ci_no_trading_or_order_execution_routes_exist():
    """AGENTS.md Rule 1: Investment OS must never expose order execution or fund transfer APIs."""
    forbidden = ("/order", "/trade", "/buy", "/sell", "/transfer", "/withdraw", "/broker/login")
    paths = [getattr(r, "path", "").lower() for r in fastapi_app.routes]
    violations = [p for p in paths if any(bad in p for bad in forbidden)]
    assert violations == [], f"Forbidden trading/execution API paths found: {violations}"


def test_ci_no_hardcoded_secrets_in_source():
    """AGENTS.md Rule 6: No live API tokens, private keys, or Telegram bot tokens in source code."""
    secret_patterns = [
        re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}\b"),  # Telegram bot token
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),  # Google/Gemini API key
        re.compile(r"\bsk-ant-[0-9A-Za-z_-]{20,}\b"),  # Anthropic API key
        re.compile(r"\bsk-proj-[0-9A-Za-z_-]{20,}\b"),  # OpenAI project key
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ]
    hits: list[str] = []
    for py_file in SRC_DIR.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for pat in secret_patterns:
            if pat.search(content):
                hits.append(f"{py_file.relative_to(REPO_ROOT)} matched {pat.pattern}")
    assert hits == [], f"Potential hardcoded secret detected: {hits}"


def test_ci_no_heavy_blockquotes_in_bot_handlers():
    """Ensure clean typographic Telegram formatting stays consistent without heavy quote boxes."""
    handlers_dir = SRC_DIR / "bot" / "handlers"
    offenders = [
        p.name for p in handlers_dir.glob("*.py") if "<blockquote>" in p.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"Unexpected <blockquote> tags found in: {offenders}"


def test_ci_deployment_files_present():
    """Ensure container & deployment manifests exist in the repository."""
    for rel in ("Dockerfile", "docker-compose.yml", "docker-compose.prod.yml", ".env.example"):
        assert (REPO_ROOT / rel).exists(), f"Missing required deployment file: {rel}"
