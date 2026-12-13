# Agent Specifications — Investment OS

## 1. Agent Responsibility Matrix

| ID | Agent Name | Primary Role | Schedule | LLM Used? | Key Data Inputs | Primary Outputs |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **A1** | **Portfolio Manager** | Ingestion reconciliation, holdings, cost basis, XIRR, benchmarks | On import + Daily 06:00 IST | Minimal (summary only) | `transactions`, `portfolio_snapshots`, `market_prices`, `fx_rates` | Reconciled holdings, NAV, allocation, discrepancy flags |
| **A2** | **US Market Intelligence** | Macro, indices, Fed, yields, earnings calendar, USD | Daily 07:00 IST & 19:30 IST | Yes (synthesis) | Index prices, FRED macro, Treasury yields, macro news | Market pulse, regime assessment, macro risks |
| **A3** | **Stock Research & Scout** | Deep fundamental & valuation research on holdings + prospects | 2x/week + On-demand | Yes (deep analysis) | Financials, SEC filings, earnings, consensus, prices | Fundamental scorecards, valuation bands, thesis & invalidation |
| **A4** | **Portfolio Risk Manager** | Concentration, correlation, tech exposure, drawdown, FX risk | Daily 07:30 IST + Pre-BUY check | Hybrid (math + critique) | Holdings, historical returns, sector map, proposed BUYs | Risk metrics, correlation warnings, BUY vetoes/challenges |
| **A5** | **India–US Tax Strategist** | STCG/LTCG, DTAA, Form 67, Sch FA/FSI/TR, LRS/TCS, estate tax | Weekly + Pre-SELL check | Hybrid (DB rules + reasoning) | `tax_rules`, `tax_lots`, `investor_profile`, `fx_rates` | Tax impact estimates, compliance gaps, CA review flags |
| **A6** | **Corporate Event & Alert Monitor** | Earnings, guidance, M&A, lawsuits, regulatory, price triggers | Every 30 min (US market hrs) / 4h off-hrs | Yes (triage) | News feeds, SEC 8-K/10-Q/10-K, price alerts | Deduplicated high-signal `alerts` |
| **A7** | **Investor Behaviour Analyst** | FOMO, panic selling, overtrading, thesis drift, tax-blindness | Weekly (Sunday) | Yes (evaluation) | `transactions`, `recommendations`, `user_feedback` | Weekly behavioural scorecard & habit alerts |
| **A8** | **Compliance & Audit Agent** | Data freshness, integrity, missing data, evidence trails, deadlines | Daily 08:00 IST + Pre-publish gate | Minimal (rule checks) | All tables, `agent_executions`, `audit_logs` | Integrity report, freshness warnings, audit sign-off |
| **A9** | **Chief Investment Strategist** | Multi-agent synthesis, conflict resolution, final 16-field recs | Daily + Weekly + On-demand | Yes (reasoning) | Outputs from A1–A8 + `investor_profile` | Final recommendations, Daily/Weekly reports, `/review` |

---

## 2. Shared Agent Contract

Every agent inherits from `BaseAgent` and implements:
- `agent_id: str`, `version: str`
- `input_schema: Type[BaseModel]`, `output_schema: Type[BaseModel]`
- **Pause Check:** Before running, checks `is_paused(agent_id)` (global `/pause_all` or per-agent pause).
- **Execution Logging:** Writes `agent_executions` row (`started_at`, `status`, `duration_ms`, `tokens_used`, `error_message`).
- **Uncertainty & Escalation:** Every `AgentOutput` includes `confidence: HIGH | MEDIUM | LOW`, `data_gaps: list[str]`, `assumptions: list[str]`, and `escalate_to_orchestrator: bool`.
- **Retry Policy:** Transient network/LLM errors retry via Celery (`max_retries=3`, exponential backoff + jitter). Persistent failures log an error and send a system health alert if critical.

---

## 3. Detailed Agent Specifications

### Agent 1 — Portfolio Manager (`portfolio_manager`)
- **Forbidden:** Never invent share counts, prices, or dates; never assume historical buys = current holdings; never silently reconcile the `$0.03` commission discrepancy; never classify `USD` as stock or `TQQQ`/`SGOL` into Phase 1 equity recommendations.
- **Deterministic Core:** Pandas/OpenPyXL parser -> `Decimal` ledger -> FIFO tax-lot engine -> XIRR (only when complete cash-flow series exists; otherwise labeled `UNAVAILABLE`).

