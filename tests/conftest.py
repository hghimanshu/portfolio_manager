"""Shared pytest fixtures for Investment OS."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import investment_os.db.models  # noqa: F401
from investment_os.db.base import Base
from investment_os.db.seed import seed_initial_data


@pytest.fixture()
def db_session_factory():
    """Provide an isolated in-memory SQLite database seeded with Phase 1 data."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with factory() as session:
        seed_initial_data(session)
    yield factory
    engine.dispose()


@pytest.fixture()
def db_session(db_session_factory) -> Session:
    """Provide a single SQLAlchemy session for tests."""
    with db_session_factory() as session:
        yield session
