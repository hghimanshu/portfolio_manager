# Security & Operational Safety — Investment OS

## 1. Zero-Trading & Zero-Brokerage-Access Guarantee

- **Hard Architectural Boundary:** There is no brokerage client, no order-signing module, and no credential vault for brokerage logins.
- **No Unofficial Scraping:** No Playwright/Selenium/private-API scraping of INDmoney or any brokerage portal. Portfolio data enters solely via user-uploaded `.xlsx`/`.csv` files.
- **CI/Test Enforcement:** Automated security tests assert that no trading/order-execution endpoints or brokerage password fields exist in the codebase or schema.

---

## 2. Authentication & Access Control

- **Telegram Allowlist (`TELEGRAM_ALLOWED_USER_IDS`):**
  - Every incoming update (`message`, `callback_query`, `document`) checks `update.effective_user.id`.
  - If `TELEGRAM_ALLOWED_USER_IDS` is empty on startup, the bot refuses to start (fail-closed).
  - Unauthorized attempts are silently ignored (or receive no data) and logged to `audit_logs` with `actor="unauthorized:<id>"`.
- **FastAPI Internal Endpoints:**
  - Bound to `127.0.0.1` / Docker internal network only, or protected by `API_ADMIN_TOKEN` (Bearer token) if exposed behind TLS reverse proxy.

---

## 3. Secrets & Data Encryption

- **Environment Variables:** All secrets (`TELEGRAM_BOT_TOKEN`, `DATABASE_URL`, `REDIS_URL`, `FIELD_ENCRYPTION_KEY`, LLM & market API keys) live in `.env` (gitignored) or cloud secret manager.
- **Field-Level Encryption:** Sensitive `investor_profile` fields (e.g., exact salary, PAN/LRS notes if ever added) are encrypted at rest using `cryptography.fernet.Fernet` with `FIELD_ENCRYPTION_KEY` before writing to PostgreSQL.
- **Raw Import Files:** Stored outside public web roots (`data/imports/archive/`) with SHA-256 checksums and `0600` file permissions.

---

## 4. Operational Safety & Resilience

- **Global Pause (`/pause_all`) & Per-Agent Pause:**
  - Stored persistently in PostgreSQL `system_state` AND mirrored in Redis for fast reads.
  - When paused: Celery Beat still ticks or tasks dequeue, immediately check `is_paused()`, log `skipped_paused`, and exit cleanly. Zero scheduled research or outbound alerts are sent. Data is untouched.
  - `/resume_all` restores normal scheduling.
- **Duplicate-Job Protection:**
  - Celery tasks acquire a Redis distributed lock (`lock:agent:<agent_id>`) with TTL so overlapping schedules never run concurrently.
- **Rate Limits & Retries:**
  - Provider adapters use token-bucket rate limiting in Redis.
  - Exponential backoff (`retry_backoff=True`, `max_retries=3`) on transient HTTP 429/5xx errors.
  - Critical worker failures trigger an admin Telegram notification (bypassing normal alert dedup, with its own 1h cooldown).
- **Backups & Recovery:**
  - Daily automated `pg_dump` compressed + GPG/age-encrypted to off-server object storage (e.g., Cloudflare R2 / Backblaze B2 / S3), retained 30 days.
  - Tested restore procedure documented in [DEPLOYMENT_GUIDE.md](./DEPLOYMENT_GUIDE.md).
