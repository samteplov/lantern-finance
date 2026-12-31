#!/usr/bin/env bash
set -euo pipefail
# The dumps hold the whole database: readable by this user only.
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

BACKUP_BASE_DIR="${BACKUP_BASE_DIR:-${REPO_DIR}/backups/postgres}"
DAILY_DIR="${BACKUP_BASE_DIR}/daily"
WEEKLY_DIR="${BACKUP_BASE_DIR}/weekly"

DAILY_KEEP="${DAILY_KEEP:-7}"
WEEKLY_KEEP="${WEEKLY_KEEP:-4}"
WEEKLY_BACKUP_DAY="${WEEKLY_BACKUP_DAY:-7}" # 1=Mon ... 7=Sun
# A real dump is megabytes; anything under this is treated as a failed dump.
MIN_BACKUP_BYTES="${MIN_BACKUP_BYTES:-1024}"

mkdir -p "${DAILY_DIR}" "${WEEKLY_DIR}"
# Dumps made before the umask above were readable by every local user.
# Best effort: a file owned by someone else (say, from a one-off sudo run) must
# not stop tonight's dump.
chmod -R go-rwx "${BACKUP_BASE_DIR}" 2>/dev/null \
  || echo "warning: couldn't make every file in ${BACKUP_BASE_DIR} private" >&2

cd "${REPO_DIR}"

# `docker compose ps db --status running` can exit 0 when nothing matches, so
# check the list of running services instead.
running_services="$(docker compose ps --status running --services 2>/dev/null || true)"
if ! grep -qx db <<< "${running_services}"; then
  echo "ERROR: db container is not running."
  exit 1
fi

timestamp="$(date +%F_%H%M%S)"
daily_file="${DAILY_DIR}/finance_tracker_${timestamp}.sql.gz"
# Dump to a temporary name first. It doesn't match *.sql.gz, so pruning never
# counts it, and the trap removes it if any step below fails or is interrupted.
# Only a dump that passes every check is renamed into place, so a failed run
# can never push good backups out of the retention window.
tmp_file="${daily_file}.partial"
trap 'rm -f "${tmp_file}"' EXIT

echo "Creating daily backup: ${daily_file}"
if ! docker compose exec -T db sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | gzip -9 > "${tmp_file}"; then
  echo "ERROR: pg_dump failed; keeping existing backups untouched."
  exit 1
fi

if ! gzip -t "${tmp_file}" 2>/dev/null; then
  echo "ERROR: backup is not valid gzip; keeping existing backups untouched."
  exit 1
fi
size_bytes="$(wc -c < "${tmp_file}" | tr -d ' ')"
if [[ "${size_bytes}" -lt "${MIN_BACKUP_BYTES}" ]]; then
  echo "ERROR: backup is only ${size_bytes} bytes (minimum ${MIN_BACKUP_BYTES}); keeping existing backups untouched."
  exit 1
fi
# pg_dump writes this comment when it finishes. Newer versions add a
# "\unrestrict <token>" line after it, so search the tail, not the last line.
# Capture the tail first: piping into `grep -q` could SIGPIPE under pipefail.
dump_tail="$(gzip -dc "${tmp_file}" | tail -n 5)"
if ! grep -q 'PostgreSQL database dump complete' <<< "${dump_tail}"; then
  echo "ERROR: backup has no pg_dump completion marker (incomplete dump); keeping existing backups untouched."
  exit 1
fi
mv -f "${tmp_file}" "${daily_file}"
echo "Verified backup (${size_bytes} bytes)."

# Leftovers from a run killed with SIGKILL (the trap can't run then).
find "${DAILY_DIR}" -name '*.partial' -mmin +60 -delete

echo "Pruning daily backups (keep ${DAILY_KEEP})"
# `|| true`: with no matching files, ls fails and pipefail would abort the run.
{ ls -1dt "${DAILY_DIR}"/*.sql.gz 2>/dev/null || true; } | tail -n "+$((DAILY_KEEP + 1))" | xargs -r rm -f

day_of_week="$(date +%u)"
if [[ "${day_of_week}" == "${WEEKLY_BACKUP_DAY}" ]]; then
  week_tag="$(date +%G-W%V)"
  weekly_file="${WEEKLY_DIR}/finance_tracker_${week_tag}.sql.gz"
  echo "Creating weekly backup: ${weekly_file}"
  cp -f "${daily_file}" "${weekly_file}"
fi

echo "Pruning weekly backups (keep ${WEEKLY_KEEP})"
# `|| true`: with no matching files, ls fails and pipefail would abort the run.
{ ls -1dt "${WEEKLY_DIR}"/*.sql.gz 2>/dev/null || true; } | tail -n "+$((WEEKLY_KEEP + 1))" | xargs -r rm -f

echo "Backup completed successfully."
