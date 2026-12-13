#!/usr/bin/env bash
set -euo pipefail

# Cargar variables desde .env si existe
if [ -f ".env" ]; then
    set -a
    source .env
    set +a
fi

DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_USER="${DB_USER:-root}"
DB_NAME="${DB_NAME:-farmacia_mx}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.sql.gz"

mkdir -p "${BACKUP_DIR}"

# Usa MYSQL_PWD para evitar exponer la contrasena en la lista de procesos
MYSQL_PWD="${DB_PASSWORD:-}" mysqldump \
    --host="${DB_HOST}" \
    --port="${DB_PORT}" \
    --user="${DB_USER}" \
    --single-transaction \
    --routines \
    --triggers \
    "${DB_NAME}" | gzip > "${OUT_FILE}"

echo "Respaldo generado correctamente: ${OUT_FILE}"
