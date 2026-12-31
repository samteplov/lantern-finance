#!/usr/bin/env bash
# Deploy a release (a vX.Y.Z git tag) on the production server.
#
# Runs the deploy sequence (docs/operations.md) one step at a time. Each step prints its
# command and PASSED or FAILED, and the first failure stops the script with a
# note on what state the server is in and what to do next. Every step can be
# repeated, so after fixing the cause you can run the script again.
#
# The code is baked into one image per version (ENG-12): finance-tracker:<git
# describe>, shared by migrate, app and worker. The site keeps running while
# it builds; it is down only from "Stop app and worker" to "Start services".
# finance-tracker:current marks the deployed version (Compose and the boot
# unit start it), and the newest DEPLOY_KEEP_IMAGES versions are kept for a
# rollback (docs/operations.md "Rollback").
#
# Usage (from anywhere; it works in the repo it lives in):
#   scripts/deploy.sh                # deploy the newest release tag; asks first
#   scripts/deploy.sh v0.2.1         # deploy that tag
#   scripts/deploy.sh --branch main  # deploy the tip of a branch instead (the old way)
#   scripts/deploy.sh --yes          # no question (still stops on any failure)
#   scripts/deploy.sh --dry-run      # print the steps and commands, run nothing
#
# A tag is checked out detached (git checkout --detach vX.Y.Z). A tag older
# than what's checked out is refused: going back is a rollback, which needs a
# database downgrade first (docs/operations.md "Rollback").
#
# Settings (environment variables):
#   DEPLOY_BRANCH           deploy this branch's tip, like --branch (default: unset, deploy tags)
#   DEPLOY_MIN_FREE_GB      free space needed on / to build (default: 5)
#   DEPLOY_SETTLE_SECONDS   wait before checking services stay up (default: 15)
#   DEPLOY_KEEP_IMAGES      versions of the image to keep (default: 3)
#
# A copy of the output is written to logs/deploy_<timestamp>.log.

set -euo pipefail

