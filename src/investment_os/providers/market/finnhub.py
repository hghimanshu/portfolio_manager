"""Finnhub market data and company news adapter (personal tier compatible)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from investment_os.providers.base import (
    MissingApiKeyError,
    NewsEventData,
    PriceQuote,
    ProviderError,
    RateLimitError,
)


class FinnhubProvider:
    provider_name = "finnhub"
    BASE_URL = "https://finnhub.io/api/v1"

    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    def _require_key(self) -> None:
        if not self._api_key:
            raise MissingApiKeyError("FINNHUB_API_KEY is not configured.")

    async def _get_json(self, path: str, params: dict[str, str]) -> dict | list:
        self._require_key()
        full_params = {**params, "token": self._api_key}
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(f"{self.BASE_URL}{path}", params=full_params)
        if resp.status_code == 429:
            raise RateLimitError("Finnhub rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"Finnhub error {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    async def get_quote(self, ticker: str) -> PriceQuote:
        sym = ticker.upper()
        data = await self._get_json("/quote", {"symbol": sym})
        if not isinstance(data, dict) or data.get("c") in (None, 0):
            raise ProviderError(f"Finnhub returned no quote price for {sym}.")
        ts = datetime.fromtimestamp(int(data.get("t", 0)), tz=UTC)
        return PriceQuote(
            ticker=sym,
            price_usd=Decimal(str(data["c"])),
            price_timestamp=ts,
            previous_close_usd=Decimal(str(data["pc"])) if data.get("pc") is not None else None,
            open_usd=Decimal(str(data["o"])) if data.get("o") is not None else None,
            high_usd=Decimal(str(data["h"])) if data.get("h") is not None else None,
            low_usd=Decimal(str(data["l"])) if data.get("l") is not None else None,
            is_delayed=True,
            source_name=self.provider_name,
            source_url=f"https://finnhub.io/quote/{sym}",
            fetched_at=datetime.now(UTC),
        )

    async def get_company_news(
        self, ticker: str, start_date: date, end_date: date
    ) -> list[NewsEventData]:
        sym = ticker.upper()
        data = await self._get_json(
            "/company-news",
            {
                "symbol": sym,
                "from": start_date.isoformat(),
                "to": end_date.isoformat(),
            },
        )
        if not isinstance(data, list):
            return []
        now = datetime.now(UTC)
        events: list[NewsEventData] = []
        for item in data:
            url = item.get("url") or ""
            if not url.startswith(("http://", "https://")):
                continue
            events.append(
                NewsEventData(
                    ticker=sym,
                    event_type="company_news",
                    headline=str(item.get("headline", "")).strip(),
                    summary=str(item.get("summary", "")).strip(),
                    event_timestamp=datetime.fromtimestamp(int(item.get("datetime", 0)), tz=UTC),
                    publisher=str(item.get("source", self.provider_name)),
                    source_name=self.provider_name,
                    source_url=url,
                    fetched_at=now,
                )
            )
        return events
