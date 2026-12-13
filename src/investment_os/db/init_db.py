"""Initialize database schema and seed baseline Phase 1 data."""

import investment_os.db.models  # noqa: F401
from investment_os.db.base import Base, get_engine, get_session_factory
from investment_os.db.seed import seed_initial_data
from investment_os.db.seeds.tax_rules import seed_tax_rules


def init_db() -> None:
    """Create all tables (if not present) and run idempotent seeding."""
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        seed_initial_data(db)
        seed_tax_rules(db)


if __name__ == "__main__":
    init_db()