# Everything is inside main(), which bash reads in full before running, so the
# `git pull` step can safely replace this file while it runs.
main() {
  local script_dir repo_dir
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  repo_dir="$(cd "${script_dir}/.." && pwd)"
  cd "${repo_dir}"

  BRANCH="${DEPLOY_BRANCH:-}"   # empty: deploy a release tag
  TAG=""                         # the tag asked for; empty: the newest
  MIN_FREE_GB="${DEPLOY_MIN_FREE_GB:-5}"
  SETTLE_SECONDS="${DEPLOY_SETTLE_SECONDS:-15}"
  KEEP_IMAGES="${DEPLOY_KEEP_IMAGES:-3}"
  IMAGE="finance-tracker"
  SERVICES=(db redis app worker caddy docker-socket-proxy uptime-kuma dozzle)
  TIMESTAMP="$(date +%F_%H%M%S)"
  BACKUP_FILE="backups/predeploy_${TIMESTAMP}.sql"
  ASSUME_YES=0
  DRY_RUN=0

  while [ $# -gt 0 ]; do
    case "$1" in
      -y|--yes) ASSUME_YES=1 ;;
      -n|--dry-run) DRY_RUN=1 ;;
      -b|--branch)
        [ $# -ge 2 ] && [ -n "$2" ] || { echo "--branch needs a branch name" >&2; return 2; }
        BRANCH="$2"; shift ;;
      -h|--help) sed -n '2,33p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; return 0 ;;
      v[0-9]*) TAG="$1" ;;
      *) echo "Unknown option: $1 (try --help)" >&2; return 2 ;;
    esac
    shift
  done
  if [ -n "${TAG}" ] && [ -n "${BRANCH}" ]; then
    echo "Give a tag or a branch (--branch or DEPLOY_BRANCH=${BRANCH}), not both." >&2; return 2
  fi
  TARGET="${TAG}"    # the tag to deploy, resolved in "Check for new commits"

  if [ "${DRY_RUN}" -eq 0 ]; then
    mkdir -p logs
    LOG_FILE="logs/deploy_${TIMESTAMP}.log"
    exec > >(tee -a "${LOG_FILE}") 2>&1
  fi

  if [ -t 1 ]; then
    GREEN=$'\033[32m'; RED=$'\033[31m'; BOLD=$'\033[1m'; DIM=$'\033[2m'; RESET=$'\033[0m'
  else
    GREEN=""; RED=""; BOLD=""; DIM=""; RESET=""
  fi

  TOTAL_STEPS=13
  STEP=0
  STOPPED_APP=0      # app/worker stopped: the site is down until "Start services"
  MIGRATED=0         # the database may be at a newer revision
  SWITCHED=0         # finance-tracker:current points at the new version
  STARTED=0
  PREV_REVISION=""   # the database revision before migrating
  OLD_COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  VERSION=""         # the new image's tag, set after the pull
  # The build running now, if it came from this script (empty before ENG-12).
  PREV_VERSION=""
  [ "${DRY_RUN}" -eq 0 ] && PREV_VERSION="$(current_build)"
  PREV_TAG=""        # a tag for the image that was current, for rollback

  echo "${BOLD}Lantern deploy${RESET} - $(date '+%F %T') - ${repo_dir}"
  [ "${DRY_RUN}" -eq 1 ] && echo "${BOLD}Dry run: nothing will be run.${RESET}"
  [ -n "${LOG_FILE:-}" ] && echo "Log: ${LOG_FILE}"

  local what="tag ${TAG:-<newest vX.Y.Z>}"
  [ -n "${BRANCH}" ] && what="branch ${BRANCH}"
  echo "Deploying: ${what}"

  run_step "Pre-flight checks" \
    "${BRANCH:+branch is ${BRANCH}; }no uncommitted changes; db running; secrets/dozzle/users.yml exists; >= ${MIN_FREE_GB} GB free on /" \
    preflight

  if [ -n "${BRANCH}" ]; then
    run_step "Check for new commits" \
      "git fetch origin ${BRANCH} && git fetch --tags origin && git log --oneline HEAD..origin/${BRANCH}" \
      check_incoming
  else
    run_step "Check for new commits" \
      "git fetch --tags origin && git log --oneline HEAD..${TAG:-<newest vX.Y.Z tag>}" \
      check_incoming_tag
  fi

  confirm

  run_step "Stop app and worker if they run code from the host (first deploy after ENG-12 only)" \
    "docker compose stop -t 120 app worker   # only when the running app container mounts ./app" \
    stop_if_host_code

  if [ -n "${BRANCH}" ]; then
    run_step "Pull the new code" \
      "git pull --ff-only origin ${BRANCH}" \
      pull_code
  else
    run_step "Check out the release" \
      "git checkout --detach ${TARGET:-<newest vX.Y.Z tag>}" \
      checkout_tag
  fi

  run_step "Back up the database" \
    "docker compose exec -T db sh -c 'pg_dump -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\"' > ${BACKUP_FILE}" \
    backup_db

  run_step "Build the new image (the site is still up)" \
    "APP_VERSION=\$(git describe --tags --always) docker compose build migrate" \
    build_image

  run_step "Stop app and worker (the site is down until step 10)" \
    "docker compose stop -t 120 app worker" \
    stop_app

  run_step "Run database migrations with the new image" \
    "APP_VERSION=<new> docker compose run --rm migrate alembic current && ... alembic upgrade head" \
    migrate_db

  run_step "Make the new image current" \
    "docker tag ${IMAGE}:<new> ${IMAGE}:current" \
    switch_current

  run_step "Start services" \
    "docker compose up -d ${SERVICES[*]}" \
    start_services

  run_step "Check services are running" \
    "sleep ${SETTLE_SECONDS}; docker compose ps --status running --services" \
    check_services

  run_step "Check the database and the running build" \
    "docker compose run --rm app alembic current; docker compose exec -T app printenv APP_BUILD" \
    check_migration

  run_step "Remove old images (keep the newest ${KEEP_IMAGES} versions)" \
    "docker images ${IMAGE}; docker rmi ${IMAGE}:<older versions>" \
    prune_images

  echo
  if [ "${DRY_RUN}" -eq 1 ]; then
    echo "${BOLD}Dry run finished.${RESET}"
  else
    echo "${GREEN}${BOLD}Deploy finished: all ${TOTAL_STEPS} steps passed.${RESET} ${VERSION} is live (was ${PREV_VERSION:-${OLD_COMMIT}})."
    echo "Database backup: ${BACKUP_FILE}"
    echo "Recent logs: docker compose logs --tail=200 app worker"
  fi
}

