"""Frankfurter (ECB) USD/INR spot FX rate adapter.

IMPORTANT TAX NOTE: Spot FX rates are for portfolio valuation ONLY.
Indian Income Tax Rule 115 requires SBI TT Buying Rate (TTBR) for foreign equity
capital gains and dividend INR conversion.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from investment_os.providers.base import FxRateQuote, ProviderError, RateLimitError


class FrankfurterFxProvider:
    provider_name = "frankfurter_ecb"
    BASE_URL = "https://api.frankfurter.dev/v1"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def get_usd_inr_spot(self) -> FxRateQuote:
        url = f"{self.BASE_URL}/latest"
        async with httpx.AsyncClient(
            transport=self._transport, timeout=15.0, follow_redirects=True
        ) as client:
            resp = await client.get(url, params={"base": "USD", "symbols": "INR"})
        if resp.status_code == 429:
            raise RateLimitError("Frankfurter rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"Frankfurter error {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        rate_val = data.get("rates", {}).get("INR")
        if rate_val is None:
            raise ProviderError("Frankfurter response missing INR rate.")
        return FxRateQuote(
            pair="USD/INR",
            rate_date=date.fromisoformat(data["date"]),
            rate=Decimal(str(rate_val)),
            rate_type="spot",
            tax_basis_note=(
                "Spot ECB reference rate for valuation only. Indian tax filings require "
                "SBI TT Buying Rate (TTBR) per Income Tax Rules, Rule 115."
            ),
            source_name=self.provider_name,
            source_url="https://api.frankfurter.app/latest?from=USD&to=INR",
            fetched_at=datetime.now(UTC),
        )
