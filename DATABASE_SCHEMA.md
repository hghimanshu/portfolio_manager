# Database Schema — Investment OS

Engine: **PostgreSQL 16** (with `pgcrypto` / app-level Fernet encryption for sensitive fields).  
Numeric precision: `NUMERIC(18, 6)` for quantities and prices; `NUMERIC(18, 4)` for currency amounts. **Never use FLOAT for money.**

---

## 1. Epistemic & Provenance Standard

All knowledge/research/rule tables include:
- `epistemic_type` ENUM: `verified_fact`, `user_provided`, `agent_assumption`, `analyst_opinion`, `unverified`
- `source_name` (`TEXT`), `source_url` (`TEXT`, nullable), `observed_at` (`TIMESTAMPTZ`), `created_at` (`TIMESTAMPTZ`).

---

## 2. Core Tables Overview (20 Entities)

### A. Investor & System State
1. **`investor_profile`** — `id`, `field_key` (unique), `field_value` (JSONB, encrypted if sensitive), `source`, `last_confirmed_at`, `needs_reconfirmation`, `notes`.
2. **`user_preferences`** — `id`, `key`, `value` (JSONB), `updated_at`. (e.g., report times, alert thresholds, phase_9_enabled=false).
3. **`system_state`** — `key` (PK, e.g., `global_pause`, `agent_pause:stock_research_scout`), `value` (JSONB), `updated_by`, `updated_at`.

### B. Ingestion & Securities Master
4. **`data_imports`** — `id` (UUID), `filename`, `file_hash_sha256` (unique), `file_type` (`xlsx`/`csv`), `raw_storage_path`, `imported_at`, `row_count`, `status` (`completed`/`completed_with_warnings`/`failed`), `reconciliation_summary` (JSONB, e.g., commission `$7.22` vs `$7.25` discrepancy).
5. **`securities_master`** — `ticker` (PK), `exchange`, `company_name`, `asset_class` (`us_equity`, `etf`, `cash_fx`, `in_equity`, `in_mf`, `commodity`), `sector`, `industry`, `currency`, `in_phase1_universe` (BOOLEAN — `TRUE` for AAPL/AMZN/GOOG/GRAB/GSAT/MSFT/NVDA; `FALSE` for TQQQ/SGOL/USD), `is_active`.

### C. Portfolio Ledger & Holdings
6. **`transactions`** — `id` (UUID), `import_id` (FK `data_imports`), `external_ref` (nullable), `dedup_hash` (unique), `trade_date`, `settlement_date`, `ticker` (FK `securities_master`), `txn_type` (`BUY`, `SELL`, `DIVIDEND`, `FX_CONVERSION`, `CASH_DEPOSIT`, `CASH_WITHDRAWAL`, `FEE`, `SPLIT`), `quantity` (`NUMERIC(18,6)`), `price_usd` (`NUMERIC(18,6)`), `gross_amount_usd` (`NUMERIC(18,4)`), `commission_usd` (`NUMERIC(18,4)`), `net_amount_usd` (`NUMERIC(18,4)`), `fx_rate_inr` (nullable), `raw_row` (JSONB), `created_at`.
7. **`portfolio_snapshots`** — `id` (UUID), `snapshot_date`, `source` (`user_statement`, `reconciled_provisional`), `is_verified_complete` (BOOLEAN), `total_value_usd`, `total_value_inr`, `cash_usd`, `notes`, `created_at`.
8. **`holdings`** — `id` (UUID), `snapshot_id` (FK `portfolio_snapshots`), `ticker`, `quantity`, `avg_cost_usd`, `market_price_usd`, `market_value_usd`, `unrealised_pnl_usd`, `weight_pct`, `is_provisional` (BOOLEAN).
9. **`tax_lots`** — `id` (UUID), `ticker`, `acquisition_txn_id` (FK `transactions`), `acquired_date`, `original_qty`, `remaining_qty`, `cost_basis_usd`, `cost_basis_inr`, `fx_rate_at_acquisition`, `is_complete_history` (BOOLEAN).

