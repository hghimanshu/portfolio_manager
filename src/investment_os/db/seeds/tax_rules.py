"""Idempotent seeding for versioned India-US tax rules (never hardcoded in logic)."""

from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from investment_os.db.models import TaxRule

VERIFIED_AT = datetime(2026, 12, 12, 0, 0, tzinfo=UTC)

INITIAL_TAX_RULES = [
    {
        "rule_code": "IN_US_EQUITY_CAPITAL_GAINS",
        "rule_name": "Indian Capital Gains on Foreign (US) Listed Equities",
        "jurisdiction": "IN",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(2024, 7, 23),
        "parameters": {
            "note": "Foreign shares unlisted on Indian stock exchanges: verify current holding-period threshold (24 months post-Finance Act 2024) and LTCG/STCG rates against Finance Act 2026.",
            "requires_annual_budget_check": True,
        },
        "official_source_name": "Income Tax Department of India",
        "official_source_url": "https://incometaxindia.gov.in/pages/acts/income-tax-act.aspx",
        "confidence": "MEDIUM",
        "unresolved_questions": "Confirm latest Finance Act 2026 surcharge/cess and foreign equity slab/rate updates with CA.",
        "requires_ca_review": True,
    },
    {
        "rule_code": "IN_RULE_115_FX_CONVERSION",
        "rule_name": "Rule 115 FX Conversion Using SBI TT Buying Rate (TTBR)",
        "jurisdiction": "IN",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(1962, 4, 1),
        "parameters": {
            "rate_basis": "SBI TTBR (last day of preceding month)",
            "spot_fx_allowed_for_tax": False,
        },
        "official_source_name": "Income Tax Rules, 1962 — Rule 115",
        "official_source_url": "https://incometaxindia.gov.in/pages/rules/income-tax-rules-1962.aspx",
        "confidence": "HIGH",
        "unresolved_questions": "Historical SBI TTBR table not yet loaded; required before exact INR tax-lot computation.",
        "requires_ca_review": True,
    },
    {
        "rule_code": "IN_US_DTAA_DIVIDENDS_FORM67",
        "rule_name": "India-US DTAA Dividend Withholding, W-8BEN & Form 67 FTC",
        "jurisdiction": "IN_US_DTAA",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(1990, 12, 18),
        "parameters": {
            "us_withholding_w8ben_pct": 25,
            "indian_credit_form": "Form 67 (file on or before end of relevant Assessment Year / ITR deadline)",
        },
        "official_source_name": "IRS — India-US Tax Treaty / Income Tax India",
        "official_source_url": "https://www.irs.gov/businesses/international-businesses/india-tax-treaty-documents",
        "confidence": "HIGH",
        "unresolved_questions": "Confirm user W-8BEN renewal date with INDmoney and exact Form 67 filing date.",
        "requires_ca_review": True,
    },
    {
        "rule_code": "IN_SCHEDULE_FA_FSI_TR",
        "rule_name": "Foreign Asset & Income Disclosure (Schedule FA, FSI, TR)",
        "jurisdiction": "IN",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(2015, 7, 1),
        "parameters": {
            "reporting_period_schedule_fa": "Calendar Year (Jan 1 - Dec 31)",
            "applicable_itr_forms": ["ITR-2", "ITR-3"],
        },
        "official_source_name": "Income Tax Department — Black Money Act / ITR Instructions",
        "official_source_url": "https://www.incometax.gov.in/",
        "confidence": "HIGH",
        "unresolved_questions": "Ensure peak value, closing value, and gross dividends/proceeds are reconciled per calendar year.",
        "requires_ca_review": True,
    },
    {
        "rule_code": "IN_LRS_TCS",
        "rule_name": "RBI Liberalised Remittance Scheme (LRS) & TCS",
        "jurisdiction": "IN",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(2025, 4, 1),
        "parameters": {
            "annual_lrs_limit_usd": 250000,
            "note": "Verify current TCS threshold and rate for foreign investments under Finance Act 2025/2026.",
        },
        "official_source_name": "RBI Master Direction — LRS",
        "official_source_url": "https://www.rbi.org.in/",
        "confidence": "MEDIUM",
        "unresolved_questions": "User LRS remittance history and TCS paid for FY2026-27 not yet confirmed.",
        "requires_ca_review": True,
    },
    {
        "rule_code": "US_ESTATE_TAX_NRA",
        "rule_name": "US Estate Tax Exposure for Non-Resident Aliens (NRAs)",
        "jurisdiction": "US",
        "financial_year": "FY2026-27",
        "tax_regime": "both",
        "effective_from": date(2018, 1, 1),
        "parameters": {
            "nra_exemption_threshold_usd": 60000,
            "note": "US-situs equities exceeding $60,000 face potential US estate tax exposure for NRAs.",
        },
        "official_source_name": "IRS — Estate Tax for Nonresidents not Citizens",
        "official_source_url": "https://www.irs.gov/businesses/small-businesses-self-employed/estate-tax-for-nonresidents-not-citizens-of-the-united-states",
        "confidence": "HIGH",
        "unresolved_questions": "Consider UCITS / Irish-domiciled options only in Phase 9 or with qualified cross-border advisor.",
        "requires_ca_review": True,
    },
]


def seed_tax_rules(db: Session) -> None:
    """Idempotently seed versioned India-US tax rules."""
    for rule in INITIAL_TAX_RULES:
        exists = (
            db.query(TaxRule)
            .filter_by(rule_code=rule["rule_code"], financial_year=rule["financial_year"])
            .first()
        )
        if exists is None:
            db.add(TaxRule(**rule, last_verified_at=VERIFIED_AT))
    db.commit()
