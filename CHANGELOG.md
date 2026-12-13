# Changelog — Investment OS

## [1.1.0] — 2026-12-13 (V2 Feature Branch: Quant, AMFI Repricing, Journal & Dashboard)
### Added
- Statistical risk engine (`compute_statistical_risk_metrics`): annualized volatility, max drawdown, and pairwise Pearson correlation (`r`) surfaced in `/diversification`.
- FRED macro indicators (`DGS10` 10Y Treasury, `FEDFUNDS`) synced into `/market` + 4-hour Celery Beat intraday alert dispatch (`investment_os.dispatch_alerts`).
- Live Indian Mutual Fund auto-repricing via official AMFI NAVs (`reprice_indian_mfs_from_amfi`, `/reprice_mf`, and daily 22:30 IST Beat schedule).
- Decision Journal (`/journal <TICKER> <note>`) integrated into Agent 7 (`BehaviourAnalystAgent`).
- Private Read-Only Web Dashboard (`GET /dashboard` & `GET /api/dashboard/summary`, zero trading capability).
- Added `TODO.md` tracking remaining deferred items (CA Tax Filing Pack: SBI TTBR, Dividend Importer, Schedule FA Export).

## [1.0.0] — 2026-12-13 (Phase 8 Cloud Deployment Kit Ready)
### Added
- Production Docker Compose override (`docker-compose.prod.yml`) with log rotation, 4 GB VPS memory limits, Redis AOF persistence, persistent Beat schedule, and API healthcheck.
- Production scripts: `scripts/deploy_vps.sh`, `scripts/restore_postgres.sh`, and `scripts/healthcheck_alert.sh` (5-minute cron with Telegram outage alerting).
- Complete 10-minute Cloud Launch Playbook & local-to-VPS migration steps in `DEPLOYMENT_GUIDE.md`.
- Institutional Pro Tools (`/goal`, `/simulate`, `/tax_harvest`, `/estate_tax`, `/earnings`, `/confirm_splits`, `/set_profile`, `/daily`, `/weekly`) + live Celery Beat HTML report auto-push.

## [0.9.0] — 2026-12-12 (Phase 9 Multi-Asset Expansion — User Approved)
### Added
- Indian Equities & Indian Mutual Funds CSV/XLSX parser & importer (`src/investment_os/ingestion/indian_parser.py`) supporting Zerodha/Groww/INDmoney Indian formats in INR (`Decimal`).
- Multi-Asset Net Worth, Currency Split (`USD %` vs `INR %`), & Asset-Class Allocation engine (`src/investment_os/engines/multi_asset.py`) combining US stocks, Gold/Silver, ETFs, Indian equities, and Indian mutual funds toward the ₹5 Cr (2030) goal.
- New Phase 9 visual Telegram commands (`src/investment_os/bot/handlers/phase9.py`): `/assets`, `/discover_india`, and `/discover_etfs`, plus automatic Indian CSV/XLSX upload fallback in Telegram.
- 50 automated tests passing across all phases with clean Ruff lint.

## [0.8.0] — 2026-12-12 (Phase 7 Complete)
### Added
- Consolidated Phase 7 acceptance matrix (`tests/test_acceptance_matrix.py`) covering API admin token enforcement, zero destructive/trading FastAPI routes, full real-data ingestion → reconciliation → 9 agents → reports → pause gate → audit trail flow.
- Production encrypted PostgreSQL backup script (`scripts/backup_postgres.sh`).
- 44 automated tests passing across Phases 1–7 with clean Ruff lint.

## [0.7.0] — 2026-12-12 (Phase 6 Complete)
### Added
- Daily report builder and 14-section weekly report builder (`src/investment_os/reporting/reports.py`).
- Deduplicated Telegram alert dispatcher (`dispatch_pending_alerts()`) respecting global pause (`/pause_all`).
- Full 18-command Telegram Command Centre (`src/investment_os/bot/handlers/intelligence.py` + `core.py`) including conversational `/ask` router backed by live DB records.
- Celery Beat schedule configured in `Asia/Kolkata` timezone (`scheduled-agent-sweep`, `daily-telegram-report`, `weekly-telegram-report`), all pause-aware.
- 41 automated tests passing across Phases 1–6.

## [0.6.0] — 2026-12-12 (Phase 5 Complete)
### Added
- 16-field `RecommendationDraft` schema and `publish_recommendation()` gatekeeper (`src/investment_os/engines/recommendations.py`).
- Enforces Phase 1 universe exclusion (`TQQQ`, `SGOL`, `USD`, `COPX`, `VZLA` rejected via `ScopeViolationError`).
- Requires verified positive price, timezone-aware timestamp, and valid `http(s)` source URLs.
- Integrates Risk Manager `challenge_proposed_buy()` on `STRONG_BUY`/`BUY`/`ADD` proposals, supersedes old active recs, and logs append-only `AuditLog` entries.
- 37 automated tests passing across Phases 1–5.

