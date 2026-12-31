"""scripts/deploy.sh: runs the deploy steps in order and stops at the first failure.

Runs the real script in a throwaway git repo (with its own bare "origin", so the
fetch, fast-forward check and pull are real) and a fake `docker` first on PATH
that logs every call. The fake's behaviour is selected with FAKE_* variables.
"""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "deploy.sh"

pytestmark = pytest.mark.skipif(
    not (shutil.which("bash") and shutil.which("git")), reason="needs bash and git"
)

FAKE_DOCKER = r"""#!/usr/bin/env bash
# Fake `docker ...` for deploy.sh tests. Logs each call, with APP_VERSION.
args="$*"
echo "${APP_VERSION:+APP_VERSION=$APP_VERSION }$args" >> "$FAKE_LOG"
services="db redis app worker caddy docker-socket-proxy uptime-kuma dozzle"
case "$args" in
  "compose ps --status running --services")
    for s in $services; do
      case " ${FAKE_DOWN:-} " in *" $s "*) ;; *) echo "$s" ;; esac
    done
    exit 0 ;;
  "compose ps -a") echo "NAME STATUS"; exit 0 ;;
  "compose stop -t 120 app worker") exit 0 ;;
  "compose exec -T db sh -c "*)
    case "${FAKE_DUMP:-ok}" in
      ok)       echo "-- PostgreSQL database dump"; head -c 3000 /dev/zero | tr '\0' 'x'; echo
                echo "-- PostgreSQL database dump complete"; echo '\unrestrict AbC'; exit 0 ;;
      nomarker) echo "-- PostgreSQL database dump"; head -c 3000 /dev/zero | tr '\0' 'x'; exit 0 ;;
      fail)     echo 'pg_dump: error: role "root" does not exist' >&2; exit 1 ;;
    esac ;;
  "compose build migrate")
    [ "${FAKE_BUILD:-ok}" = fail ] && { echo "no space left on device" >&2; exit 1; }
    echo "$APP_VERSION" > "$FAKE_STATE/built"; echo "Built"; exit 0 ;;
  "compose ps -q app") [ -n "${FAKE_NO_APP:-}" ] || echo "appcontainer123"; exit 0 ;;
  "inspect --format {{range .Mounts}}{{.Destination}} {{end}} appcontainer123")
    if [ -n "${FAKE_HOST_MOUNTS:-}" ]; then echo "/app/app /app/tasks "; else echo " "; fi; exit 0 ;;
  "image inspect --format {{.Id}} finance-tracker:"*)
    # current -> the image named in state/current; a version tag -> that same
    # image only if state/tag_<version> exists, or the image just built.
    name="${args##* finance-tracker:}"
    if [ "$name" = current ]; then [ -f "$FAKE_STATE/current" ] || exit 1; echo "sha256:cur-$(cat "$FAKE_STATE/current")"; exit 0; fi
    [ -f "$FAKE_STATE/tag_$name" ] && { echo "sha256:cur-$name"; exit 0; }
    [ "$name" = "$(cat "$FAKE_STATE/built" 2>/dev/null)" ] && { echo "sha256:new-$name"; exit 0; }
    exit 1 ;;
  "tag finance-tracker:current finance-tracker:"*)
    touch "$FAKE_STATE/tag_${args##* finance-tracker:}"; exit 0 ;;
  "image inspect --format "*" finance-tracker:current")
    if [ -f "$FAKE_STATE/current" ]; then echo "PATH=/usr/bin"; echo "APP_BUILD=$(cat "$FAKE_STATE/current")"; exit 0; fi
    exit 1 ;;
  "image inspect finance-tracker:"*)
    [ -f "$FAKE_STATE/built" ] && [ "finance-tracker:$(cat "$FAKE_STATE/built")" = "${args#image inspect }" ] && exit 0
    exit 1 ;;
  "image inspect finance-tracker-"*)
    case " ${FAKE_LEGACY:-} " in *" ${args#image inspect } "*) exit 0 ;; esac; exit 1 ;;
  "compose run --rm migrate alembic current"|"compose run --rm app alembic current")
    echo "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl."
    if [ -f "$FAKE_STATE/upgraded" ]; then echo "${FAKE_REVISION_AFTER:-029} (head)"; else echo "028"; fi
    exit 0 ;;
  "compose run --rm migrate alembic upgrade head")
    [ "${FAKE_MIGRATE:-ok}" = fail ] && { echo "sqlalchemy.exc.ProgrammingError" >&2; exit 1; }
    touch "$FAKE_STATE/upgraded"; exit 0 ;;
  "tag finance-tracker:"*" finance-tracker:current")
    set -- $args; echo "${2#finance-tracker:}" > "$FAKE_STATE/current"; exit 0 ;;
  "compose up -d $services") exit 0 ;;
  "compose exec -T app printenv APP_BUILD")
    if [ -n "${FAKE_RUNNING_BUILD:-}" ]; then echo "$FAKE_RUNNING_BUILD"; else cat "$FAKE_STATE/current"; fi; exit 0 ;;
  "images finance-tracker --format {{.Tag}}")
    echo current; for t in ${FAKE_IMAGES:-}; do echo "$t"; done; exit 0 ;;
  "rmi "*) exit 0 ;;
esac
echo "fake docker: unexpected args: $args" >&2
exit 99
"""


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A server checkout one commit (migration 029) behind origin/main."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    for key, value in env.items():
        if key.startswith("GIT_"):
            monkeypatch.setenv(key, value)  # for the git calls made by this fixture
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)

    dev = tmp_path / "dev"
    subprocess.run(["git", "clone", "-q", str(origin), str(dev)], check=True, capture_output=True)
    git(dev, "checkout", "-q", "-b", "main")
    (dev / "scripts").mkdir()
    shutil.copy(SCRIPT, dev / "scripts" / "deploy.sh")
    (dev / "docker-compose.yml").write_text("services: {}\n")
    (dev / "alembic" / "versions").mkdir(parents=True)
    (dev / "alembic" / "versions" / "028_old.py").write_text("revision = '028'\n")
    (dev / ".gitignore").write_text("logs/\nbackups/\nsecrets/\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-q", "-m", "base")
    git(dev, "tag", "v0.1")
    git(dev, "push", "-q", "origin", "main", "--tags")

    repo = tmp_path / "server"
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True, capture_output=True)
    (repo / "secrets" / "dozzle").mkdir(parents=True)
    (repo / "secrets" / "dozzle" / "users.yml").write_text("users: {}\n")

    (dev / "alembic" / "versions" / "029_new.py").write_text("revision = '029'\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-q", "-m", "add migration 029")
    git(dev, "tag", "v0.2.0")   # the release the script deploys by default
    git(dev, "push", "-q", "origin", "main", "--tags")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "state"
    state.mkdir()
    env.update({
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(tmp_path / "docker.log"),
        "FAKE_STATE": str(state),
        "DEPLOY_MIN_FREE_GB": "0",
        "DEPLOY_SETTLE_SECONDS": "0",
    })
    return {"repo": repo, "dev": dev, "env": env, "log": tmp_path / "docker.log"}


