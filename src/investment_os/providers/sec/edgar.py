"""Official US SEC EDGAR filings adapter (no API key required; declared User-Agent required)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx

from investment_os.providers.base import ProviderError, RateLimitError, SecFiling


class SecEdgarProvider:
    provider_name = "sec_edgar"
    SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"

    def __init__(
        self,
        user_agent: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not user_agent or "@" not in user_agent:
            raise ValueError("SEC EDGAR requires a descriptive User-Agent containing contact email.")
        self._user_agent = user_agent
        self._transport = transport

    async def get_recent_filings(
        self,
        ticker: str,
        cik: str,
        form_types: tuple[str, ...] = ("10-K", "10-Q", "8-K"),
        limit: int = 10,
    ) -> list[SecFiling]:
        cik_padded = cik.zfill(10)
        url = self.SUBMISSIONS_URL.format(cik=cik_padded)
        headers = {"User-Agent": self._user_agent, "Accept": "application/json"}

        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(url, headers=headers)
        if resp.status_code == 429:
            raise RateLimitError("SEC EDGAR rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise ProviderError(f"SEC EDGAR error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        recent = payload.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        docs = recent.get("primaryDocument", [])

        now = datetime.now(UTC)
        sym = ticker.upper()
        cik_int = str(int(cik_padded))
        filings: list[SecFiling] = []

        for form, f_date, acc, doc in zip(forms, dates, accessions, docs):
            if form not in form_types:
                continue
            acc_nodash = acc.replace("-", "")
            filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{doc}"
            filings.append(
                SecFiling(
                    ticker=sym,
                    cik=cik_padded,
                    form_type=form,
                    filing_date=date.fromisoformat(f_date),
                    accession_number=acc,
                    primary_document=doc,
                    source_name=self.provider_name,
                    source_url=filing_url,
                    fetched_at=now,
                )
            )
            if len(filings) >= limit:
                break
        return filings
