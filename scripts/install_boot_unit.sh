#!/usr/bin/env bash
# Installs a systemd unit that runs `docker compose up -d` after a reboot.
#
# Why this is needed: `restart: unless-stopped` on individual containers and
# `depends_on` in docker-compose.yml only cooperate when the stack is brought
# up via `docker compose up`. On a host reboot, the Docker daemon relaunches
# each container directly as it starts up (because of their restart policy),
# bypassing `depends_on` entirely - so `app`/`worker` can come up before `db`
# is ready. This unit re-runs `docker compose up -d` once Docker itself is
# up, which reconciles ordering via `depends_on` for anything not already
# correctly running.
#
# Usage: sudo bash scripts/install_boot_unit.sh
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Must be run as root (sudo bash scripts/install_boot_unit.sh)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

DOCKER_BIN="$(command -v docker || true)"
if [[ -z "${DOCKER_BIN}" ]]; then
  echo "ERROR: docker not found on PATH." >&2
  exit 1
fi

# Docker installed via snap registers its daemon as snap.docker.dockerd.service,
# not the standard docker.service a docker-ce install provides. Detect whichever
# actually exists, so this works with either install and keeps working after a
# move from snap to docker-ce without being re-run.
if systemctl list-unit-files --no-legend 'docker.service' 2>/dev/null | grep -q .; then
  DOCKER_UNIT="docker.service"
elif systemctl list-unit-files --no-legend 'snap.docker.dockerd.service' 2>/dev/null | grep -q .; then
  DOCKER_UNIT="snap.docker.dockerd.service"
else
  echo "WARNING: could not find docker.service or snap.docker.dockerd.service;" >&2
  echo "defaulting to docker.service - verify this is correct for your install." >&2
  DOCKER_UNIT="docker.service"
fi
echo "Using Docker unit: ${DOCKER_UNIT}"

UNIT_PATH="/etc/systemd/system/finance-tracker.service"

cat > "${UNIT_PATH}" <<EOF
[Unit]
Description=Lantern (docker compose stack)
Requires=${DOCKER_UNIT}
After=${DOCKER_UNIT} network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=${REPO_DIR}
ExecStart=${DOCKER_BIN} compose up -d
TimeoutStartSec=0
# After=docker.service (or the snap equivalent) only guarantees the Docker
# API socket is up - it says nothing about whether the daemon has finished
# its own background restart of previously-running containers (from their
# restart: unless-stopped policy). That restart races with the ExecStart
# above and can fail it once with "Conflict: name already in use". Retry
# instead of giving up, since the retry will find those containers already
# running and just reconcile cleanly.
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "Wrote ${UNIT_PATH}:"
echo "---"
cat "${UNIT_PATH}"
echo "---"

systemctl daemon-reload
systemctl enable finance-tracker.service

echo
echo "Installed and enabled finance-tracker.service."
echo "It will run 'docker compose up -d' in ${REPO_DIR} on every boot, after docker.service is up."
echo
echo "Verify with:"
echo "  systemctl status finance-tracker.service"
echo "  systemctl is-enabled finance-tracker.service"
echo
echo "Note: this only controls startup ordering. Per-container 'restart: unless-stopped' in"
echo "docker-compose.yml still handles mid-session crash recovery independently."
