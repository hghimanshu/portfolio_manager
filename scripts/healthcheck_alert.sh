#!/usr/bin/env bash
# Lightweight 5-minute cron healthcheck: alerts Telegram if API/Postgres/Redis is unhealthy.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/../.env"
if [[ -f "${ENV_FILE}" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
fi

HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/health}"
RESPONSE="$(curl -fsS --max-time 5 "${HEALTH_URL}" 2>/dev/null || echo '{"status":"down"}')"

if echo "${RESPONSE}" | grep -q '"status":"ok"'; then
  exit 0
fi

# Send urgent Telegram failure notification to allowlisted user(s)
if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_ALLOWED_USER_IDS:-}" ]]; then
  IFS=',' read -ra USER_IDS <<< "${TELEGRAM_ALLOWED_USER_IDS}"
  for uid in "${USER_IDS[@]}"; do
    uid_clean="$(echo "${uid}" | tr -d ' ')"
    [[ -z "${uid_clean}" ]] && continue
    curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
      -d "chat_id=${uid_clean}" \
      --data-urlencode "text=🚨 Investment OS Cloud Healthcheck FAILED on $(hostname): ${RESPONSE}" >/dev/null || true
  done
fi
exit 1
