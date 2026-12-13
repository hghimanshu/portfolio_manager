#!/usr/bin/env bash
# Daily PostgreSQL backup script for Phase 8 production VPS deployment.
# Encrypts dump using `age` (recommended) before uploading off-server (e.g. Cloudflare R2).
set -euo pipefail

: "${BACKUP_DIR:=/var/backups/investment_os}"
: "${PG_CONTAINER:=investment_os-postgres-1}"
: "${POSTGRES_USER:=investment_os}"
: "${POSTGRES_DB:=investment_os}"
: "${AGE_RECIPIENT:?Set AGE_RECIPIENT (public key) to encrypt backups}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DUMP_FILE="${BACKUP_DIR}/investment_os_${TIMESTAMP}.dump.age"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

docker exec "${PG_CONTAINER}" pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc \
  | age -r "${AGE_RECIPIENT}" -o "${DUMP_FILE}"

chmod 600 "${DUMP_FILE}"
echo "Backup created: ${DUMP_FILE}"