def deploy(server, *args, **extra):
    return subprocess.run(
        ["bash", str(server["repo"] / "scripts" / "deploy.sh"), *args],
        cwd=server["repo"], env={**server["env"], **extra},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False,
    )


def docker_calls(server):
    log = server["log"]
    return log.read_text().splitlines() if log.exists() else []


def changed_anything(server):
    """True if any call that changes the server was made."""
    return any(not call.startswith(("compose ps", "compose run --rm app alembic current", "image inspect", "inspect "))
               for call in docker_calls(server))


def version(server):
    return git(server["dev"], "describe", "--tags", "--always")


def test_happy_path_runs_every_step_in_order(server):
    result = deploy(server, "--yes", FAKE_IMAGES="new v3 v2 v1 v0")
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout
    for step in range(1, 14):
        assert f"==> [{step}/13]" in out
    assert out.count("PASSED") == 13
    assert "FAILED" not in out
    new = version(server)
    assert f"Deploy finished: all 13 steps passed. {new} is live" in out
    assert "add migration 029" in out  # the incoming commit is listed
    assert "sh -c 'pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\"'" in out
    assert "Not needed: the running containers use code baked into their image." in out

    calls = docker_calls(server)
    changing = [c for c in calls if not c.startswith(("compose ps", "image inspect", "images ", "rmi ", "inspect "))]
    assert changing == [
        "compose exec -T db sh -c pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\"",
        f"APP_VERSION={new} compose build migrate",          # built while the site is up
        "compose stop -t 120 app worker",                    # then the site goes down
        f"APP_VERSION={new} compose run --rm migrate alembic current",
        f"APP_VERSION={new} compose run --rm migrate alembic upgrade head",
        f"tag finance-tracker:{new} finance-tracker:current",
        "compose up -d db redis app worker caddy docker-socket-proxy uptime-kuma dozzle",
        "compose run --rm app alembic current",
        "compose exec -T app printenv APP_BUILD",
    ]
    repo = server["repo"]
    assert git(repo, "rev-parse", "HEAD") == git(server["dev"], "rev-parse", "HEAD")
    (backup,) = (repo / "backups").glob("predeploy_*.sql")
    assert backup.stat().st_mode & 0o077 == 0   # the whole database: owner only
    assert "PostgreSQL database dump complete" in backup.read_text()
    (log,) = (repo / "logs").glob("deploy_*.log")
    assert "Deploy finished" in log.read_text()


