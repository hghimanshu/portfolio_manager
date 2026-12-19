"""Live read-only research tools for Claude Sonnet 4.6 in Telegram chat.

Automatically detects US stock tickers or buy/sell simulation requests in user messages,
fetches verified live quotes/fundamentals/news from Finnhub & FMP, and injects a compact
fact block into the LLM prompt (zero fabricated prices, zero trading capabilities).
"""

from __future__ import annotations

import contextlib
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from investment_os.core.config import Settings
from investment_os.engines.analytics import simulate_trade
from investment_os.providers.base import ProviderError
from investment_os.providers.market.finnhub import FinnhubProvider
from investment_os.providers.market.fmp import FmpProvider

# Common uppercase words/acronyms that are NOT US stock tickers
_NON_TICKERS = {
    "I", "A", "AI", "AM", "PM", "US", "UK", "EU", "IN", "IT", "OR", "AND", "THE", "FOR",
    "INR", "LRS", "TCS", "ITR", "FY", "AY", "FA", "FSI", "TR", "CA", "FTC", "DTAA", "RBI",
    "SEBI", "SEC", "FED", "CPI", "GDP", "SIP", "MF", "ETF", "ETFS", "NAV", "CAGR", "XIRR",
    "PNL", "ROI", "ROIC", "PE", "EPS", "FCF", "EV", "HHI", "USDINR", "FX", "SBI", "TTBR",
    "BUY", "SELL", "HOLD", "ADD", "TRIM", "EXIT", "WATCH", "AVOID", "BULL", "BEAR",
    "API", "LLM", "JSON", "CSV", "XLSX", "PDF", "UI", "UX", "CI", "PR", "VPS", "CEO",
    "CFO", "CTO", "IPO", "M&A", "Q1", "Q2", "Q3", "Q4", "YOY", "QOQ", "NEW", "OLD",
    "TOP", "BEST", "HIGH", "LOW", "PRO", "MAX", "MIN", "ALL", "ANY", "NOT", "YES", "NO",
    "HOW", "WHY", "WHAT", "WHEN", "WHO", "CAN", "WILL", "NEXT", "THIS", "THAT", "WITH",
}

# Friendly company-name aliases users often type in lowercase
_NAME_ALIASES: dict[str, str] = {
    "crowdstrike": "CRWD",
    "palo alto": "PANW",
    "zscaler": "ZS",
    "fortinet": "FTNT",
    "sentinelone": "S",
    "cloudflare": "NET",
    "sandisk": "SNDK",
    "western digital": "WDC",
    "micron": "MU",
    "broadcom": "AVGO",
    "palantir": "PLTR",
    "nvidia": "NVDA",
    "apple": "AAPL",
    "microsoft": "MSFT",
    "amazon": "AMZN",
    "alphabet": "GOOG",
    "google": "GOOG",
    "meta": "META",
    "tesla": "TSLA",
    "netflix": "NFLX",
    "berkshire": "BRK.B",
    "costco": "COST",
    "eli lilly": "LLY",
    "unitedhealth": "UNH",
    "jpmorgan": "JPM",
    "globalstar": "GSAT",
    "grab": "GRAB",
    "vizsla": "VZLA",
}


def extract_candidate_tickers(question: str, max_tickers: int = 3) -> list[str]:
    """Extract up to `max_tickers` US stock tickers mentioned by symbol or company name."""
    found: list[str] = []
    q_low = question.lower()

    # 1. Explicit company-name aliases (handles lowercase questions like "cybersecurity, sandisk")
    for alias, ticker in _NAME_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", q_low) and ticker not in found:
            found.append(ticker)

    # 2. Explicit $TICKER or uppercase 2-5 letter symbols
    for match in re.findall(r"(?:\$([A-Za-z]{1,5})|\b([A-Z]{2,5})\b)", question):
        raw = (match[0] or match[1]).upper()
        if raw not in _NON_TICKERS and raw not in found:
            found.append(raw)

    return found[:max_tickers]


def gather_live_tool_context(
    db: Session,
    question: str,
    settings: Settings,
) -> str:
    """Fetch verified live quotes, fundamentals, news & trade simulation for mentioned tickers."""
    tickers = extract_candidate_tickers(question, max_tickers=3)
    if not tickers:
        return ""

    fh = FinnhubProvider(settings.finnhub_api_key) if settings.finnhub_api_key else None
    fmp = FmpProvider(settings.fmp_api_key) if settings.fmp_api_key else None
    now = datetime.now(UTC)
    from_date = (now - timedelta(days=14)).date().isoformat()
    to_date = now.date().isoformat()

    lines: list[str] = []
    for ticker in tickers:
        parts: list[str] = []
        if fh is not None:
            with contextlib.suppress(ProviderError, Exception):
                q = fh.get_quote(ticker)
                if q and q.close > 0:
                    parts.append(f"Live Price ${q.close:.2f}")
            with contextlib.suppress(ProviderError, Exception):
                news = fh.get_company_news(ticker, from_date=from_date, to_date=to_date)
                if news:
                    headlines = " | ".join(n.headline[:80] for n in news[:2])
                    parts.append(f"Recent News: {headlines}")

        if fmp is not None:
            with contextlib.suppress(ProviderError, Exception):
                fund = fmp.get_key_metrics(ticker)
                if fund:
                    metrics_bits: list[str] = []
                    if fund.pe_ratio is not None:
                        metrics_bits.append(f"P/E {fund.pe_ratio:.1f}")
                    if fund.ev_fcf is not None:
                        metrics_bits.append(f"EV/FCF {fund.ev_fcf:.1f}")
                    if fund.revenue is not None:
                        metrics_bits.append(f"Rev ${fund.revenue / Decimal(1_000_000_000):.1f}B")
                    if metrics_bits:
                        parts.append(", ".join(metrics_bits))

        if parts:
            lines.append(f"- {ticker}: " + " ; ".join(parts))

    # Optional live trade simulation if user mentions an amount + buy/sell/add/trim
    sim_match = re.search(
        r"\b(buy|add|invest|put|sell|trim|reduce)\b[^$\d]{0,25}\$?\s*([0-9,]+(?:\.[0-9]+)?)",
        question.lower(),
    )
    if sim_match and tickers:
        action = "SELL" if sim_match.group(1) in ("sell", "trim", "reduce") else "BUY"
        amt_str = sim_match.group(2).replace(",", "")
        with contextlib.suppress(Exception):
            amt = Decimal(amt_str)
            if Decimal(10) <= amt <= Decimal(500000):
                sim: Any = simulate_trade(db, action, tickers[0], amt)
                lines.append(
                    f"- Trade Sim ({action} ${amt} {tickers[0]}): new weight {sim.projected_weight_pct}%, "
                    f"risk_challenged={sim.risk_challenged}, tax_note={sim.tax_note}"
                )

    return "\n".join(lines)
