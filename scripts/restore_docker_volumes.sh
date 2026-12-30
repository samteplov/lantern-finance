#!/usr/bin/env bash
# Restores volumes backed up by backup_docker_volumes.sh.
#
# Must run AFTER `docker compose up --no-start` (so the target volumes
# already exist, empty) and BEFORE `caddy`/`uptime-kuma` are started for the
# first time - otherwise those containers will initialize fresh state (a new
# CA, a new empty DB) instead of finding the restored data.
#
# Usage: bash scripts/restore_docker_volumes.sh <timestamp>
#   <timestamp> is a directory name under backups/docker_volumes/, e.g.
#   the one backup_docker_volumes.sh printed (2026-09-06_120000), or an
#   absolute path to a backup directory.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: bash scripts/restore_docker_volumes.sh <timestamp-or-path>" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "$1" == /* ]]; then
  IN_DIR="$1"
else
  IN_DIR="${REPO_DIR}/backups/docker_volumes/$1"
fi

if [[ ! -d "${IN_DIR}" ]]; then
  echo "ERROR: backup directory not found: ${IN_DIR}" >&2
  exit 1
fi

VOLUMES=(caddy_data caddy_config uptime_kuma_data)

for vol in "${VOLUMES[@]}"; do
  tar_file="${IN_DIR}/${vol}.tar"
  if [[ ! -f "${tar_file}" ]]; then
    echo "ERROR: expected backup file not found: ${tar_file}" >&2
    exit 1
  fi

  real_name="$(docker volume ls -q --filter "label=com.docker.compose.volume=${vol}")"

  if [[ -z "${real_name}" ]]; then
    echo "ERROR: no volume found with label com.docker.compose.volume=${vol}." >&2
    echo "Run 'docker compose up --no-start' first to create it." >&2
    exit 1
  fi
  if [[ "$(wc -l <<< "${real_name}")" -gt 1 ]]; then
    echo "ERROR: multiple volumes matched label com.docker.compose.volume=${vol}:" >&2
    echo "${real_name}" >&2
    exit 1
  fi

  echo "Restoring ${tar_file} -> volume '${vol}' (${real_name})"
  docker run --rm \
    -v "${real_name}:/to" \
    -v "${IN_DIR}:/from:ro" \
    alpine sh -c "cd /to && tar xf /from/${vol}.tar"
done

echo
echo "Done. Restored: ${VOLUMES[*]}"