def test_old_images_are_pruned_keeping_three(server):
    new = version(server)
    result = deploy(server, "--yes", FAKE_IMAGES=f"{new} v3 v2 v1 v0", FAKE_LEGACY="finance-tracker-app")
    assert result.returncode == 0, result.stdout
    removed = [c for c in docker_calls(server) if c.startswith("rmi ")]
    assert removed == ["rmi finance-tracker:v1", "rmi finance-tracker:v0"]
    # The images from before ENG-12 are the previous version's only copy: kept.
    assert "Kept finance-tracker-app (from before ENG-12" in result.stdout


def test_first_deploy_stops_containers_that_mount_the_code_before_pulling(server):
    """The old containers run the code in ./app: pulling would change it under them.
    Detected from the running container, so it works whatever compose file is checked out."""
    result = deploy(server, "--yes", FAKE_HOST_MOUNTS="1")
    assert result.returncode == 0, result.stdout
    calls = [c for c in docker_calls(server) if not c.startswith(("compose ps", "image inspect", "inspect "))]
    assert calls[0] == "compose stop -t 120 app worker"   # before the backup and the build
    assert "mounts ./app from this folder" in result.stdout


def test_untagged_current_is_tagged_before_switching(server):
    """A current built by `up --build` (APP_BUILD=dev) keeps a tag for rollback."""
    state = Path(server["env"]["FAKE_STATE"])
    (state / "current").write_text("dev\n")   # current exists; there's no finance-tracker:dev tag
    old = git(server["repo"], "rev-parse", "--short", "HEAD")
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert f"tag finance-tracker:current finance-tracker:pre-{old}" in docker_calls(server)
    assert f"was pre-{old}" in result.stdout


def test_a_failure_after_switching_names_the_previous_tag(server):
    state = Path(server["env"]["FAKE_STATE"])
    (state / "current").write_text("v0.1-1-gabc\n")
    (state / "tag_v0.1-1-gabc").write_text("")
    result = deploy(server, "--yes", FAKE_DOWN="worker")
    assert result.returncode == 1
    assert "docker tag finance-tracker:v0.1-1-gabc finance-tracker:current" in result.stdout
    assert "tag finance-tracker:current finance-tracker:pre-" not in "\n".join(docker_calls(server))


@pytest.mark.parametrize("keep", ["0", "two", "-1"])
def test_keep_images_must_be_a_positive_number(server, keep):
    result = deploy(server, "--yes", DEPLOY_KEEP_IMAGES=keep)
    assert result.returncode == 1 and "DEPLOY_KEEP_IMAGES must be a whole number" in result.stdout
    assert not changed_anything(server)


def test_wrong_build_running_fails_the_check(server):
    result = deploy(server, "--yes", FAKE_RUNNING_BUILD="v0.0.1")
    assert result.returncode == 1
    assert "==> [12/13]" in result.stdout
    assert "the app is running build 'v0.0.1'" in result.stdout


def test_build_failure_leaves_the_site_running(server):
    result = deploy(server, "--yes", FAKE_BUILD="fail")
    assert result.returncode == 1
    out = result.stdout
    assert "==> [6/13] Build the new image" in out
    assert "FAILED with exit code 1" in out
    assert "no space left on device" in out
    assert "[7/13]" not in out
    assert "The site is still running" in out
    calls = docker_calls(server)
    assert "compose stop -t 120 app worker" not in calls
    assert not any(c.startswith(("compose up", "tag ")) for c in calls)