# run_step TITLE DISPLAYED-COMMAND COMMAND [ARGS...]
#
# The step functions below are called inside `if`, where bash ignores
# `set -e`, so each one checks its own commands and returns non-zero itself.
run_step() {
  local title="$1" shown="$2"
  shift 2
  STEP=$((STEP + 1))
  echo
  echo "${BOLD}==> [${STEP}/${TOTAL_STEPS}] ${title}${RESET}"
  echo "    ${DIM}\$ ${shown}${RESET}"
  [ "${DRY_RUN}" -eq 1 ] && return 0

  local started=${SECONDS} status=0
  # Indent the command's output. A process substitution, not a pipe, so the
  # command runs in this shell and the state it records (STOPPED_APP, ...)
  # is kept; then wait for sed so its output comes before the result line.
  if "$@" > >(sed -u 's/^/    /') 2>&1; then status=0; else status=$?; fi
  wait "$!" 2>/dev/null || true
  local took=$((SECONDS - started))
  if [ "${status}" -eq 0 ]; then
    echo "    ${GREEN}PASSED${RESET} (${took}s)"
  else
    echo "    ${RED}FAILED${RESET} with exit code ${status} (${took}s)"
    explain_failure "${title}"
    exit 1
  fi
}

fail() {
  echo "ERROR: $*"
  return 1
}

preflight() {
  [ -f docker-compose.yml ] || { fail "docker-compose.yml not found in $(pwd)"; return 1; }
  [[ "${KEEP_IMAGES}" =~ ^[1-9][0-9]*$ ]] \
    || { fail "DEPLOY_KEEP_IMAGES must be a whole number of at least 1 (got '${KEEP_IMAGES}')"; return 1; }
  local branch
  branch="$(git rev-parse --abbrev-ref HEAD)" || return 1
  if [ -n "${BRANCH}" ]; then
    [ "${branch}" != HEAD ] \
      || { fail "HEAD is detached (a release is checked out): run 'git checkout ${BRANCH}' first, or deploy a tag"; return 1; }
    [ "${branch}" = "${BRANCH}" ] \
      || { fail "on branch '${branch}', expected '${BRANCH}' (pass --branch ${branch}, or deploy a tag)"; return 1; }
    echo "Branch: ${branch} at ${OLD_COMMIT}"
  else
    echo "Checked out: $(git describe --tags --always) (${branch/#HEAD/detached})"
  fi

  local changes
  changes="$(git status --porcelain --untracked-files=no)" || return 1
  if [ -n "${changes}" ]; then
    echo "${changes}"
    fail "uncommitted changes to tracked files (above); commit, stash or discard them first"
    return 1
  fi
  echo "No uncommitted changes"

  local running
  running="$(docker compose ps --status running --services)" || return 1
  grep -qx db <<< "${running}" || { fail "the db container is not running (docker compose up -d db)"; return 1; }
  echo "db is running"

  [ -f secrets/dozzle/users.yml ] \
    || { fail "secrets/dozzle/users.yml is missing, so dozzle won't start (scripts/setup_dozzle_auth.py)"; return 1; }
  echo "secrets/dozzle/users.yml exists"

  # Docker's containerd image store unpacks images on the root filesystem.
  local free_kb free_gb
  free_kb="$(df -Pk / | awk 'NR==2 {print $4}')" || return 1
  free_gb=$((free_kb / 1024 / 1024))
  if [ "${free_gb}" -lt "${MIN_FREE_GB}" ]; then
    fail "only ${free_gb} GB free on /, need ${MIN_FREE_GB} GB to build. Free space with:
       docker builder prune -af && docker image prune -f
     and remove old versions you won't roll back to: docker images ${IMAGE}; docker rmi ${IMAGE}:<version>
     ('docker image prune -af' also deletes the kept rollback versions; never 'docker system prune --volumes'
     or 'docker volume prune': they delete the database)"
    return 1
  fi
  echo "${free_gb} GB free on /"
}

check_incoming() {
  git fetch origin "${BRANCH}" || return 1
  # Tags too, so the image is named after a release tag on the new commit; a
  # local tag that differs from origin's only costs the name.
  git fetch --tags origin \
    || echo "WARNING: couldn't fetch tags (a local tag differs from origin's?); the image may get a commit name."
  if ! git merge-base --is-ancestor HEAD "origin/${BRANCH}"; then
    fail "this server has commits that aren't on origin/${BRANCH}, so 'git pull --ff-only' would fail"
    return 1
  fi
  INCOMING="$(git log --oneline "HEAD..origin/${BRANCH}")" || return 1
  if [ -z "${INCOMING}" ]; then
    echo "Already up to date with origin/${BRANCH}: images are rebuilt and services restarted anyway."
  else
    echo "New commits:"
    sed 's/^/  /' <<< "${INCOMING}"
  fi
}

