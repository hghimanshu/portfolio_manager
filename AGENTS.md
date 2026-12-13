# AGENTS.md — Permanent Project Rules for Investment OS

This file defines non-negotiable engineering, security, data-integrity, and architectural rules for **Investment OS**. All AI coding agents (Claude Code, Antigravity) and human contributors MUST obey these rules across every phase.

---

## 1. Non-Negotiable Trading & Permission Policy

Investment OS is a **decision-support and research system only**. The user executes every trade manually.

**NEVER implement, enable, or stub:**
- Stock purchases, sales, or order placement.
- Brokerage API integrations for order execution or account modification.
- Money transfers, fund withdrawals, or LRS remittance execution.
- Storage of brokerage login passwords, PINs, TOTP seeds, or session cookies.
- Automated authentication or scraping of private/unofficial brokerage APIs (including unofficial INDmoney APIs).
- Any capability that pretends a recommendation was executed.

No agent may have trading permissions.

---

## 2. Data Integrity & Epistemic Honesty

- **Never fabricate** quantities, prices, timestamps, transaction dates, tax lots, returns, XIRR, or corporate events.
- **Never infer open holdings** solely from historical buy transactions in an export. Historical transactions ≠ live holdings snapshot.
- **Flag discrepancies explicitly** — never silently round or reconcile mismatches (e.g., the known `$0.03` commission discrepancy in `4559536_ALL_2027_v13(1).xlsx` must be surfaced for user review).
- **Label incomplete calculations** as `unavailable` or `provisional` with the exact missing data listed.
- **Track provenance** on every external or derived record: source name/URL, retrieval timestamp, and epistemic category (`verified_fact`, `user_provided`, `agent_assumption`, `analyst_opinion`, `unverified`).
- **Preserve raw imports**: original uploaded CSV/XLSX files must be stored immutably with SHA-256 hash and import timestamp.

---

## 3. Phase 1 Scope Boundaries

- **In-scope universe (Phase 1)**: US-listed individual company shares only. Initial universe from supplied export: `AAPL`, `AMZN`, `GOOG`, `GRAB`, `GSAT`, `MSFT`, `NVDA`.
- **Explicitly excluded from stock recommendations in Phase 1**:
  - `TQQQ` (leveraged ETF)
  - `SGOL` (gold ETF)
  - `USD` entries (currency transactions, not stock holdings)
  - Penny stocks, promotional schemes, and unsupported hype.
- Future asset classes (ETFs, gold/silver, Indian equities, Indian mutual funds) may be supported in schema enums/tables but must remain **disabled/out-of-scope** until Phase 9 is explicitly approved by the user.

---

## 4. India–US Tax Rules Policy

- **Never hardcode** tax rates, thresholds, exemptions, surcharge/cess, or holding periods as permanent constants in application logic.
- All tax rules must live in the **versioned `tax_rules` database table** with: rule name, jurisdiction, applicable financial year (FY) / assessment year (AY), tax regime (`new` / `old`), effective date, official source URL, last verification date, confidence level, and unresolved questions.
- Every tax calculation must state the **applicable FY, tax regime, assumptions, and INR conversion basis (e.g. SBI TTBR)**.
- When law is ambiguous or unverified, flag it and recommend Chartered Accountant (CA) review.
- Never recommend tax evasion, concealment, or aggressive avoidance schemes.

---

## 5. Deterministic vs. LLM Boundary

- **Use deterministic Python** (Decimal arithmetic, never float for money) for: portfolio calculations, cost basis, tax-lot matching, XIRR/TWR, reconciliation, alert thresholds, schema validation, and duplicate detection.
- **Use LLMs** for: research synthesis, news/filing interpretation, company qualitative analysis, behavioural review, recommendation narrative, and orchestrator synthesis.
- **Keep LLM providers replaceable** behind a clean adapter interface. Do not waste tokens on continuous polling; use scheduled jobs, event triggers, and caching.

---

## 6. Security & Operational Safety

- **Telegram allowlist**: Reject/ignore all Telegram messages and callbacks from user IDs not in `TELEGRAM_ALLOWED_USER_IDS`.
- **No secrets in code**: All API keys, tokens, DB credentials, and encryption keys come from environment variables / secret stores.
- **Global pause & per-agent pause**: `/pause_all` must halt scheduled research and outbound notifications immediately without deleting data.
- **Idempotency & auditability**: Prevent duplicate job runs and duplicate alerts; log every agent execution, state transition, and recommendation with an evidence trail.
- **Cloud independence**: Always-on cloud services must never depend on the user's local MacBook being powered on.

---

## 7. Development & Verification Discipline

- Never weaken security controls or silently drop requirements to make tests pass.
- Never invent API credentials or mark an integration as working without running tests against it (or clearly stating mocked vs live test scope).
- Update `CHANGELOG.md` and relevant `*.md` docs whenever architecture, schema, or requirements change.
- Every phase must pass its defined unit, integration, and security tests before being marked complete.