### Agent 2 — US Market Intelligence (`us_market_intel`)
- **Scope:** S&P 500, Nasdaq 100, Dow, VIX, 2Y/10Y Treasury yields, Fed funds & FOMC minutes, CPI/PCE/NFP, sector rotation, USD/INR.
- **Rule:** Strictly separate `verified_fact` (e.g., "CPI YoY 2.7% per BLS") from `analyst_opinion` (e.g., "markets expect a cut").

### Agent 3 — Stock Research & Opportunity Scout (`stock_research_scout`)
- **Scope:** Existing Phase 1 universe (`AAPL`, `AMZN`, `GOOG`, `GRAB`, `GSAT`, `MSFT`, `NVDA`) + vetted US individual equities (no penny stocks `< $5` or market cap `< $500M` unless explicitly overridden, no hype/meme promos).
- **Checklist:** Revenue/EPS growth, FCF margin, ROIC, debt/equity, moat, management, valuation (P/E, EV/FCF, DCF sanity), upcoming earnings, insider/institutional trends.
- **Distinction:** Explicitly classify candidates as: (a) worth researching, (b) buy at current price, (c) buy only at lower target price, or (d) avoid.

### Agent 4 — Portfolio Risk Manager (`portfolio_risk_manager`)
- **Metrics:** Single-stock weight %, GICS sector weight %, Big-Tech/AI factor overlap, pairwise return correlation (60d/252d), annualized volatility, max drawdown, liquidity (ADV), USD/INR FX sensitivity.
- **Authority:** Must challenge Agent 3's `BUY`/`ADD` proposals whenever concentration (e.g., single stock > 25% or correlated tech > 60%) or valuation risk is excessive.

### Agent 5 — India–US Tax Strategist (`india_us_tax_strategist`)
- **Coverage:** Indian Resident under New Tax Regime (subject to annual profile check):
  - Foreign equity STCG vs LTCG holding period & tax rates (fetched from versioned `tax_rules` table, never hardcoded).
  - INR conversion using SBI TT Buying Rate (TTBR) rules.
  - US dividend 25% withholding under India–US DTAA (with valid W-8BEN) & Foreign Tax Credit (Form 67 before ITR).
  - Schedule FA (calendar year vs FY nuances), Schedule FSI, Schedule TR.
  - LRS remittance limits & TCS thresholds.
  - Advance tax quarterly schedule (Jun 15, Sep 15, Dec 15, Mar 15).
  - US Estate Tax exposure above `$60,000` situs threshold for non-resident aliens.
- **Mandatory Guardrail:** Every output includes `financial_year`, `tax_regime`, `rule_sources`, `unresolved_questions`, and `ca_review_recommended: bool`.

### Agent 6 — Corporate Event & Alert Monitor (`event_alert_monitor`)
- **Triggers:** Earnings releases/surprises, guidance cuts/raises, dividends, M&A, SEC 8-K material events, regulatory/antitrust actions, CEO/CFO departures, major lawsuits, price moves exceeding configurable volatility-adjusted thresholds (e.g., `±5%` intraday or `2.5σ`).
- **Noise Control:** Deduplicates via `(ticker, event_category, canonical_event_hash)` within a 24–72h window.

### Agent 7 — Investor Behaviour Analyst (`behaviour_analyst`)
- **Focus:** Evaluates *decision quality* at entry/exit time (not hindsight outcome): FOMO buying after sharp rallies, panic selling, averaging down on broken theses, overtrading, ignoring tax-lot LTCG thresholds or Form 67 deadlines.
- **Cadence:** Weekly behavioural review + gentle pre-decision flags if user asks to evaluate a tip.

### Agent 8 — Compliance & Audit Agent (`compliance_audit`)
- **Checks:** Data freshness SLA (e.g., prices < 24h on market days, FX < 48h), missing profile fields, unconfirmed holdings snapshots, commission/row discrepancies, recommendation 16-field completeness, and tax compliance calendar deadlines.
- **Gatekeeper:** Blocks incomplete recommendations from being sent as `ACTIONABLE` without explicit `PROVISIONAL / MISSING DATA` banners.

### Agent 9 — Chief Investment Strategist (`chief_strategist`)
- **Synthesis:** Weighs Agent 3 (opportunity) vs Agent 4 (risk) vs Agent 5 (tax cost) vs Agent 1 (portfolio fit) vs Agent 8 (data quality).
- **Conflict Resolution:** When agents disagree (e.g., A3 says `BUY NVDA`, A4 warns of 35% tech concentration), A9 must surface both views explicitly and explain the final decision.
- **Compliance:** Never claims to be a SEBI/SEC-registered advisor or promises returns.
