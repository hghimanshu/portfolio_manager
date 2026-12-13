# Project Requirements — Investment OS

## 1. Product Definition

Investment OS is an autonomous, multi-agent **decision-support and investment research platform** focused on US-listed equities for an Indian resident investor. It continuously collects market/corporate data, reconciles user-uploaded portfolio files, coordinates 9 specialist agents, and communicates via Telegram.

---

## 2. Non-Negotiable Trading & Permission Boundaries

1. **Zero Execution:** Never place orders, execute trades, transfer funds, withdraw money, or modify brokerage settings.
2. **Zero Brokerage Credentials:** Never request, store, or use brokerage passwords, PINs, or private/unofficial brokerage APIs (e.g., unofficial INDmoney APIs).
3. **Clear Decision Support:** Every recommendation is advisory (`STRONG BUY`, `BUY`, `ADD`, `HOLD`, `WATCH`, `TRIM`, `EXIT`, `AVOID`) with explicit rationale, conditions, risks, and tax impact. The user executes all trades manually.

---

## 3. Investor Profile (Initial Seed — Subject to Verification)

Every profile field must be stored with `source` and `last_confirmed_at`.

| Field | Initial Value | Source | Status |
| :--- | :--- | :--- | :--- |
| Tax Residency | Indian Resident | User Spec (2026-12-11) | Confirmed |
| Tax Regime | New Tax Regime | User Spec (2026-12-11) | Confirmed |
| Annual Salary | ~₹35,00,000 (₹35 lakh) | User Spec (2026-12-11) | Approximate |
| Marginal Tax Slab | 30% | User Spec (2026-12-11) | Subject to annual verification |
| Investment Goal | ₹5,00,00,000 (₹5 crore) by 2030 | User Spec (2026-12-11) | Confirmed |
| Risk Tolerance | Aggressive | User Spec (2026-12-11) | Confirmed |
| Approx. Total Portfolio | ~₹30,00,000 (₹30 lakh) | User Spec (2026-12-11) | Approximate (across assets) |
| Monthly Investable | ~₹50,000 | User Spec (2026-12-11) | Approximate |
| Emergency Fund | ~4 months | User Spec (2026-12-11) | Approximate |
| Penny Stocks | Avoid | User Spec (2026-12-11) | Hard constraint |
| Target Allocation | Not established | User Spec (2026-12-11) | Missing — needs user input |
| LRS Remittance Details | Not confirmed | User Spec (2026-12-11) | Missing — needed for TCS/Form 67 |
| Carried-Forward Losses | Not confirmed | User Spec (2026-12-11) | Missing — needed for tax-loss offset |

---

## 4. Phase 1 Scope & Existing Transaction Data

### 4.1 Asset Universe
- **In-Scope (Phase 1):** US-listed individual company shares only.
  - Initial watchlist/holdings from export: `AAPL`, `AMZN`, `GOOG`, `GRAB`, `GSAT`, `MSFT`, `NVDA`.
- **Excluded from Phase 1 Stock Recommendations:**
  - `TQQQ` (leveraged ETF) — tracked in raw ledger/reconciliation only.
  - `SGOL` (gold ETF) — tracked in raw ledger/reconciliation only.
  - `USD` entries — classified as cash/currency movements, never stock holdings.
- **Future Scope (Phase 9, disabled until approved):** Indian equities, Indian mutual funds, ETFs, gold/silver.

### 4.2 Existing INDmoney Export (`4559536_ALL_2027_v13(1).xlsx`)
- Expected in `data/imports/4559536_ALL_2027_v13(1).xlsx`.
- Known characteristics from prior inspection:
  - 91 transaction records spanning `2026-04-02` to `2026-12-08`.
  - Summary total buy: `~$2,308.84`; total sell: `$0.00`.
  - Summary commission: `$7.22` vs. sum of individual commission rows: `~$7.25`.
  - **Mandatory Rule:** Flag the `$0.03` commission discrepancy for user review; do NOT silently reconcile it.
- **Historical vs. Live Distinction:**
  - This file is historical transaction data, NOT a live holdings statement.
  - System must distinguish: (1) Historical transactions, (2) Current holdings snapshots, (3) Market prices, (4) Cash/currency movements, (5) Realised & unrealised gains.
  - Never infer open positions or complete XIRR/allocation if older transactions or live holdings snapshots are missing.

---

## 5. Recommendation Framework

Allowed actions: `STRONG BUY`, `BUY`, `ADD`, `HOLD`, `WATCH`, `TRIM`, `EXIT`, `AVOID`.

Every actionable recommendation MUST contain 16 structured fields:
1. Ticker & company name
2. Recommendation action
3. Current verified price & timestamp (never invented)
4. Proposed entry/exit price conditions
5. Suggested amount or % (or conditional if portfolio data is incomplete)
6. Investment thesis
7. Fundamental evidence
8. Valuation assessment
9. Time horizon
10. Confidence level (`HIGH`, `MEDIUM`, `LOW`)
11. Key risk factors
12. Thesis invalidation criteria
13. Portfolio concentration impact
14. Indian tax implications (with FY & regime)
15. Relevant source URLs
16. Data freshness summary

---

## 6. Reporting & Alerting Requirements

- **Daily Report (Telegram):** Concise summary — portfolio status (if holdings snapshot exists), major stock moves, key US macro/market developments, holding-relevant news, actionable signals, risk changes, upcoming events.
- **Weekly Report (Telegram):** 14-section deep review — snapshot, weekly performance (only if data supports), stock-by-stock review, best/worst performers, market developments, fundamental changes, risk, opportunities, recommendations, tax considerations, watchlist changes, behavioural review, progress toward ₹5 Cr by 2030 goal, portfolio health rating (/10).
- **Individual Alerts:** High-signal only (actionable BUY/SELL/TRIM, major holding events, fundamental deterioration, serious risk, tax deadlines/opportunities, thesis invalidation). Strictly deduplicated; always state *why it matters* and *action required*.

---

## 7. Acceptance Criteria (Section 15 Checklist)

All 20 criteria must have automated verification in Phase 7:
1. Application starts reliably.
2. Telegram access restricted to authorised user IDs.
3. Excel and CSV imports work.
4. Duplicate imports do not double-count transactions.
5. Transaction totals reconcile with source file.
6. Commission discrepancy (`$0.03`) is flagged.
7. Currency (`USD`) entries are not classified as stock holdings.
8. `TQQQ` and `SGOL` are excluded from the individual-stock recommendation universe.
9. System never invents current holdings from historical purchases.
10. Market data has timestamps and source URLs.
11. Every actionable recommendation has supporting evidence (all 16 fields).
12. Tax calculations identify applicable tax year, regime, and assumptions.
13. Missing data is reported clearly.
14. Daily and weekly reports send on schedule.
15. Important alerts are deduplicated.
16. `/pause_all` stops scheduled research and notifications safely.
17. Agents recover safely after failures.
18. No brokerage trading capability exists.
19. Audit history is retained.
20. Cloud service continues running when MacBook is switched off.