## [0.5.0] — 2026-12-12 (Phase 4 Complete)
### Added
- Replaceable LLM adapter interface (`src/investment_os/providers/llm/base.py`) with safe `NullLLMClient` fallback.
- Deterministic portfolio risk engine (`src/investment_os/engines/risk.py`) detecting concentration, sector overlap, leveraged ETF exposure (`TQQQ`, `USD`), and `challenge_proposed_buy()`.
- Versioned India–US `tax_rules` seed (`src/investment_os/db/seeds/tax_rules.py`) for `FY2026-27` (zero hardcoded tax rates in logic; CA review flags & official source URLs included).
- `BaseAgent` contract (`src/investment_os/agents/base.py`) with pause gate, execution logging, output persistence, and fault recovery.
- All 9 specialist agents (`src/investment_os/agents/specialists.py`) and `run_all_agents()` orchestrator.
- 30 automated tests passing across Phases 1–4.

## [0.4.0] — 2026-12-12 (Phase 3 Complete)
### Added
- Modular provider layer (`src/investment_os/providers/`) with mandatory `ProvenanceModel` (`source_name`, `source_url`, `fetched_at`) and strict `Decimal` conversion.
- Concrete async adapters: `FinnhubProvider` (quotes + news), `FmpProvider` (income statements), `SecEdgarProvider` (10-K/10-Q/8-K with declared `User-Agent`), `FredProvider` (US macro), `FrankfurterFxProvider` (spot `USD/INR` with explicit SBI TTBR Rule 115 tax disclaimer).
- Redis `ProviderCache` helper with graceful offline fallback and `check_data_freshness()` SLA checker (`FRESH` / `STALE` / `MISSING`).
- Mocked `httpx.MockTransport` contract tests in `tests/test_providers.py` (no live API keys required).

## [0.3.0] — 2026-12-12 (Phase 2 Complete)
### Added
- INDmoney `.xlsx`/`.csv` parser (`src/investment_os/ingestion/indmoney_parser.py`) supporting both Trades Reports and Holdings Reports using `Decimal` arithmetic only.
- Fixed `openpyxl` `read_only=True` truncation quirk on INDmoney exports with stale `<dimension>` metadata.
- Idempotent `ImportPipeline` (`src/investment_os/ingestion/pipeline.py`) with SHA-256 file archival, cross-file row deduplication (`dedup_hash`), masked account numbers, and explicit `DataIssue` persistence.
- Deterministic portfolio reconciliation engine (`src/investment_os/engines/portfolio.py`) distinguishing ledger vs holdings snapshot, labeling `XIRR` as `UNAVAILABLE` when incomplete, and surfacing price-discontinuity split candidates as `PROPOSED` `CorporateAction` rows (never silently applied).
- Added `CorporateAction` and `DataIssue` ORM tables (24 tables total), widened quantity/amount precision to `NUMERIC(24,9)` / `NUMERIC(20,8)`, and added `is_leveraged` + classification provenance columns to `securities_master`.
- **Correction from real Holdings Report (`4559536_ALL_20261211_v13.xlsx`):** `USD` is **ProShares Ultra Semiconductors** (2x leveraged ETF), NOT currency cash. Kept excluded from Phase 1 stock recommendation universe with `AssetClass.ETF` and `is_leveraged=True`.
- 19 automated tests passing (including real-file tests against all 3 INDmoney `.xlsx` exports).

## [0.2.0] — 2026-12-11 (Phase 1 Complete)
### Added
- Python package structure (`pyproject.toml`, `src/investment_os/`) with Ruff & Pytest config.
- Core configuration, JSON logging, Fernet field encryption, fail-closed Telegram allowlist, and `PauseController` (`global_pause` + per-agent pause).
- SQLAlchemy 2.0 ORM models for all 22 tables (`NUMERIC(18,6)`/`NUMERIC(18,4)`, zero `FLOAT` columns), Alembic setup, and idempotent Phase 1 seeding (`investor_profile`, `securities_master`).
- FastAPI service (`/health`, `/system/status`), Celery worker/beat skeleton, `Dockerfile`, and `docker-compose.yml`.
- Telegram bot (`python-telegram-bot`) with allowlist middleware and `/start`, `/help`, `/pause_all`, `/resume_all`, `/agent_status`, `/data_status`.
- 13 automated Phase 1 unit/integration/security tests passing.

## [0.1.0] — 2026-12-11 (Phase 0 Complete)
### Added
- Inspected empty workspace and established permanent project rules (`AGENTS.md`, `CLAUDE.md`).
- Created full Phase 0 architectural & operational documentation:
  - `README.md`
  - `PROJECT_REQUIREMENTS.md`
  - `SYSTEM_ARCHITECTURE.md`
  - `AGENT_SPECIFICATIONS.md`
  - `DATABASE_SCHEMA.md`
  - `DATA_SOURCES.md`
  - `SECURITY.md`
  - `IMPLEMENTATION_ROADMAP.md`
  - `TESTING_PLAN.md`
  - `DEPLOYMENT_GUIDE.md`
- Added `.gitignore`, `.env.example`, and `data/imports/` directory for INDmoney exports.
