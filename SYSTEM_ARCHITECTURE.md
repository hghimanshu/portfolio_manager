# System Architecture — Investment OS

## 1. Architectural Philosophy

Investment OS uses a **hybrid deterministic + agentic architecture**:
- **Deterministic Core (Python + Decimal + PostgreSQL):** All financial math (holdings reconciliation, FIFO/tax-lot matching, XIRR, concentration metrics, alert thresholds, duplicate detection) is 100% deterministic, unit-tested, and free of LLM hallucinations.
- **Agentic Intelligence Layer (9 Specialist Agents):** Scheduled or event-triggered LLM-backed workflows that synthesize fundamentals, macro news, SEC filings, tax rules, risk, and investor behaviour into structured Pydantic outputs.
- **No Over-Engineering:** No heavy multi-service mesh or custom agent framework required in v1. Agents are modular Python classes executed by Celery workers, communicating via PostgreSQL state + Redis queues + structured Pydantic contracts.

---

## 2. Technology Stack

| Layer | Technology | Rationale |
| :--- | :--- | :--- |
| **Language** | Python 3.12 | Ecosystem for finance, pandas, FastAPI, Pydantic, AI SDKs |
| **API Service** | FastAPI + Uvicorn | Healthchecks, file upload endpoints, internal webhook/admin API |
| **Primary Database** | PostgreSQL 16 | ACID transactions, JSONB for structured agent outputs, audit logs |
| **Cache & Broker** | Redis 7 | Celery broker, rate-limit counters, distributed locks, pause flags |
| **Workers & Scheduler** | Celery + Celery Beat | Reliable scheduled jobs, retries with exponential backoff, per-queue routing |
| **Telegram Interface** | `python-telegram-bot` (v21+, async) | Robust command handlers, conversation routing, inline keyboards, file uploads |
| **Data Ingestion** | `pandas` + `openpyxl` | INDmoney `.xlsx` and `.csv` parsing with strict Decimal conversion |
| **ORM & Migrations** | SQLAlchemy 2.0 (async/sync) + Alembic | Type-safe models and reproducible schema migrations |
| **Validation** | Pydantic v2 | Strict input/output schemas for all agents, APIs, and providers |
| **LLM Abstraction** | Provider-agnostic `LLMClient` | Supports Anthropic Claude, OpenAI, Google Gemini, and optional local Ollama |
| **Deployment** | Docker + Docker Compose | Identical local & cloud runtime; single-command deploy |

---

## 3. High-Level Component Diagram

```mermaid
flowchart TB
    User["Investor (Telegram App)"] <-->|"Allowlisted User ID Only"| Bot["Telegram Bot Service"]
    User -->|"Upload XLSX/CSV"| Bot
    Bot --> API["FastAPI Core Service"]
    API <--> DB[("PostgreSQL 16")]
    API <--> Redis[("Redis 7")]

    Beat["Celery Beat Scheduler"] -->|"Scheduled Tasks"| Redis
    Redis -->|"Task Queue"| Workers["Celery Workers"]

    subgraph Deterministic["Deterministic Engines"]
        Ingest["INDmoney Ingestion & Reconciliation"]
        PortEng["Portfolio & Tax-Lot Engine"]
        RiskEng["Concentration & Volatility Engine"]
        Dedup["Alert Deduplicator"]
    end

    subgraph Agents["9 Specialist Agents"]
        A1["1. Portfolio Manager"]
        A2["2. US Market Intel"]
        A3["3. Stock Research & Scout"]
        A4["4. Portfolio Risk Manager"]
        A5["5. India-US Tax Strategist"]
        A6["6. Event & Alert Monitor"]
        A7["7. Behaviour Analyst"]
        A8["8. Compliance & Audit"]
        A9["9. Chief Investment Strategist"]
    end

    Workers --> Deterministic
    Workers --> Agents
    Agents <--> DB
    Agents -->|"Cached Data First"| Providers["Modular Data Providers"]
    Agents -->|"Synthesis & Reasoning"| LLM["LLM Provider Adapter"]
    Agents -->|"Verified Alerts & Reports"| Bot
```

---

## 4. Data Flow & Execution Lifecycle

