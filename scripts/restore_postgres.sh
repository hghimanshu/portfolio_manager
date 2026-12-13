#!/usr/bin/env bash
# Restore an encrypted PostgreSQL backup created by scripts/backup_postgres.sh.
# Requires --confirm flag to prevent accidental overwrites.
set -euo pipefail

if [[ $# -lt 2 || "$2" != "--confirm" ]]; then
  echo "Usage: $0 <path/to/backup.dump.age> --confirm"
  echo "Requires AGE_IDENTITY_FILE env var pointing to your age private key."
  exit 1
fi

DUMP_AGE="$1"
: "${AGE_IDENTITY_FILE:?Set AGE_IDENTITY_FILE to your age private key path}"
: "${PG_CONTAINER:=investment_os-postgres-1}"
: "${POSTGRES_USER:=investment_os}"
: "${POSTGRES_DB:=investment_os}"

if [[ ! -f "${DUMP_AGE}" ]]; then
  echo "Backup file not found: ${DUMP_AGE}"
  exit 1
fi

echo "Restoring ${DUMP_AGE} into ${PG_CONTAINER}/${POSTGRES_DB}..."
age -d -i "${AGE_IDENTITY_FILE}" "${DUMP_AGE}" \
  | docker exec -i "${PG_CONTAINER}" pg_restore -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --clean --if-exists

echo "Restore completed successfully."