def test_migration_failure_offers_downgrade_and_previous_image(server):
    (Path(server["env"]["FAKE_STATE"]) / "current").write_text("v0.1-1-gabc\n")
    (Path(server["env"]["FAKE_STATE"]) / "tag_v0.1-1-gabc").write_text("")
    result = deploy(server, "--yes", FAKE_MIGRATE="fail")
    assert result.returncode == 1
    out = result.stdout
    assert "==> [8/13] Run database migrations" in out
    assert "Database before migrating: 028" in out
    assert "alembic downgrade 028" in out
    # Not switched yet: current is still the previous version; downgrade, start it.
    assert "finance-tracker:current is still the previous version" in out
    assert "docker compose up -d db redis" in out
    assert "The app and worker are STOPPED" in out
    calls = docker_calls(server)
    assert not any(c.startswith(("compose up", "tag ")) for c in calls)


@pytest.mark.parametrize("dump, kept_as", [("fail", ".incomplete"), ("nomarker", ".incomplete")])
def test_bad_backup_stops_before_building(server, dump, kept_as):
    result = deploy(server, "--yes", FAKE_DUMP=dump)
    assert result.returncode == 1
    assert "==> [5/13] Back up the database" in result.stdout
    assert "FAILED" in result.stdout
    assert not any("compose build" in c for c in docker_calls(server))
    backups = list((server["repo"] / "backups").iterdir())
    assert backups and all(b.name.endswith(kept_as) for b in backups)


def test_service_not_running_fails_the_check(server):
    result = deploy(server, "--yes", FAKE_DOWN="worker")
    assert result.returncode == 1
    assert "==> [11/13] Check services are running" in result.stdout
    assert "not running: worker" in result.stdout
    assert "Services were started (or partly started), but this step failed." in result.stdout


def test_stale_image_fails_the_migration_check(server):
    result = deploy(server, "--yes", FAKE_REVISION_AFTER="028")
    assert result.returncode == 1
    assert "==> [12/13]" in result.stdout
    assert "newest migration in the repo is 029" in result.stdout
    assert "run this script again" in result.stdout


@pytest.mark.parametrize("problem, message", [
    ("dirty", "uncommitted changes"),
    ("db_down", "the db container is not running"),
    ("low_disk", "GB free on /, need"),
    ("no_dozzle_secret", "secrets/dozzle/users.yml is missing"),
    ("wrong_branch", "expected 'main'"),
])
def test_preflight_failures_change_nothing(server, problem, message):
    repo, extra, args = server["repo"], {}, ["--yes"]
    if problem == "dirty":
        (repo / "docker-compose.yml").write_text("services: {changed: true}\n")
    elif problem == "db_down":
        extra["FAKE_DOWN"] = "db"
    elif problem == "low_disk":
        extra["DEPLOY_MIN_FREE_GB"] = "999999999"
    elif problem == "no_dozzle_secret":
        (repo / "secrets" / "dozzle" / "users.yml").unlink()
    elif problem == "wrong_branch":
        git(repo, "checkout", "-q", "-b", "feature")
        args += ["--branch", "main"]
    head = git(repo, "rev-parse", "HEAD")
    result = deploy(server, *args, **extra)
    assert result.returncode == 1
    assert "==> [1/13] Pre-flight checks" in result.stdout
    assert message in result.stdout
    assert "The site is still running" in result.stdout
    assert not changed_anything(server)
    assert git(repo, "rev-parse", "HEAD") == head
    if problem == "low_disk":
        assert "never 'docker system prune --volumes'" in result.stdout


@pytest.mark.parametrize("args, message", [
    ((), "v0.2.0 is older than, or not a successor of"),
    (("--branch", "main"), "--ff-only' would fail"),
])
def test_diverged_server_is_caught_before_stopping(server, args, message):
    repo = server["repo"]
    (repo / "local.txt").write_text("hotfix\n")
    git(repo, "add", "local.txt")
    git(repo, "commit", "-q", "-m", "local hotfix")
    result = deploy(server, "--yes", *args)
    assert result.returncode == 1
    assert "==> [2/13] Check for new commits" in result.stdout
    assert message in result.stdout
    assert not changed_anything(server)


def test_without_a_terminal_it_asks_for_yes(server):
    result = deploy(server)
    assert result.returncode == 1
    assert "run with --yes" in result.stdout
    assert "Nothing was changed." in result.stdout
    assert not changed_anything(server)


