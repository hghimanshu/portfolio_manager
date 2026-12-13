# Investment OS

**Autonomous Multi-Agent Investment Intelligence, Portfolio Management & India–US Tax Optimisation System**

Investment OS is a 24/7 personal decision-support platform that monitors US equity holdings, analyses companies and macro markets, evaluates portfolio risk, tracks India–US tax compliance, and delivers actionable recommendations and reports via Telegram.

> **Core Principle:** Investment OS acts like a coordinated team of independent investment research specialists, while the investor retains 100% control over every trade. **No brokerage trading or fund-transfer capability exists.**

---

## Project Status

- **Current Phase:** Phase 0 — Discovery, Architecture & Documentation (Complete)
- **Next Phase:** Phase 1 — Foundation (FastAPI, PostgreSQL, Redis, Docker, Telegram Bot & Allowlist)

---

## Documentation Map

| Document | Purpose |
| :--- | :--- |
| [AGENTS.md](./AGENTS.md) | Permanent rules for Claude Code & Antigravity |
| [PROJECT_REQUIREMENTS.md](./PROJECT_REQUIREMENTS.md) | Product scope, investor profile, recommendation spec & acceptance criteria |
| [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) | Technical stack, services, data flows & Telegram Command Centre |
| [AGENT_SPECIFICATIONS.md](./AGENT_SPECIFICATIONS.md) | 9 specialist agents, responsibility matrix, schemas & schedules |
| [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) | PostgreSQL schema, provenance model & audit tables |
| [DATA_SOURCES.md](./DATA_SOURCES.md) | Provider comparison, licensing, rate limits & adapter design |
| [SECURITY.md](./SECURITY.md) | Threat model, permissions, encryption, pause controls & backups |
| [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md) | Phases 0–9 and bounded Claude Code tasks |
| [TESTING_PLAN.md](./TESTING_PLAN.md) | Automated test strategy mapped to all 20 acceptance criteria |
| [DEPLOYMENT_GUIDE.md](./DEPLOYMENT_GUIDE.md) | Cloud hosting, Docker production setup & optional local Mac M1 workflow |
| [CHANGELOG.md](./CHANGELOG.md) | Versioned project history |

---

## Repository Layout (Planned)

```text
investment_os/
├── AGENTS.md
├── CLAUDE.md
├── README.md
├── .env.example
├── docker-compose.yml
├── data/
│   └── imports/              # User-supplied INDmoney XLSX/CSV files
├── docs/                     # Supplemental notes if needed
├── src/
│   └── investment_os/
│       ├── api/              # FastAPI routes & healthchecks
│       ├── bot/              # Telegram Command Centre
│       ├── core/             # Config, logging, security, encryption, pause state
│       ├── db/               # SQLAlchemy models, session, Alembic migrations
│       ├── ingestion/        # INDmoney XLSX/CSV parsers, validators, reconciliation
│       ├── providers/        # Market data, fundamentals, news, FX, SEC, LLM adapters
│       ├── engines/          # Deterministic portfolio, tax-lot, risk, recommendation engines
│       ├── agents/           # 9 specialist agents + orchestrator
│       ├── reporting/        # Daily/weekly report builders & alert deduplication
│       └── workers/          # Celery tasks & Beat schedules
└── tests/                    # Unit, integration, reconciliation, security & agent tests
```
