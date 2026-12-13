"""Normalized Pydantic schemas and protocol interfaces for data providers.

Every external record MUST carry `source_name`, `source_url`, and `fetched_at`.
Prices and monetary figures use Decimal strictly (never float).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, Field, field_validator


class ProviderError(RuntimeError):
    """Base error raised by external data provider adapters."""


class RateLimitError(ProviderError):
    """Raised when an upstream provider returns HTTP 429 or hits a rate limit."""


class MissingApiKeyError(ProviderError):
    """Raised when a required provider API key is not configured."""


class ProvenanceModel(BaseModel):
    """Base model enforcing source attribution and retrieval timestamps."""

    source_name: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    fetched_at: datetime

    @field_validator("source_url")
    @classmethod
    def require_http_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("source_url must be an absolute http(s) URL.")
        return v


class PriceQuote(ProvenanceModel):
    ticker: str
    price_usd: Decimal
    price_timestamp: datetime
    previous_close_usd: Decimal | None = None
    open_usd: Decimal | None = None
    high_usd: Decimal | None = None
    low_usd: Decimal | None = None
    currency: str = "USD"
    is_delayed: bool = True


class CompanyFundamentalsData(ProvenanceModel):
    ticker: str
    period_end: date
    period_type: Literal["Q", "FY"]
    revenue: Decimal | None = None
    net_income: Decimal | None = None
    eps: Decimal | None = None
    fcf: Decimal | None = None
    total_debt: Decimal | None = None
    cash: Decimal | None = None
    pe_ratio: Decimal | None = None
    ev_fcf: Decimal | None = None


class NewsEventData(ProvenanceModel):
    ticker: str | None = None
    event_type: str
    headline: str
    summary: str
    event_timestamp: datetime
    publisher: str


class SecFiling(ProvenanceModel):
    ticker: str
    cik: str
    form_type: str
    filing_date: date
    accession_number: str
    primary_document: str


class MacroSeriesPoint(ProvenanceModel):
    series_id: str
    observation_date: date
    value: Decimal


class FxRateQuote(ProvenanceModel):
    pair: str
    rate_date: date
    rate: Decimal
    rate_type: Literal["spot", "sbi_ttbr"]
    tax_basis_note: str


class MarketDataProvider(Protocol):
    provider_name: str

    async def get_quote(self, ticker: str) -> PriceQuote: ...
