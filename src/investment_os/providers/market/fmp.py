"""Financial Modeling Prep (FMP) company fundamentals adapter."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from investment_os.providers.base import (
    CompanyFundamentalsData,
    MissingApiKeyError,
    ProviderError,
    RateLimitError,
)


def _opt_dec(val) -> Decimal | None:
    if val is None or val == "":
        return None
    return Decimal(str(val))


class FmpProvider:
    provider_name = "fmp"
    BASE_URL = "https://financialmodelingprep.com/stable"

    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    def _require_key(self) -> None:
        if not self._api_key:
            raise MissingApiKeyError("FMP_API_KEY is not configured.")

    async def get_income_statements(
        self, ticker: str, period: str = "annual", limit: int = 2
    ) -> list[CompanyFundamentalsData]:
        self._require_key()
        sym = ticker.upper()
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(
                f"{self.BASE_URL}/income-statement",
                params={"symbol": sym, "period": period, "limit": str(limit), "apikey": self._api_key},
            )
        if resp.status_code == 429:
            raise RateLimitError("FMP rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"FMP error {resp.status_code}: {resp.text[:200]}")

        rows = resp.json()
        if not isinstance(rows, list):
            return []

        now = datetime.now(UTC)
        period_type = "FY" if period == "annual" else "Q"
        out: list[CompanyFundamentalsData] = []
        for row in rows:
            p_end_raw = row.get("date")
            if not p_end_raw:
                continue
            out.append(
                CompanyFundamentalsData(
                    ticker=sym,
                    period_end=date.fromisoformat(str(p_end_raw)[:10]),
                    period_type=period_type,  # type: ignore[arg-type]
                    revenue=_opt_dec(row.get("revenue")),
                    net_income=_opt_dec(row.get("netIncome")),
                    eps=_opt_dec(row.get("epsDiluted") or row.get("eps")),
                    source_name=self.provider_name,
                    source_url=f"https://financialmodelingprep.com/financial-statements/{sym}",
                    fetched_at=now,
                )
            )
        return out
