#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_SCRIPT="${REPO_DIR}/scripts/backup_db.sh"
LOG_DIR="${REPO_DIR}/logs"
LOG_FILE="${LOG_DIR}/db_backup.log"

CRON_SCHEDULE="${CRON_SCHEDULE:-15 2 * * *}"
CRON_MARKER="# finance-tracker-db-backup"
CRON_LINE="${CRON_SCHEDULE} /bin/bash ${BACKUP_SCRIPT} >> ${LOG_FILE} 2>&1 ${CRON_MARKER}"
# ENG-6: weekly restore check of the newest dump, after Sunday's backup.
VERIFY_SCRIPT="${REPO_DIR}/scripts/verify_backup.sh"
VERIFY_SCHEDULE="${VERIFY_SCHEDULE:-45 3 * * 0}"
VERIFY_MARKER="# finance-tracker-backup-verify"
VERIFY_LINE="${VERIFY_SCHEDULE} /bin/bash ${VERIFY_SCRIPT} >> ${LOG_DIR}/backup_verify.log 2>&1 ${VERIFY_MARKER}"

mkdir -p "${LOG_DIR}"

existing_cron="$(crontab -l 2>/dev/null || true)"
filtered_cron="$(printf '%s\n' "${existing_cron}" | sed '/finance-tracker-db-backup/d;/scripts\/backup_db.sh/d;/finance-tracker-backup-verify/d;/scripts\/verify_backup.sh/d')"
new_cron="$(printf '%s\n%s\n%s\n' "${filtered_cron}" "${CRON_LINE}" "${VERIFY_LINE}")"

printf '%s\n' "${new_cron}" | crontab -

echo "Installed cron jobs:"
echo "${CRON_LINE}"
echo "${VERIFY_LINE}"
echo
echo "You can verify with:"
echo "crontab -l"
