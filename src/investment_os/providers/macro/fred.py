"""Federal Reserve Economic Data (FRED) official macro series adapter."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import httpx

from investment_os.providers.base import (
    MacroSeriesPoint,
    MissingApiKeyError,
    ProviderError,
    RateLimitError,
)


class FredProvider:
    provider_name = "fred"
    BASE_URL = "https://api.stlouisfed.org/fred/series/observations"

    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    async def get_latest_observations(
        self, series_id: str, limit: int = 5
    ) -> list[MacroSeriesPoint]:
        if not self._api_key:
            raise MissingApiKeyError("FRED_API_KEY is not configured.")
        sid = series_id.upper()
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(
                self.BASE_URL,
                params={
                    "series_id": sid,
                    "api_key": self._api_key,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": str(limit),
                },
            )
        if resp.status_code == 429:
            raise RateLimitError("FRED rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"FRED error {resp.status_code}: {resp.text[:200]}")

        observations = resp.json().get("observations", [])
        now = datetime.now(UTC)
        points: list[MacroSeriesPoint] = []
        for obs in observations:
            raw_val = obs.get("value")
            if raw_val in (None, "", "."):
                continue
            try:
                val = Decimal(str(raw_val))
            except InvalidOperation:
                continue
            points.append(
                MacroSeriesPoint(
                    series_id=sid,
                    observation_date=date.fromisoformat(obs["date"]),
                    value=val,
                    source_name=self.provider_name,
                    source_url=f"https://fred.stlouisfed.org/series/{sid}",
                    fetched_at=now,
                )
            )
        return points
