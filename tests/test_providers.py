"""Contract tests for Phase 3 data provider adapters and freshness SLA checks.

All HTTP calls are mocked via httpx.MockTransport (no live API keys or network required).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError

from investment_os.db.models import FxRate, MarketPrice
from investment_os.providers.base import (
    MissingApiKeyError,
    PriceQuote,
    RateLimitError,
)
from investment_os.providers.freshness import check_data_freshness
from investment_os.providers.fx.frankfurter import FrankfurterFxProvider
from investment_os.providers.macro.fred import FredProvider
from investment_os.providers.market.finnhub import FinnhubProvider
from investment_os.providers.market.fmp import FmpProvider
from investment_os.providers.sec.edgar import SecEdgarProvider


def test_provenance_validation_rejects_missing_or_invalid_url():
    with pytest.raises(ValidationError):
        PriceQuote(
            ticker="NVDA",
            price_usd=Decimal("125.57"),
            price_timestamp=datetime.now(UTC),
            source_name="finnhub",
            source_url="not-a-url",
            fetched_at=datetime.now(UTC),
        )


@pytest.mark.asyncio
async def test_finnhub_quote_news_and_rate_limit():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/quote"):
            return httpx.Response(
                200, json={"c": 125.57, "h": 127.0, "l": 124.2, "o": 125.0, "pc": 126.1, "t": 1765400000}
            )
        if request.url.path.endswith("/company-news"):
            return httpx.Response(
                200,
                json=[
                    {
                        "headline": "NVIDIA announces data center chip update",
                        "summary": "Summary text",
                        "datetime": 1765400000,
                        "source": "Reuters",
                        "url": "https://example.com/nvda-news",
                    }
                ],
            )
        return httpx.Response(429)

    provider = FinnhubProvider("test-key", transport=httpx.MockTransport(handler))
    quote = await provider.get_quote("NVDA")
    assert quote.ticker == "NVDA"
    assert quote.price_usd == Decimal("125.57")
    assert quote.source_url.startswith("https://")
    assert quote.fetched_at.tzinfo is not None

    news = await provider.get_company_news("NVDA", date(2026, 12, 1), date(2026, 12, 11))
    assert len(news) == 1
    assert news[0].source_url == "https://example.com/nvda-news"

    with pytest.raises(MissingApiKeyError):
        await FinnhubProvider("", transport=httpx.MockTransport(handler)).get_quote("NVDA")

    def rate_limit_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    with pytest.raises(RateLimitError):
        await FinnhubProvider("k", transport=httpx.MockTransport(rate_limit_handler)).get_quote("NVDA")


@pytest.mark.asyncio
async def test_fmp_income_statements():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"date": "2026-09-30", "revenue": 95000000000, "netIncome": 24000000000, "epsDiluted": 1.62}],
        )

    rows = await FmpProvider("test-key", transport=httpx.MockTransport(handler)).get_income_statements("AAPL")
    assert len(rows) == 1
    assert rows[0].period_type == "FY"
    assert rows[0].revenue == Decimal(95000000000)
    assert rows[0].eps == Decimal("1.62")


@pytest.mark.asyncio
async def test_sec_edgar_filings_and_user_agent_guard():
    with pytest.raises(ValueError):
        SecEdgarProvider("bad-agent-without-email")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "InvestmentOS" in request.headers["User-Agent"]
        return httpx.Response(
            200,
            json={
                "filings": {
                    "recent": {
                        "form": ["8-K", "4", "10-Q"],
                        "filingDate": ["2026-12-01", "2026-11-28", "2026-11-15"],
                        "accessionNumber": ["0001045810-26-000099", "0001045810-26-000098", "0001045810-26-000090"],
                        "primaryDocument": ["nvda-8k.htm", "form4.xml", "nvda-10q.htm"],
                    }
                }
            },
        )

    filings = await SecEdgarProvider(
        "InvestmentOS dev@example.com", transport=httpx.MockTransport(handler)
    ).get_recent_filings("NVDA", "1045810")
    assert [f.form_type for f in filings] == ["8-K", "10-Q"]
    assert filings[0].source_url.startswith("https://www.sec.gov/Archives/edgar/data/")


@pytest.mark.asyncio
async def test_fred_macro_and_frankfurter_fx():
    def fred_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"observations": [{"date": "2026-12-01", "value": "4.25"}, {"date": "2026-11-30", "value": "."}]},
        )

    points = await FredProvider("fred-key", transport=httpx.MockTransport(fred_handler)).get_latest_observations("DGS10")
    assert len(points) == 1
    assert points[0].value == Decimal("4.25")

    def fx_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"date": "2026-12-11", "base": "USD", "rates": {"INR": 84.72}})

    fx = await FrankfurterFxProvider(transport=httpx.MockTransport(fx_handler)).get_usd_inr_spot()
    assert fx.pair == "USD/INR"
    assert fx.rate == Decimal("84.72")
    assert fx.rate_type == "spot"
    assert "SBI TT" in fx.tax_basis_note


def test_data_freshness_sla_report(db_session):
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    db_session.add(
        MarketPrice(
            ticker="NVDA",
            price_timestamp=now - timedelta(hours=2),
            close=Decimal("125.57"),
            source_name="finnhub",
            source_url="https://finnhub.io/quote/NVDA",
            fetched_at=now - timedelta(hours=2),
        )
    )
    db_session.add(
        MarketPrice(
            ticker="AAPL",
            price_timestamp=now - timedelta(hours=36),
            close=Decimal("341.43"),
            source_name="finnhub",
            source_url="https://finnhub.io/quote/AAPL",
            fetched_at=now - timedelta(hours=36),
        )
    )
    db_session.add(
        FxRate(
            pair="USD/INR",
            rate_date=date(2026, 12, 11),
            rate=Decimal("84.72"),
            rate_type="spot",
            source_name="frankfurter_ecb",
            source_url="https://api.frankfurter.app/latest?from=USD&to=INR",
            fetched_at=now - timedelta(hours=5),
        )
    )
    db_session.commit()

    report = check_data_freshness(db_session, now=now)
    by_ticker = {t.ticker: t.status for t in report.tickers}
    assert by_ticker["NVDA"] == "FRESH"
    assert by_ticker["AAPL"] == "STALE"
    assert by_ticker["MSFT"] == "MISSING"
    assert report.fx_status == "FRESH"
    assert report.has_stale_or_missing is True