def test_dry_run_runs_nothing(server):
    result = deploy(server, "--dry-run")
    assert result.returncode == 0
    assert result.stdout.count("==> [") == 13
    assert "PASSED" not in result.stdout
    assert docker_calls(server) == []
    assert not (server["repo"] / "logs").exists()
    assert git(server["repo"], "log", "-1", "--format=%s") == "base"


def test_rerun_after_a_fix_finishes(server):
    assert deploy(server, "--yes", FAKE_BUILD="fail").returncode == 1
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert "Already at v0.2.0" in result.stdout
    assert "Deploy finished" in result.stdout


def test_unknown_option_is_refused(server):
    result = deploy(server, "--force")
    assert result.returncode == 2
    assert "Unknown option" in result.stderr
    assert docker_calls(server) == []


# --- Releases: tags (the default) and --branch ---

def release(server, tag, name="next.txt"):
    """Commit and push a new tagged release from the developer's clone."""
    dev = server["dev"]
    (dev / name).write_text(tag + "\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-q", "-m", f"release {tag}")
    git(dev, "tag", tag)
    git(dev, "push", "-q", "origin", "main", "--tags")


def head(server):
    return git(server["repo"], "describe", "--tags", "--always")


def test_deploys_the_newest_tag_detached_by_default(server):
    release(server, "v0.10.0", "a.txt")             # newer than v0.9.0 by version, not by name
    git(server["dev"], "tag", "v0.9.0", "v0.2.0")
    git(server["dev"], "push", "-q", "origin", "--tags")
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert "Release: v0.10.0" in result.stdout
    assert head(server) == "v0.10.0"
    assert git(server["repo"], "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"   # detached
    assert "APP_VERSION=v0.10.0 compose build migrate" in docker_calls(server)
    assert "v0.10.0 is live" in result.stdout


def test_deploys_the_tag_asked_for(server):
    release(server, "v0.2.1")
    result = deploy(server, "--yes", "v0.2.0")
    assert result.returncode == 0, result.stdout
    assert head(server) == "v0.2.0"
    assert "release v0.2.1" not in result.stdout


def test_next_release_from_a_detached_tag(server):
    assert deploy(server, "--yes").returncode == 0
    release(server, "v0.2.1")
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert "Checked out: v0.2.0 (detached)" in result.stdout
    assert "release v0.2.1" in result.stdout
    assert head(server) == "v0.2.1"


def test_an_older_tag_is_refused(server):
    assert deploy(server, "--yes").returncode == 0
    log = server["log"]
    log.unlink()
    result = deploy(server, "--yes", "v0.1")
    assert result.returncode == 1
    assert "v0.1 is older than" in result.stdout and "Rollback" in result.stdout
    assert not changed_anything(server)
    assert head(server) == "v0.2.0"


@pytest.mark.parametrize("tag, message", [("v9.9.9", "there's no tag v9.9.9")])
def test_a_missing_tag_is_refused(server, tag, message):
    result = deploy(server, "--yes", tag)
    assert result.returncode == 1 and message in result.stdout
    assert not changed_anything(server)


def test_no_release_tags_says_how_to_deploy_a_branch(server):
    for repo in (server["dev"], server["repo"]):
        for tag in git(repo, "tag").split():
            git(repo, "tag", "-d", tag)
    git(server["dev"], "push", "-q", "origin", ":refs/tags/v0.1", ":refs/tags/v0.2.0")
    result = deploy(server, "--yes")
    assert result.returncode == 1
    assert "no release tags" in result.stdout and "--branch main" in result.stdout
    assert not changed_anything(server)


@pytest.mark.parametrize("how", [("--branch", "main"), ("-b", "main"), "env"])
def test_branch_mode_pulls_the_branch_tip(server, how):
    release(server, "v0.2.1")
    (server["dev"] / "untagged.txt").write_text("x\n")
    git(server["dev"], "add", "-A")
    git(server["dev"], "commit", "-q", "-m", "untagged work")
    git(server["dev"], "push", "-q", "origin", "main")
    args, extra = (("--yes",), {"DEPLOY_BRANCH": "main"}) if how == "env" else (("--yes", *how), {})
    result = deploy(server, *args, **extra)
    assert result.returncode == 0, result.stdout
    assert "git pull --ff-only origin main" in result.stdout
    assert git(server["repo"], "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert head(server).startswith("v0.2.1-1-g")


def test_tag_and_branch_together_are_refused(server):
    result = deploy(server, "--yes", "--branch", "main", "v0.2.0")
    assert result.returncode == 2 and "not both" in result.stderr
    assert docker_calls(server) == []


def test_branch_mode_from_a_detached_release_says_to_check_out_the_branch(server):
    assert deploy(server, "--yes").returncode == 0     # leaves HEAD detached at v0.2.0
    server["log"].unlink()
    result = deploy(server, "--yes", "--branch", "main")
    assert result.returncode == 1
    assert "HEAD is detached" in result.stdout and "git checkout main" in result.stdout
    assert not changed_anything(server)


def test_annotated_tags_are_deployed(server):
    dev = server["dev"]
    (dev / "a.txt").write_text("x\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-q", "-m", "annotated release")
    git(dev, "tag", "-a", "v0.3.0", "-m", "v0.3.0")
    git(dev, "push", "-q", "origin", "main", "--tags")
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert head(server) == "v0.3.0" and "v0.3.0 is live" in result.stdout


def test_pre_releases_are_deployed_only_by_name(server):
    release(server, "v0.3.0-rc1")
    result = deploy(server, "--yes")
    assert result.returncode == 0, result.stdout
    assert "Release: v0.2.0" in result.stdout
    assert deploy(server, "--yes", "v0.3.0-rc1").returncode == 0
    assert head(server) == "v0.3.0-rc1"


def test_image_is_named_after_the_tag_deployed(server):
    """Two tags on one commit: the one asked for names the image, not git describe's pick."""
    git(server["dev"], "tag", "v0.2.0-final-alias", "v0.2.0")
    git(server["dev"], "tag", "-a", "v0.2.9", "-m", "x", "v0.2.0")   # describe prefers annotated tags
    git(server["dev"], "push", "-q", "origin", "--tags")
    result = deploy(server, "--yes", "v0.2.0")
    assert result.returncode == 0, result.stdout
    assert "APP_VERSION=v0.2.0 compose build migrate" in docker_calls(server)
    assert "tag finance-tracker:v0.2.0 finance-tracker:current" in docker_calls(server)


def test_a_clashing_local_tag_stops_before_changing_anything(server):
    git(server["repo"], "fetch", "-q", "origin")
    git(server["repo"], "tag", "-f", "v0.2.0", "HEAD")   # local v0.2.0 on another commit
    result = deploy(server, "--yes")
    assert result.returncode == 1
    assert "would clobber" in result.stdout or "local tag differs" in result.stdout
    assert "git tag -d <tag>" in result.stdout
    assert not changed_anything(server)


def test_branch_mode_survives_a_clashing_local_tag(server):
    git(server["repo"], "tag", "-f", "v0.2.0", "HEAD")
    result = deploy(server, "--yes", "--branch", "main")
    assert result.returncode == 0, result.stdout
    assert "WARNING: couldn't fetch tags" in result.stdout


@pytest.mark.parametrize("args", [("--branch",), ("--branch", "")])
def test_branch_needs_a_name(server, args):
    result = deploy(server, *args)
    assert result.returncode == 2 and "--branch needs a branch name" in result.stderr


def test_dry_run_in_tag_mode_names_the_steps(server):
    result = deploy(server, "--dry-run")
    assert "Deploying: tag <newest vX.Y.Z>" in result.stdout
    assert "Check out the release" in result.stdout
    assert "git checkout --detach <newest vX.Y.Z tag>" in result.stdout


def test_first_release_deploy_runs_the_new_script_from_the_tag(server):
    """CHANGELOG v0.2.0 upgrade: the server's own script is older, so the tag's
    copy runs from an untracked file in scripts/, while the checkout replaces the
    tracked one."""
    repo = server["repo"]
    copy = repo / "scripts" / "deploy-v0.2.0.sh"
    git(repo, "fetch", "-q", "--tags", "origin")
    copy.write_text(git(repo, "show", "v0.2.0:scripts/deploy.sh") + "\n")
    result = subprocess.run(["bash", str(copy), "--yes", "v0.2.0"], cwd=repo, env=server["env"],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert head(server) == "v0.2.0"
    assert "APP_VERSION=v0.2.0 compose build migrate" in docker_calls(server)


def test_deploy_does_not_change_the_umask_for_checked_out_files():
    """The image's COPY keeps file modes: a script-wide umask 077 would make the
    checked-out code unreadable to the app's non-root user."""
    script = (Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh").read_text()
    top_level = [line for line in script.splitlines() if line.startswith("umask")]
    assert top_level == []
