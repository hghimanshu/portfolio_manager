"""Tests for database schema, numeric precision, and idempotent seeding."""

from sqlalchemy import Float

from investment_os.db.base import Base
from investment_os.db.models import (
    AssetClass,
    InvestorProfile,
    SecurityMaster,
    SystemState,
    UserPreference,
)
from investment_os.db.seed import seed_initial_data


def test_all_24_tables_registered():
    assert len(Base.metadata.tables) == 24


def test_no_float_columns_in_schema():
    """Money and quantity columns must never use FLOAT."""
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            assert not isinstance(col.type, Float), f"Float column found: {table_name}.{col.name}"


def test_seed_is_idempotent_and_scopes_phase1_correctly(db_session):
    seed_initial_data(db_session)  # Second run must not duplicate or fail

    assert db_session.query(InvestorProfile).count() == 13
    in_scope = {
        s.ticker
        for s in db_session.query(SecurityMaster).filter_by(in_phase1_universe=True).all()
    }
    assert in_scope == {"AAPL", "AMZN", "GOOG", "GRAB", "GSAT", "MSFT", "NVDA"}

    for excluded in ("TQQQ", "SGOL", "USD"):
        sec = db_session.get(SecurityMaster, excluded)
        assert sec is not None
        assert sec.in_phase1_universe is False

    usd = db_session.get(SecurityMaster, "USD")
    assert usd is not None
    assert usd.asset_class == AssetClass.ETF
    assert usd.is_leveraged is True
    assert "ProShares Ultra Semiconductors" in usd.company_name

    phase9 = db_session.query(UserPreference).filter_by(key="phase_9_enabled").one()
    assert phase9.value == {"enabled": False}

    pause = db_session.get(SystemState, "global_pause")
    assert pause is not None
    assert pause.value == {"paused": False}