### D. Market Data & Fundamentals
10. **`market_prices`** — `id` (BIGSERIAL), `ticker`, `price_date` / `price_timestamp`, `open`, `high`, `low`, `close`, `volume`, `currency`, `is_delayed` (BOOLEAN), `source_name`, `source_url`, `fetched_at`. Unique index on `(ticker, price_timestamp, source_name)`.
11. **`fx_rates`** — `id` (BIGSERIAL), `pair` (`USD/INR`), `rate_date`, `rate` (`NUMERIC(18,6)`), `rate_type` (`spot`, `sbi_ttbr`), `source_name`, `source_url`, `fetched_at`.
12. **`company_fundamentals`** — `id` (UUID), `ticker`, `period_end`, `period_type` (`Q`/`FY`), `revenue`, `net_income`, `eps`, `fcf`, `total_debt`, `cash`, `pe_ratio`, `ev_fcf`, `raw_metrics` (JSONB), `source_name`, `source_url`, `fetched_at`.

### E. Intelligence, Watchlist & Recommendations
13. **`news_events`** — `id` (UUID), `ticker` (nullable for macro), `event_type`, `headline`, `summary`, `event_timestamp`, `content_hash` (unique), `epistemic_type`, `source_name`, `source_url`, `fetched_at`.
14. **`research_reports`** — `id` (UUID), `ticker`, `agent_id`, `thesis`, `valuation_band`, `invalidation_criteria`, `confidence`, `structured_payload` (JSONB), `created_at`.
15. **`watchlist`** — `ticker` (PK/FK), `status` (`watching`, `target_entry`, `avoid`), `target_buy_price_usd`, `rationale`, `added_by`, `updated_at`.
16. **`recommendations`** — `id` (UUID), `ticker`, `action` (`STRONG_BUY`, `BUY`, `ADD`, `HOLD`, `WATCH`, `TRIM`, `EXIT`, `AVOID`), `verified_price_usd`, `price_timestamp`, `entry_exit_conditions`, `suggested_allocation_text`, `thesis`, `fundamental_evidence`, `valuation_assessment`, `time_horizon`, `confidence`, `risk_factors`, `invalidation_criteria`, `concentration_impact`, `tax_implications`, `source_urls` (JSONB), `data_freshness`, `agent_consensus_summary`, `status` (`active`, `superseded`, `expired`), `created_at`.
17. **`alerts`** — `id` (UUID), `ticker` (nullable), `severity` (`CRITICAL`, `HIGH`, `INFO`), `alert_type`, `dedup_key`, `title`, `why_it_matters`, `action_required`, `sent_via_telegram` (BOOLEAN), `sent_at`, `acknowledged_at`, `created_at`. Index on `(dedup_key, created_at)`.

### F. India–US Tax Rules & Feedback
18. **`tax_rules`** — `id` (UUID), `rule_code`, `rule_name`, `jurisdiction` (`IN`, `US`, `IN_US_DTAA`), `financial_year` (e.g., `FY2026-27`), `tax_regime` (`new`, `old`, `both`), `effective_from`, `effective_to` (nullable), `parameters` (JSONB), `official_source_name`, `official_source_url`, `last_verified_at`, `confidence`, `unresolved_questions`, `requires_ca_review` (BOOLEAN).
19. **`user_feedback`** — `id` (UUID), `recommendation_id` (FK, nullable), `feedback_type` (`executed_manually`, `skipped`, `tip_submitted`, `profile_correction`), `user_note`, `actual_action_taken` (JSONB), `created_at`.

### G. Agent Execution & Audit Trail
20. **`agent_executions`** — `id` (UUID), `agent_id`, `task_id` (Celery ID), `trigger` (`scheduled`, `event`, `user_command`), `status` (`running`, `success`, `failed`, `skipped_paused`), `started_at`, `finished_at`, `tokens_used`, `cost_usd_est`, `error_detail`, `data_gaps` (JSONB).
21. **`agent_outputs`** — `id` (UUID), `execution_id` (FK `agent_executions`), `agent_id`, `schema_version`, `payload` (JSONB), `confidence`, `escalated` (BOOLEAN), `created_at`.
22. **`audit_logs`** — `id` (BIGSERIAL), `actor` (`system`, `user:<id>`, `agent:<id>`), `action`, `entity_type`, `entity_id`, `details` (JSONB), `created_at` (append-only).
