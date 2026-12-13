# Implementation Roadmap — Investment OS

## Phase Overview

| Phase | Name | Goal | Status |
| :--- | :--- | :--- | :--- |
| **0** | Discovery & Architecture | Workspace audit, architecture, schemas, provider selection, security, roadmap | **COMPLETE** |
| **1** | Foundation | Repo skeleton, Docker, Postgres, Redis, FastAPI, Telegram bot + allowlist | **COMPLETE** |
| **2** | Portfolio Ingestion | INDmoney XLSX/CSV parser, validation, dedup, reconciliation, `$0.03` flag | **COMPLETE** |
| **3** | Market Intelligence | Provider adapters (Finnhub/Tiingo, FMP, SEC EDGAR, FRED, FX), freshness | **COMPLETE** |
| **4** | Specialist Agents | BaseAgent + all 9 specialist agents, schedules, retry, pause controls | **COMPLETE** |
| **5** | Recommendation Engine | 16-field structured recommendations, conflict resolution, history | **COMPLETE** |
| **6** | Reports & Alerts | Daily/weekly Telegram reports, deduplicated alerts, conversational `/ask` | **COMPLETE** |
| **7** | Testing & Hardening | Full test suite against all 20 acceptance criteria, failure recovery | **COMPLETE** (1–19 automated; #20 in Phase 8) |
| **8** | Cloud Deployment | Production VPS/cloud setup, TLS, encrypted backups, 24/7 verification | **CODE READY** (launch on VPS whenever user chooses) |
| **9** | Future Expansion | Indian equities, MFs, ETFs, gold/silver (user-approved) | **COMPLETE** |

---

## Claude Code Task-by-Task Build Instructions

Each task below is a bounded unit of work for Claude Code, supervised by Antigravity.

### Phase 1 — Foundation
- **Task 1.1: Project Skeleton & Config**
  - *Files:* `pyproject.toml`, `src/investment_os/core/config.py`, `src/investment_os/core/logging.py`, `src/investment_os/core/security.py`, `src/investment_os/core/pause.py`.
  - *Behavior:* Pydantic `Settings` loading `.env`, fail-closed check for `TELEGRAM_ALLOWED_USER_IDS`, Fernet encryption helper, structured JSON logging.
  - *Tests:* Config validation tests, Fernet roundtrip tests, fail-closed allowlist test.
- **Task 1.2: Database & Migrations**
  - *Files:* `src/investment_os/db/base.py`, `src/investment_os/db/models/*.py`, `alembic.ini`, `alembic/versions/0001_initial.py`.
  - *Behavior:* All 22 tables from `DATABASE_SCHEMA.md` with `NUMERIC(18,6)`/`NUMERIC(18,4)` money columns and seed script for `investor_profile` + Phase 1 `securities_master` (`AAPL`, `AMZN`, `GOOG`, `GRAB`, `GSAT`, `MSFT`, `NVDA` with `in_phase1_universe=True`; `TQQQ`, `SGOL`, `USD` with `in_phase1_universe=False`).
  - *Tests:* Migration up/down against test Postgres, seed idempotency test.
- **Task 1.3: Docker, FastAPI & Celery Skeleton**
  - *Files:* `Dockerfile`, `docker-compose.yml`, `src/investment_os/api/main.py`, `src/investment_os/workers/celery_app.py`.
  - *Behavior:* `/health` endpoint checking Postgres + Redis; Celery worker + Beat connected to Redis.
  - *Tests:* FastAPI `/health` integration test.
- **Task 1.4: Telegram Bot & Allowlist**
  - *Files:* `src/investment_os/bot/app.py`, `src/investment_os/bot/middleware.py`, `src/investment_os/bot/handlers/core.py`.
  - *Behavior:* `/start`, `/help`, `/pause_all`, `/resume_all`, `/agent_status`, `/data_status` wired; unauthorized user IDs rejected and logged to `audit_logs`.
  - *Tests:* Allowlist unit/integration tests (authorized passes, unauthorized blocked & audited).

### Phase 2 — Portfolio Ingestion
- **Task 2.1: INDmoney XLSX/CSV Parser & Validator**
  - *Files:* `src/investment_os/ingestion/indmoney_parser.py`, `src/investment_os/ingestion/schemas.py`.
  - *Behavior:* Parses `4559536_ALL_2027_v13(1).xlsx` (and CSV equivalents) using `Decimal`; classifies `USD` as `CASH_FX`, `TQQQ`/`SGOL` as `ETF` (out of Phase 1 stock universe), individual shares as `US_EQUITY`.
  - *Tests:* Test against actual `4559536_ALL_2027_v13(1).xlsx` (or fixture matching its exact 91-row structure): verify 91 rows, `~$2,308.84` buy total, `$0` sell total, and explicit `$0.03` commission discrepancy flag (`$7.22` vs `$7.25`).
- **Task 2.2: Idempotent Import Pipeline & Reconciliation Engine**
  - *Files:* `src/investment_os/ingestion/pipeline.py`, `src/investment_os/engines/portfolio.py`, `src/investment_os/engines/tax_lots.py`.
  - *Behavior:* SHA-256 file dedup + row `dedup_hash`; preserves raw file; never infers live holdings from historical buys without a holdings snapshot; labels XIRR/unrealised PnL `UNAVAILABLE` when data is incomplete.
  - *Tests:* Duplicate import test (0 new rows on re-import), currency-not-stock test, no-fabricated-holdings test.

### Phase 3 — Market Intelligence & Data Providers
- **Task 3.1: Provider Adapters & Caching**
  - *Files:* `src/investment_os/providers/market/*.py`, `src/investment_os/providers/fx/*.py`, `src/investment_os/providers/macro/fred.py`, `src/investment_os/providers/sec/edgar.py`.
  - *Behavior:* Finnhub/Tiingo quote & bars, FMP fundamentals, SEC EDGAR filings, FRED macro, Frankfurter USD/INR, Redis caching + rate limits + provenance fields.
  - *Tests:* Mocked HTTP contract tests verifying `source_url`, `fetched_at`, rate-limit handling, and stale-data detection.

### Phase 4 — Specialist Agents
- **Task 4.1: BaseAgent & LLM Adapter**
  - *Files:* `src/investment_os/agents/base.py`, `src/investment_os/providers/llm/*.py`.
  - *Behavior:* Pause check, Redis distributed lock, `agent_executions` logging, structured Pydantic output, retry/escalation.
- **Task 4.2: Deterministic Risk & Tax Rule Seeding**
  - *Files:* `src/investment_os/engines/risk.py`, `src/investment_os/db/seeds/tax_rules.py`.
  - *Behavior:* Concentration/correlation math; versioned `tax_rules` table seeded with India–US rules (with source URLs, FY, regime, and `requires_ca_review` flags — zero hardcoded rates in code).
- **Task 4.3: Implement Agents 1–9**
  - *Files:* `src/investment_os/agents/portfolio_manager.py` ... `chief_strategist.py`.
  - *Tests:* Schema validation, pause-respect tests, conflict-resolution tests (e.g., Risk Manager challenging Risky BUY), tax FY/regime assertion tests.

### Phase 5 — Recommendation Engine
- **Task 5.1: 16-Field Recommendation Builder & Gatekeeper**
  - *Files:* `src/investment_os/engines/recommendations.py`.
  - *Behavior:* Enforces all 16 required fields, blocks `TQQQ`/`SGOL`/`USD` from stock recs, blocks recs with invented prices, persists to `recommendations` + `audit_logs`.
  - *Tests:* Universe exclusion test, missing-price block test, 16-field completeness test.

### Phase 6 — Reports, Alerts & Conversational Bot
- **Task 6.1: Daily & Weekly Report Builders + Schedules**
- **Task 6.2: Alert Deduplicator & Event Triggers**
- **Task 6.3: Full Telegram Command Set & Conversational `/ask` Router**

### Phase 7 — Testing & Hardening
- **Task 7.1:** End-to-end verification suite covering all 20 Acceptance Criteria, failure recovery, and zero-trading-capability assertions.

### Phase 8 — Cloud Deployment
- **Task 8.1:** Production Docker Compose, reverse proxy, automated encrypted `pg_dump` backups, uptime/health alerts, and runbook verification.
