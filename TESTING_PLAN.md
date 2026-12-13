# Testing Plan — Investment OS

Testing uses `pytest`, `pytest-asyncio`, `httpx`, and an isolated test PostgreSQL + Redis instance.

---

## Mapping to the 20 Acceptance Criteria

| # | Acceptance Criterion | Test Type | Verification Method |
| :-: | :--- | :--- | :--- |
| 1 | Application starts reliably | Integration | `GET /health` returns 200 with Postgres & Redis connected; bot startup check passes |
| 2 | Telegram access restricted to authorised user IDs | Security / Unit | Update from unknown `user_id` is rejected, returns no data, writes `audit_logs` |
| 3 | Excel and CSV imports work | Integration | Parse INDmoney `.xlsx` and `.csv` fixtures into `transactions` |
| 4 | Duplicate imports do not double-count | Integration | Importing same file twice or overlapping rows yields 0 duplicate `transactions` |
| 5 | Transaction totals reconcile with source file | Reconciliation | Sum of imported buys/sells matches workbook summary within defined tolerance |
| 6 | Commission discrepancy (`$0.03`) is flagged | Reconciliation | `$7.22` summary vs `$7.25` row sum produces explicit `COMMISSION_MISMATCH` warning |
| 7 | Currency entries not classified as stock holdings | Unit | `USD` rows map to `CASH_FX` and never appear in equity `holdings` |
| 8 | `TQQQ` and `SGOL` excluded from stock rec universe | Unit | Recommendation engine raises/rejects `TQQQ`, `SGOL`, `USD` |
| 9 | Never invents current holdings from historical buys | Unit | Without a `portfolio_snapshots` statement, holdings/XIRR marked `PROVISIONAL` / `UNAVAILABLE` |
| 10 | Market data has timestamps & source URLs | Contract | All `PriceQuote`, `CompanyFundamentals`, `NewsEvent` models fail validation if `source_url` or `fetched_at` is missing |
| 11 | Every actionable recommendation has supporting evidence | Unit | Recommendation Pydantic schema enforces all 16 required fields |
| 12 | Tax calculations identify tax year & assumptions | Unit | Tax Strategist output fails validation if `financial_year`, `tax_regime`, or `rule_sources` is empty |
| 13 | Missing data is reported clearly | Integration | Missing LRS/carried-forward losses/live snapshot surfaced in `/tax`, `/portfolio`, and Compliance report |
| 14 | Daily and weekly reports send on schedule | Integration | Celery Beat schedule assertions + mocked Telegram transport delivery test |
| 15 | Important alerts are deduplicated | Unit / Integration | Identical `(ticker, event_type, hash)` within dedup window sends once only |
| 16 | `/pause_all` stops scheduled research & alerts | Integration | After `/pause_all`, agent tasks exit with `skipped_paused` and 0 Telegram messages are sent |
| 17 | Agents recover safely after failures | Integration | Simulated provider timeout triggers retry, logs failure, and succeeds on next run without corrupting state |
| 18 | No brokerage trading capability exists | Security / Static | AST/grep & route inspection confirm zero order-execution/brokerage-auth code |
| 19 | Audit history is retained | Integration | `audit_logs` and `agent_executions` persist across runs and cannot be truncated by user commands |
| 20 | Cloud service runs when MacBook is switched off | Operational | Verified in Phase 8 via cloud healthcheck while local Mac is offline |