# Tag mode: find the release and check it is not older than what's checked out.
check_incoming_tag() {
  if ! git fetch --tags origin; then
    fail "couldn't fetch tags. If git says a tag 'would clobber existing tag', a local tag differs
       from origin's: check it with 'git show <tag>', then 'git tag -d <tag>' and run this again."
    return 1
  fi
  if [ -z "${TARGET}" ]; then
    # Releases only: a pre-release such as v0.3.0-rc1 is deployed by naming it.
    TARGET="$(git tag --list 'v[0-9]*' --sort=-v:refname | grep -v -e - | head -n 1 || true)"
    [ -n "${TARGET}" ] || { fail "no release tags (vX.Y.Z) found; deploy a branch with --branch main"; return 1; }
  fi
  local ref="refs/tags/${TARGET}"
  git rev-parse -q --verify "${ref}^{commit}" >/dev/null \
    || { fail "there's no tag ${TARGET} (git tag --list 'v*' shows the releases)"; return 1; }
  echo "Release: ${TARGET}"
  if [ "$(git rev-parse HEAD)" = "$(git rev-parse "${ref}^{commit}")" ]; then
    echo "Already at ${TARGET}: images are rebuilt and services restarted anyway."
    return 0
  fi
  if ! git merge-base --is-ancestor HEAD "${ref}"; then
    fail "${TARGET} is older than, or not a successor of, what's checked out ($(git describe --tags --always)).
       To go back to an older version, follow \"Rollback\" in docs/operations.md (downgrade the database first).
       To deploy it anyway (a release cut from another branch), check it out yourself: git checkout --detach ${TARGET}"
    return 1
  fi
  INCOMING="$(git log --oneline "HEAD..${ref}")" || return 1
  echo "New commits:"
  sed 's/^/  /' <<< "${INCOMING}"
}

confirm() {
  [ "${DRY_RUN}" -eq 1 ] && return 0
  [ "${ASSUME_YES}" -eq 1 ] && return 0
  echo
  if [ ! -t 0 ]; then
    echo "${RED}Stopped:${RESET} no terminal to ask for confirmation; run with --yes to deploy without asking."
    echo "Nothing was changed."
    exit 1
  fi
  local answer
  read -r -p "The site stays up while the image builds, then is down from step 7 to step 10. Deploy now? [y/N] " answer
  case "${answer}" in
    y|Y|yes|YES) ;;
    *) echo "Cancelled. Nothing was changed."; exit 1 ;;
  esac
}

# The tag of the image finance-tracker:current points at (its APP_BUILD).
current_build() {
  docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "finance-tracker:current" 2>/dev/null \
    | sed -n 's/^APP_BUILD=//p' | head -n 1 || true
}

# Before ENG-12 app and worker ran the code in ./app and ./tasks, so a pull
# changed the running code at once: stop them first, as the old deploy did.
# Asks the running container, not docker-compose.yml: a pull may already have
# brought the new compose file while the old containers still run.
stop_if_host_code() {
  local id mounts
  id="$(docker compose ps -q app 2>/dev/null | head -n 1)"
  if [ -z "${id}" ]; then
    echo "Not needed: app isn't running."
    return 0
  fi
  mounts="$(docker inspect --format '{{range .Mounts}}{{.Destination}} {{end}}' "${id}" 2>/dev/null || true)"
  if ! grep -qw /app/app <<< "${mounts}"; then
    echo "Not needed: the running containers use code baked into their image."
    return 0
  fi
  echo "The running app mounts ./app from this folder, so pulling would change its code: stopping first."
  stop_app
}

pull_code() {
  git pull --ff-only origin "${BRANCH}" || return 1
  VERSION="$(git describe --tags --always)" || return 1
  echo "New version: ${VERSION}"
}

checkout_tag() {
  git checkout -q --detach "refs/tags/${TARGET}" || return 1
  # The tag deployed, not whichever tag `git describe` prefers on this commit.
  VERSION="${TARGET}"
  echo "New version: ${VERSION}"
}

build_image() {
  APP_VERSION="${VERSION}" docker compose build migrate || return 1
  docker image inspect "${IMAGE}:${VERSION}" >/dev/null \
    || { fail "the build finished but ${IMAGE}:${VERSION} doesn't exist (is docker-compose.yml from ENG-12?)"; return 1; }
  echo "Built ${IMAGE}:${VERSION}"
}

