# Data Sources & Provider Comparison — Investment OS

All external data flows through modular **Provider Adapters** (`src/investment_os/providers/`). Every adapter returns normalized Pydantic models containing `source_name`, `source_url`, `fetched_at`, and `is_delayed`.

> **Licensing & Compliance Rule:** Never scrape websites in violation of Terms of Service. Never use unofficial INDmoney APIs. Do not assume free-tier APIs grant commercial or real-time redistribution rights.

---

## 1. Provider Evaluation Matrix

| Category | Candidate Providers | Reliability | Cost / Free Tier | Rate Limits | Licensing / Notes | Phase 1 Recommendation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **US Stock Prices & Historical** | **Polygon.io (Massive)** / **Alpha Vantage** / **Finnhub** / **Tiingo** / **yfinance** | High (Polygon/Tiingo) vs Low/Unofficial (`yfinance`) | Polygon Starter ~\$29/mo; Tiingo Free/\$10/mo; Finnhub Free (60 req/min); AV Free (25 req/day) | Finnhub 60/min; Tiingo 50/hr free; AV 25/day | `yfinance` is unofficial Yahoo scraping — **dev/fallback only**, never sole prod source. Finnhub/Tiingo free tiers are for personal use; paid tiers add commercial/extended rights. | **Primary:** Finnhub (free personal tier) or Tiingo<br>**Fallback:** Alpha Vantage |
| **Company Fundamentals & Earnings** | **Financial Modeling Prep (FMP)** / **SEC EDGAR** / **Finnhub** | High | SEC EDGAR: Free; FMP Free (250 req/day) / Starter ~\$19–29/mo | SEC EDGAR: 10 req/sec (requires `User-Agent` header) | SEC EDGAR is official public domain US gov data. FMP simplifies normalized ratios. | **Primary:** FMP + SEC EDGAR<br>**Secondary:** Finnhub |
| **SEC Filings (10-K, 10-Q, 8-K)** | **SEC EDGAR API** (`data.sec.gov`) | Very High (Official) | Free | 10 req/sec with declared `User-Agent: InvestmentOS contact@email` | Official US SEC public data; no API key required. | **Primary:** SEC EDGAR API |
| **Macro & Economic Indicators** | **FRED (Federal Reserve Economic Data)** | Very High (Official) | Free (API key required) | 120 req/min | Official St. Louis Fed API for CPI, PCE, Fed Funds, 2Y/10Y Treasury, GDP, NFP. | **Primary:** FRED API |
| **Financial & Corporate News** | **Finnhub News** / **Marketaux** / **SEC 8-K** / **Official IR RSS** | Medium–High | Finnhub Free; Marketaux Free (100 req/day) | 60/min (Finnhub) | Always store headline + publisher + canonical URL; deduplicate by hash. | **Primary:** Finnhub + SEC 8-K<br>**Supplement:** Marketaux |
| **USD/INR FX Rates** | **Frankfurter (ECB)** / **RBI / SBI TTBR Reference** / **Alpha Vantage FX** | High | Free | Generous (Frankfurter) | **Tax Note:** Indian IT Act Rule 115 requires **SBI TT Buying Rate (TTBR)** for foreign capital gains/dividends. Spot FX is for portfolio valuation only; tax calculations must flag TTBR requirement. | **Valuation:** Frankfurter / AV<br>**Tax:** Explicit SBI TTBR input/adapter |
| **India–US Tax & Regulatory** | **Income Tax India (`incometaxindia.gov.in`)**, **RBI Master Directions (LRS)**, **IRS**, **CBDT Notifications** | Official | Free (Manual/Scheduled verification) | N/A | Stored in versioned `tax_rules` DB table with verification date & official URL. Never auto-assumed. | **Versioned DB (`tax_rules`)** + CA review flags |

---

## 2. Adapter Interface Design

```python
class MarketDataProvider(Protocol):
    provider_name: str
    async def get_quote(self, ticker: str) -> PriceQuote: ...
    async def get_daily_bars(self, ticker: str, start: date, end: date) -> list[PriceBar]: ...
```

Switching providers (e.g., upgrading from Finnhub Free to Polygon Starter or Tiingo) requires only changing `MARKET_DATA_PROVIDER` in `.env` without touching agents or engines.

---

## 3. Caching & Freshness Rules

- **Quotes:** Cached in Redis for 5–15 minutes during US market hours (`09:30–16:00 ET`), 4 hours off-market.
- **Fundamentals & SEC Filings:** Cached in PostgreSQL; refreshed weekly or on earnings release.
- **Macro (FRED):** Cached in PostgreSQL; refreshed daily.
- **Freshness SLA:** If the newest price for an active holding is `> 24h` old on a trading day, Compliance Agent (A8) flags `STALE_PRICE` and blocks unlabelled actionable BUY/SELL recommendations.