1. **Ingestion Flow:** User sends INDmoney `.xlsx`/`.csv` via Telegram (or places in `data/imports/`). Ingestion pipeline hashes file (SHA-256), archives raw copy, parses rows with `Decimal`, separates `EQUITY` vs `ETF` vs `CASH_FX` (`USD`), flags discrepancies (e.g., `$0.03` commission mismatch), and stores immutable `transactions` + `data_imports` rows.
2. **Market Data Refresh:** Scheduled Celery Beat jobs fetch prices, fundamentals, FX rates (`USD/INR`), SEC filings, and news via **Provider Adapters**, tagging every record with `source_url`, `fetched_at`, and `freshness_ttl`.
3. **Specialist Agent Runs:** Each agent runs on its own schedule (or event trigger), reads deterministic metrics + cached market data, checks the global/per-agent pause flag in Redis, executes its task, and persists a structured `AgentOutput` + `AgentExecution` log to PostgreSQL.
4. **Orchestration & Recommendation:** Chief Investment Strategist (Agent 9) aggregates outputs from Agents 1–8, resolves conflicts transparently, enforces the 16-field Recommendation schema, and passes through Compliance & Audit (Agent 8) before publishing.
5. **Notification & Deduplication:** Alert engine hashes event signatures (`ticker + event_type + window`) in Redis/Postgres to suppress duplicates, then dispatches via Telegram.

---

## 5. Telegram Command Centre Design

All commands and free-text messages pass through `AllowlistMiddleware` (rejecting any `user_id` not in `TELEGRAM_ALLOWED_USER_IDS` and logging unauthorized attempts).

| Command | Handler / Backing Service | Description |
| :--- | :--- | :--- |
| `/start` | System + Profile | Onboarding summary, system health, pause state, missing profile fields |
| `/help` | Static + Dynamic Registry | Categorized command reference and conversational examples |
| `/portfolio` | Portfolio Engine + Agent 1 | Current snapshot (or explicit notice if live holdings snapshot is missing) |
| `/holdings` | Portfolio Engine | Per-ticker breakdown (`AAPL`, `AMZN`, `GOOG`, `GRAB`, `GSAT`, `MSFT`, `NVDA`) + out-of-scope note |
| `/market` | Agent 2 (cached) | US market pulse: S&P 500, Nasdaq 100, 10Y Treasury, Fed/macro, USD/INR |
| `/opportunities` | Agent 3 + Agent 9 | Researched US stock opportunities with entry conditions & confidence |
| `/watchlist` | Watchlist table | Current watchlist, target prices, and thesis status |
| `/risk` | Risk Engine + Agent 4 | Concentration, sector/tech overlap, correlation, drawdown, FX risk |
| `/tax` | Tax Engine + Agent 5 | India–US tax summary, applicable FY/regime, missing LRS/loss info |
| `/tax_calendar` | `tax_rules` + Compliance | Upcoming advance tax dates, Form 67, Schedule FA, ITR deadlines |
| `/review` | Agent 9 (On-demand) | Full multi-agent portfolio review synthesis |
| `/news` | Agent 6 (cached) | Material corporate/regulatory news affecting holdings |
| `/ask <question>` | Conversational Router | Routes natural-language questions to relevant agents + DB context |
| `/agent_status` | `agent_executions` + Redis | Last run, status, errors, and pause state of all 9 agents |
| `/alerts` | `alerts` table | Active unacknowledged alerts |
| `/pause_all` | Redis + DB `system_state` | Immediately halts scheduled research & outbound alerts (retains all data) |
| `/resume_all` | Redis + DB `system_state` | Resumes scheduled tasks and notifications |
| `/data_status` | `data_imports` + `market_prices` | Imported files, flagged discrepancies, latest snapshot, data freshness |

**Conversational Mode:** Any non-command text message from an authorised user is classified by an intent router (Portfolio / Tax / Risk / Stock Comparison / Tip Evaluation / General Q&A), enriched with live DB facts (never generic guesses), and answered with explicit citations and data freshness timestamps.

---

## 6. LLM Provider Abstraction

`src/investment_os/providers/llm/base.py` defines a unified interface (`generate_structured(prompt, schema, model_tier)`):
- **`cloud_primary`** (e.g., Anthropic Claude Sonnet / Gemini Pro / OpenAI GPT-4o): Deep research synthesis, Chief Strategist, Tax Strategist.
- **`cloud_fast`** (e.g., Claude Haiku / Gemini Flash / GPT-4o-mini): News classification, event deduplication, conversational routing.
- **`local_optional`** (Ollama on M1 MacBook, e.g., `qwen2.5:14b` or `llama3.1:8b`): Optional local development/batch analysis; **never required** by cloud production.