stop_app() {
  STOPPED_APP=1
  docker compose stop -t 120 app worker
}

backup_db() {
  mkdir -p backups || return 1
  # The dump holds the whole database: readable by this user only. Only here:
  # a script-wide umask would also apply to the files git checks out, and the
  # image's COPY keeps their modes, hiding the code from the app's user.
  ( umask 077 && : > "${BACKUP_FILE}" ) || return 1
  docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "${BACKUP_FILE}" || {
    mv -f "${BACKUP_FILE}" "${BACKUP_FILE}.incomplete" 2>/dev/null
    fail "pg_dump failed; partial output kept as ${BACKUP_FILE}.incomplete"
    return 1
  }
  local bytes
  bytes="$(wc -c < "${BACKUP_FILE}" | tr -d ' ')"
  # Recent pg_dump versions print "\unrestrict ..." after the completion line.
  if [ "${bytes}" -lt 1024 ] || ! grep -q "PostgreSQL database dump complete" < <(tail -n 20 "${BACKUP_FILE}"); then
    mv -f "${BACKUP_FILE}" "${BACKUP_FILE}.incomplete"
    fail "the dump is incomplete (${bytes} bytes, no completion line); kept as ${BACKUP_FILE}.incomplete"
    return 1
  fi
  echo "Wrote ${BACKUP_FILE} ($((bytes / 1024)) KB)"
}

migrate_db() {
  local output
  output="$(APP_VERSION="${VERSION}" docker compose run --rm migrate alembic current 2>&1)" || { echo "${output}"; return 1; }
  PREV_REVISION="$(grep -Eo '^[0-9]{3}' <<< "${output}" | tail -n 1 || true)"
  echo "Database before migrating: ${PREV_REVISION:-unknown}"
  MIGRATED=1
  APP_VERSION="${VERSION}" docker compose run --rm migrate alembic upgrade head
}

# Before moving current, make sure the image it points at keeps a tag, so a
# rollback can reach it (one built by `up --build` has APP_BUILD=dev and no
# version tag of its own).
switch_current() {
  local old_id tagged_id
  old_id="$(docker image inspect --format '{{.Id}}' "${IMAGE}:current" 2>/dev/null || true)"
  if [ -n "${old_id}" ]; then
    tagged_id="$(docker image inspect --format '{{.Id}}' "${IMAGE}:${PREV_VERSION:-none}" 2>/dev/null || true)"
    if [ -n "${PREV_VERSION}" ] && [ "${tagged_id}" = "${old_id}" ]; then
      PREV_TAG="${PREV_VERSION}"
    else
      PREV_TAG="pre-${OLD_COMMIT}"
      docker tag "${IMAGE}:current" "${IMAGE}:${PREV_TAG}" || return 1
      echo "Tagged the image that was current as ${IMAGE}:${PREV_TAG}"
    fi
  fi
  docker tag "${IMAGE}:${VERSION}" "${IMAGE}:current" || return 1
  SWITCHED=1
  echo "${IMAGE}:current is now ${VERSION} (was ${PREV_TAG:-the per-service images from before ENG-12})"
}

start_services() {
  STARTED=1
  docker compose up -d "${SERVICES[@]}"
}

check_services() {
  sleep "${SETTLE_SECONDS}"
  local running missing=()
  running="$(docker compose ps --status running --services)" || return 1
  local service
  for service in "${SERVICES[@]}"; do
    grep -qx "${service}" <<< "${running}" || missing+=("${service}")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    docker compose ps -a
    fail "not running: ${missing[*]} (see: docker compose logs --tail=100 ${missing[*]})"
    return 1
  fi
  echo "Running: ${SERVICES[*]}"
}

check_migration() {
  local newest current output build
  newest="$(find alembic/versions -maxdepth 1 -name '[0-9][0-9][0-9]_*.py' -exec basename {} \; | sort | tail -n 1 | cut -c1-3)"
  [ -n "${newest}" ] || { fail "no migrations found in alembic/versions"; return 1; }
  output="$(docker compose run --rm app alembic current 2>&1)" || { echo "${output}"; return 1; }
  echo "${output}"
  current="$(grep -Eo '^[0-9]{3}' <<< "${output}" | tail -n 1 || true)"
  if [ "${current}" != "${newest}" ]; then
    fail "the database is at '${current:-none}', but the newest migration in the repo is ${newest}. The image is probably stale: run this script again (it rebuilds)"
    return 1
  fi
  echo "Database is at ${current}, the newest migration"
  build="$(docker compose exec -T app printenv APP_BUILD 2>/dev/null | tr -d '\r' || true)"
  if [ "${build}" != "${VERSION}" ]; then
    fail "the app is running build '${build:-unknown}', not ${VERSION}: check 'docker compose ps' and 'docker images ${IMAGE}'"
    return 1
  fi
  echo "The app is running ${VERSION}"
}

