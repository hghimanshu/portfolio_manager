"""Idempotent initial database seeding for Phase 1."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from investment_os.db.models import (
    AssetClass,
    EpistemicType,
    InvestorProfile,
    SecurityMaster,
    SystemState,
    UserPreference,
)

SEED_CONFIRMED_AT = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)

INITIAL_PROFILE_FIELDS = [
    ("tax_residency", {"value": "Indian Resident"}, "user_spec_2026-12-11", False, None),
    ("tax_regime", {"value": "New Tax Regime"}, "user_spec_2026-12-11", False, None),
    ("annual_salary_inr", {"value": 3500000, "approximate": True}, "user_spec_2026-12-11", True, "Approx ₹35 lakh"),
    ("marginal_tax_slab_pct", {"value": 30}, "user_spec_2026-12-11", True, "Subject to annual verification"),
    ("investment_goal", {"target_inr": 50000000, "target_year": 2030}, "user_spec_2026-12-11", False, "₹5 crore by 2030"),
    ("risk_tolerance", {"value": "Aggressive"}, "user_spec_2026-12-11", False, None),
    ("approx_total_portfolio_inr", {"value": 3000000, "approximate": True}, "user_spec_2026-12-11", True, "Approx ₹30 lakh"),
    ("monthly_investable_inr", {"value": 50000, "approximate": True}, "user_spec_2026-12-11", True, "Approx ₹50,000/mo"),
    ("emergency_fund_months", {"value": 4, "approximate": True}, "user_spec_2026-12-11", True, None),
    ("avoid_penny_stocks", {"value": True}, "user_spec_2026-12-11", False, "Hard constraint"),
    ("target_allocation", {"value": None}, "user_spec_2026-12-11", True, "Not yet established"),
    ("lrs_remittance_details", {"value": None}, "user_spec_2026-12-11", True, "Not yet confirmed"),
    ("carried_forward_capital_losses", {"value": None}, "user_spec_2026-12-11", True, "Not yet confirmed"),
]

INITIAL_SECURITIES = [
    # (ticker, exchange, name, asset_class, sector, industry, currency, in_phase1, is_leveraged)
    # Phase 1 in-scope US individual company shares
    ("AAPL", "NASDAQ", "Apple Inc.", AssetClass.US_EQUITY, "Technology", "Consumer Electronics", "USD", True, False),
    ("AMZN", "NASDAQ", "Amazon.com, Inc.", AssetClass.US_EQUITY, "Consumer Discretionary", "Broadline Retail", "USD", True, False),
    ("GOOG", "NASDAQ", "Alphabet Inc. (Class C)", AssetClass.US_EQUITY, "Communication Services", "Interactive Media", "USD", True, False),
    ("GRAB", "NASDAQ", "Grab Holdings Limited", AssetClass.US_EQUITY, "Industrials", "Passenger Ground Transportation", "USD", True, False),
    ("GSAT", "NASDAQ", "Globalstar, Inc.", AssetClass.US_EQUITY, "Communication Services", "Wireless Telecommunication", "USD", True, False),
    ("MSFT", "NASDAQ", "Microsoft Corporation", AssetClass.US_EQUITY, "Technology", "Systems Software", "USD", True, False),
    ("NVDA", "NASDAQ", "NVIDIA Corporation", AssetClass.US_EQUITY, "Technology", "Semiconductors", "USD", True, False),
    # Explicitly excluded from Phase 1 stock recommendation universe
    ("TQQQ", "NASDAQ", "ProShares UltraPro QQQ", AssetClass.ETF, "ETF", "Leveraged Equity ETF (3x)", "USD", False, True),
    ("SGOL", "NYSEARCA", "abrdn Physical Gold Shares ETF", AssetClass.ETF, "ETF", "Commodity Gold ETF", "USD", False, False),
    # CORRECTION (2026-12-12): the original spec described `USD` rows as currency entries.
    # The INDmoney Holdings Report (as of 2026-12-11) names this ticker
    # "ProShares Ultra Semiconductors" — a 2x leveraged semiconductor ETF. It remains EXCLUDED.
    ("USD", "NYSEARCA", "ProShares Ultra Semiconductors", AssetClass.ETF, "ETF", "Leveraged Semiconductor ETF (2x)", "USD", False, True),
]

USD_CLASSIFICATION_SOURCE = "indmoney_holdings_report_2026-12-11 (name: ProShares Ultra Semiconductors)"


def seed_initial_data(db: Session) -> None:
    """Idempotently seed investor profile, Phase 1 securities, preferences, and pause state."""
    for key, value, source, needs_reconfirm, notes in INITIAL_PROFILE_FIELDS:
        if db.query(InvestorProfile).filter_by(field_key=key).first() is None:
            db.add(
                InvestorProfile(
                    field_key=key,
                    field_value=value,
                    is_encrypted=False,
                    source=source,
                    last_confirmed_at=None if value.get("value") is None and "target_inr" not in value else SEED_CONFIRMED_AT,
                    needs_reconfirmation=needs_reconfirm,
                    notes=notes,
                )
            )

    for ticker, exchange, name, asset_class, sector, industry, currency, in_p1, lev in INITIAL_SECURITIES:
        if db.get(SecurityMaster, ticker) is None:
            db.add(
                SecurityMaster(
                    ticker=ticker,
                    exchange=exchange,
                    company_name=name,
                    asset_class=asset_class,
                    sector=sector,
                    industry=industry,
                    currency=currency,
                    in_phase1_universe=in_p1,
                    is_leveraged=lev,
                    is_active=True,
                    classification_source=(
                        USD_CLASSIFICATION_SOURCE if ticker == "USD" else "user_spec_2026-12-11"
                    ),
                    classification_epistemic=EpistemicType.USER_PROVIDED,
                )
            )

    if db.query(UserPreference).filter_by(key="phase_9_enabled").first() is None:
        db.add(UserPreference(key="phase_9_enabled", value={"enabled": False}))

    if db.get(SystemState, "global_pause") is None:
        db.add(
            SystemState(
                key="global_pause",
                value={"paused": False},
                updated_by="system_seed",
            )
        )

    db.commit()
