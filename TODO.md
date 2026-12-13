# TODO — Pending Roadmap Items (Investment OS)

Items deliberately deferred from the `feat/v2-quant-amfi-journal-dashboard` PR so each stays cleanly scoped and verifiable.

---

## 1. Full India–US Tax Filing Pack (CA-Ready)
- [ ] **Historical SBI TTBR Table (Income Tax Rule 115):** Load monthly SBI TT Buying Rates (last day of preceding month) into `fx_rates` (`rate_type="sbi_ttbr"`) so FIFO capital gains & dividend conversions compute exact statutory INR amounts instead of spot FX.
- [ ] **INDmoney Dividend & Withholding Importer:** Parse INDmoney Dividend Reports to record gross US dividends, 25% US DTAA withholding, and net proceeds per financial year for **Form 67 (Foreign Tax Credit)** and **Schedule FSI / Schedule TR**.
- [ ] **Annual Schedule FA Export (`/export_schedule_fa <calendar_year>`):** Generate a Calendar-Year (Jan 1 – Dec 31) CSV/summary containing initial value, peak value, closing value, and gross proceeds/dividends per US security, ready for CA review and ITR-2 filing.

---

## 2. Future Optional Polish
- [ ] **Historical Daily OHLCV Backfill Job:** Seed 60–252 days of historical daily closing bars into `market_prices` so `compute_statistical_risk_metrics()` immediately displays full pairwise Pearson correlation (`r`), annualized volatility, and max drawdown on day one.
- [ ] **Live NSE/BSE Indian Individual Equity Price Sync:** Add an official/compliant Indian equity quote adapter once individual NSE/BSE stocks are added alongside Indian Mutual Funds.
- [ ] **Optional Gemini Vision Screenshot Importer (`filters.PHOTO`):** Add photo-to-preview-table confirmation flow in Telegram if ever needed alongside `.xlsx`/`.csv`.
- [ ] **Phase 8 Cloud Go-Live:** Execute `DEPLOYMENT_GUIDE.md` on a 4 GB RAM Linux VPS (Hetzner CX22) and verify Acceptance Criterion #20 with MacBook powered off.