# Keep the newest KEEP_IMAGES versions (and whatever is current); remove the
# older tags and the per-service images from before ENG-12. Only images named
# finance-tracker*: never other images, never volumes. A failure here only
# warns: the deploy itself is done.
prune_images() {
  local tags tag kept=0
  tags="$(docker images "${IMAGE}" --format '{{.Tag}}' 2>/dev/null)" || { echo "WARNING: couldn't list images; nothing removed."; return 0; }
  # `docker images` lists the newest first.
  while IFS= read -r tag; do
    [ -z "${tag}" ] || [ "${tag}" = current ] || [ "${tag}" = "<none>" ] && continue
    if [ "${tag}" = "${VERSION}" ] || [ "${kept}" -lt "${KEEP_IMAGES}" ]; then
      kept=$((kept + 1))
      echo "Keeping ${IMAGE}:${tag}"
      continue
    fi
    docker rmi "${IMAGE}:${tag}" >/dev/null && echo "Removed ${IMAGE}:${tag}" || echo "WARNING: couldn't remove ${IMAGE}:${tag}"
  done <<< "${tags}"
  # The per-service images from before ENG-12 are that version's only copy:
  # left for a rollback, removed by hand once this version is settled.
  for tag in finance-tracker-migrate finance-tracker-app finance-tracker-worker; do
    if docker image inspect "${tag}" >/dev/null 2>&1; then
      echo "Kept ${tag} (from before ENG-12, for a rollback). When you're sure: docker rmi ${tag}"
    fi
  done
  return 0
}

explain_failure() {
  local title="$1"
  echo
  echo "${RED}${BOLD}Deploy stopped at step ${STEP}/${TOTAL_STEPS}: ${title}.${RESET}"
  if [ "${STOPPED_APP}" -eq 0 ]; then
    echo "The site is still running ${PREV_VERSION:-${OLD_COMMIT}}: nothing it uses was changed."
    echo "Fix the problem above and run the script again."
    return
  fi
  if [ "${STARTED}" -eq 1 ]; then
    echo "Services were started (or partly started), but this step failed. Look at:"
    echo "  docker compose ps -a"
    echo "  docker compose logs --tail=200 app worker"
  else
    echo "${BOLD}The app and worker are STOPPED, so the site is down.${RESET}"
    echo "To finish the deploy: fix the problem above and run the script again (every step can be repeated)."
    if [ "${MIGRATED}" -eq 0 ] && [ "${SWITCHED}" -eq 0 ] && [ -n "${PREV_VERSION}" ]; then
      echo "Or bring the previous version back up as it was (the database wasn't migrated):"
      echo "  docker compose up -d ${SERVICES[*]}"
    fi
  fi
  [ -f "${BACKUP_FILE}" ] && echo "Database backup from this run: ${BACKUP_FILE}"
  echo "To go back to the previous version instead, see docs/operations.md \"Rollback\":"
  if [ "${MIGRATED}" -eq 1 ]; then
    echo "  first downgrade with the NEW image: APP_VERSION=${VERSION} docker compose run --rm migrate alembic downgrade ${PREV_REVISION:-<previous revision>}"
  fi
  if [ "${SWITCHED}" -eq 1 ] && [ -n "${PREV_TAG}" ]; then
    echo "  docker tag ${IMAGE}:${PREV_TAG} ${IMAGE}:current"
  fi
  if [ -z "${PREV_VERSION}" ] && [ -z "${PREV_TAG}" ]; then
    # From before ENG-12: the old compose file builds its own images.
    echo "  git checkout ${OLD_COMMIT}"
    echo "  docker compose up -d --build ${SERVICES[*]}"
  else
    [ "${SWITCHED}" -eq 1 ] || echo "  (${IMAGE}:current is still the previous version)"
    echo "  git checkout ${OLD_COMMIT}"
    echo "  docker compose up -d ${SERVICES[*]}"
  fi
}

main "$@"
