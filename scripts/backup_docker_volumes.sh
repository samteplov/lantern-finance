#!/usr/bin/env bash
# Backs up the named volumes that don't have their own backup mechanism
# (Postgres is handled separately via backup_db.sh + pg_dump, deliberately
# NOT tarred - see Phase 7 of SECURITY_ROBUSTNESS_PLAN.md for why).
#
# Run this after `docker compose down`, so nothing is mid-write.
#
# Usage: bash scripts/backup_docker_volumes.sh
set -euo pipefail
# caddy_data holds the internal CA's private key: readable by this user only.
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

VOLUMES=(caddy_data caddy_config uptime_kuma_data)

TIMESTAMP="$(date +%F_%H%M%S)"
OUT_DIR="${REPO_DIR}/backups/docker_volumes/${TIMESTAMP}"
mkdir -p "${OUT_DIR}"

for vol in "${VOLUMES[@]}"; do
  real_name="$(docker volume ls -q --filter "label=com.docker.compose.volume=${vol}")"

  if [[ -z "${real_name}" ]]; then
    echo "ERROR: no volume found with label com.docker.compose.volume=${vol}" >&2
    exit 1
  fi
  if [[ "$(wc -l <<< "${real_name}")" -gt 1 ]]; then
    echo "ERROR: multiple volumes matched label com.docker.compose.volume=${vol}:" >&2
    echo "${real_name}" >&2
    exit 1
  fi

  echo "Backing up volume '${vol}' (${real_name}) -> ${OUT_DIR}/${vol}.tar"
  docker run --rm \
    -v "${real_name}:/from:ro" \
    -v "${OUT_DIR}:/to" \
    alpine sh -c "umask 077 && cd /from && tar cf /to/${vol}.tar . && chown $(id -u):$(id -g) /to/${vol}.tar"
done

echo
echo "Done. Backup directory: ${OUT_DIR}"
echo "Restore later with: bash scripts/restore_docker_volumes.sh ${TIMESTAMP}"
