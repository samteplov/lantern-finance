#!/usr/bin/env bash
# Restore the newest database backup into a throwaway Postgres and check it
# (ROADMAP ENG-6). A backup that was never restored isn't known to be good.
#
#   scripts/verify_backup.sh [dump.sql.gz]
#
# Without an argument it checks the newest file in backups/postgres/daily.
# The container has no network and is always removed, pass or fail. Checks:
#   - the dump restores with no errors (psql ON_ERROR_STOP);
#   - alembic_version holds a revision;
#   - each table in REQUIRE_ROWS (default: accounts transactions) has rows;
#   - the dump hasn't grown more than GROWTH_WARN_PCT (default 50) percent
#     since the last check, or past MAX_DUMP_MB (default 500): a warning only,
#     with the size of the receipt PDFs stored in the database.
# Exits non-zero when a check fails. scripts/install_db_backup_cron.sh runs it
# weekly; output goes to logs/backup_verify.log.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_BASE_DIR="${BACKUP_BASE_DIR:-${REPO_DIR}/backups/postgres}"
STATE_DIR="${STATE_DIR:-${REPO_DIR}/logs}"
SIZE_FILE="${STATE_DIR}/backup_verify_last_size"
POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:16-alpine}"
REQUIRE_ROWS="${REQUIRE_ROWS:-accounts transactions}"
GROWTH_WARN_PCT="${GROWTH_WARN_PCT:-50}"
MAX_DUMP_MB="${MAX_DUMP_MB:-500}"
READY_TIMEOUT="${READY_TIMEOUT:-60}"

dump="${1:-}"
if [[ -z "${dump}" ]]; then
  dump="$({ ls -1t "${BACKUP_BASE_DIR}"/daily/*.sql.gz 2>/dev/null || true; } | head -n 1)"
fi
if [[ -z "${dump}" || ! -f "${dump}" ]]; then
  echo "ERROR: no backup to verify (looked in ${BACKUP_BASE_DIR}/daily)."
  exit 1
fi
if ! gzip -t "${dump}" 2>/dev/null; then
  echo "ERROR: ${dump} is not valid gzip."
  exit 1
fi
echo "Verifying ${dump}"

container="ft-verify-$$-$(date +%s)"
trap 'docker rm -f "${container}" >/dev/null 2>&1 || true' EXIT

docker run -d --rm --name "${container}" --network none \
  -e POSTGRES_PASSWORD=verify -e POSTGRES_DB=verify "${POSTGRES_IMAGE}" >/dev/null

# The image runs a temporary server while it initialises, and pg_isready says
# yes to that one too: wait for the init to finish, then for the real server.
ready=0
for _ in $(seq 1 "${READY_TIMEOUT}"); do
  # Capture first: `docker logs | grep -q` can SIGPIPE docker under pipefail.
  init_log="$(docker logs "${container}" 2>&1 || true)"
  if grep -q 'PostgreSQL init process complete' <<< "${init_log}" \
     && docker exec "${container}" pg_isready -U postgres -d verify >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" != 1 ]]; then
  echo "ERROR: throwaway Postgres didn't start within ${READY_TIMEOUT}s."
  exit 1
fi

psql_q() {
  docker exec -i "${container}" psql -U postgres -d verify -v ON_ERROR_STOP=1 -At -c "$1"
}

# The dump assigns its objects to the production role; create it so the
# restore can run with ON_ERROR_STOP (any other error fails the check).
owner="$(gzip -dc "${dump}" | grep -m1 -oE 'OWNER TO [^;]+' | awk '{print $3}' | tr -d '"' || true)"
if [[ -n "${owner}" && "${owner}" != postgres ]]; then
  psql_q "CREATE ROLE \"${owner}\"" >/dev/null
fi

if ! gzip -dc "${dump}" | docker exec -i "${container}" psql -U postgres -d verify -v ON_ERROR_STOP=1 -q >/dev/null; then
  echo "ERROR: the dump did not restore cleanly."
  exit 1
fi

revision="$(psql_q "SELECT version_num FROM alembic_version" 2>/dev/null || true)"
if [[ -z "${revision}" ]]; then
  echo "ERROR: alembic_version is missing or empty."
  exit 1
fi
echo "Migration revision: ${revision}"

failed=0
for table in ${REQUIRE_ROWS}; do
  count="$(psql_q "SELECT count(*) FROM \"${table}\"" 2>/dev/null || echo "")"
  if [[ -z "${count}" ]]; then
    echo "ERROR: table ${table} is missing."
    failed=1
  elif [[ "${count}" -eq 0 ]]; then
    echo "ERROR: table ${table} has no rows."
    failed=1
  else
    echo "${table}: ${count} rows"
  fi
done
for table in balance_snapshots net_worth_history categories; do
  count="$(psql_q "SELECT count(*) FROM \"${table}\"" 2>/dev/null || echo "?")"
  echo "${table}: ${count} rows"
done
[[ "${failed}" == 0 ]] || exit 1

size_bytes="$(wc -c < "${dump}" | tr -d ' ')"
receipts="$(psql_q "SELECT pg_size_pretty(coalesce(sum(length(content)), 0)::bigint) FROM property_receipts" 2>/dev/null || echo "?")"
echo "Dump size: $((size_bytes / 1024)) KiB compressed; receipt PDFs in the database: ${receipts}"
mkdir -p "${STATE_DIR}"
if [[ -f "${SIZE_FILE}" ]]; then
  previous="$(tr -dc '0-9' < "${SIZE_FILE}")"
  if [[ -n "${previous}" && "${previous}" -gt 0 ]]; then
    limit=$(( previous * (100 + GROWTH_WARN_PCT) / 100 ))
    if [[ "${size_bytes}" -gt "${limit}" ]]; then
      echo "WARNING: the dump grew from ${previous} to ${size_bytes} bytes since the last check (more than ${GROWTH_WARN_PCT}%)."
    fi
  fi
fi
if [[ "${size_bytes}" -gt $(( MAX_DUMP_MB * 1024 * 1024 )) ]]; then
  echo "WARNING: the dump is over ${MAX_DUMP_MB} MB."
fi
echo "${size_bytes}" > "${SIZE_FILE}"

echo "Backup verified."
