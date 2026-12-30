"""scripts/verify_backup.sh (ROADMAP ENG-6), against a fake `docker` on PATH.

The fake answers the few docker commands the script runs; FAKE_RESTORE,
FAKE_REVISION and FAKE_COUNT pick its answers, and every `docker rm` is logged
so the tests can check the throwaway container is always removed. (The script
was also run against a real Postgres 16 dump while it was written.)
"""
import gzip
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_backup.sh"

pytestmark = pytest.mark.skipif(
    not (shutil.which("bash") and shutil.which("gzip")), reason="needs bash and gzip"
)

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "${FAKE_LOG}"
case "$1" in
  run) echo fakecontainerid; exit 0 ;;
  logs) echo "PostgreSQL init process complete; ready for start up."; exit 0 ;;
  rm) exit 0 ;;
  exec)
    case "$*" in
      *pg_isready*) exit 0 ;;
      *"-c SELECT version_num"*) [ -n "${FAKE_REVISION-033}" ] && echo "${FAKE_REVISION-033}"; exit 0 ;;
      *"-c SELECT count(*)"*) echo "${FAKE_COUNT:-5}"; exit 0 ;;
      *"-c SELECT pg_size_pretty"*) echo "12 kB"; exit 0 ;;
      *"-c CREATE ROLE"*) exit 0 ;;
      *" -q"*) cat > /dev/null; [ "${FAKE_RESTORE:-ok}" = ok ]; exit $? ;;
    esac ;;
esac
echo "fake docker: unexpected: $*" >&2
exit 99
"""


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    daily = tmp_path / "backups" / "daily"
    daily.mkdir(parents=True)
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "BACKUP_BASE_DIR": str(tmp_path / "backups"),
        "STATE_DIR": str(tmp_path / "state"),
        "FAKE_LOG": str(tmp_path / "docker.log"),
        "READY_TIMEOUT": "3",
    }


def dump(env, name="finance_tracker_1.sql.gz", size=2000):
    path = Path(env["BACKUP_BASE_DIR"]) / "daily" / name
    with gzip.open(path, "wt") as f:
        f.write("ALTER TABLE public.accounts OWNER TO finance;\n" + "x" * size)
    return path


def run(env, *args, **extra):
    return subprocess.run(["bash", str(SCRIPT), *args], env={**env, **extra},
                          capture_output=True, text=True, timeout=60, check=False)


def removed(env) -> bool:
    return any(line.startswith("rm -f ft-verify-") for line in Path(env["FAKE_LOG"]).read_text().splitlines())


def test_good_dump_is_verified_and_the_container_removed(env):
    dump(env)
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration revision: 033" in result.stdout and "Backup verified." in result.stdout
    log = Path(env["FAKE_LOG"]).read_text()
    assert "--network none" in log and 'CREATE ROLE "finance"' in log
    assert removed(env)


@pytest.mark.parametrize("extra,message", [
    ({"FAKE_RESTORE": "fail"}, "did not restore cleanly"),
    ({"FAKE_REVISION": ""}, "alembic_version is missing"),
    ({"FAKE_COUNT": "0"}, "has no rows"),
])
def test_a_bad_restore_fails_and_still_cleans_up(env, extra, message):
    dump(env)
    result = run(env, **extra)
    assert result.returncode == 1 and message in result.stdout
    assert removed(env)


def test_newest_dump_is_checked_unless_one_is_named(env):
    old = dump(env, "finance_tracker_old.sql.gz")
    os.utime(old, (1, 1))
    dump(env, "finance_tracker_new.sql.gz")
    assert "finance_tracker_new" in run(env).stdout
    assert "finance_tracker_old" in run(env, str(old)).stdout


def test_no_backup_or_not_gzip_fails(env, tmp_path):
    assert run(env).returncode == 1
    bad = tmp_path / "bad.sql.gz"
    bad.write_text("not gzip")
    result = run(env, str(bad))
    assert result.returncode == 1 and "not valid gzip" in result.stdout


def test_growth_warning(env):
    dump(env, size=100)
    assert "WARNING" not in run(env).stdout  # first check: nothing to compare with
    for path in Path(env["BACKUP_BASE_DIR"], "daily").iterdir():
        path.unlink()
    with gzip.open(Path(env["BACKUP_BASE_DIR"]) / "daily" / "big.sql.gz", "wb", compresslevel=0) as f:
        f.write(os.urandom(50_000))
    result = run(env)
    assert result.returncode == 0 and "WARNING: the dump grew" in result.stdout


def test_cron_installer_adds_the_weekly_check(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    crontab = bin_dir / "crontab"
    store = tmp_path / "cron.txt"
    crontab.write_text(f'#!/usr/bin/env bash\nif [ "$1" = -l ]; then cat "{store}" 2>/dev/null; else cat > "{store}"; fi\n')
    crontab.chmod(crontab.stat().st_mode | stat.S_IEXEC)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)}
    for _ in range(2):  # idempotent
        subprocess.run(["bash", str(REPO_ROOT / "scripts" / "install_db_backup_cron.sh")], env=env,
                       check=True, capture_output=True)
    lines = store.read_text().split("\n")
    assert sum("scripts/verify_backup.sh" in line for line in lines) == 1
    assert sum("scripts/backup_db.sh" in line for line in lines) == 1
    assert any(line.startswith("45 3 * * 0 ") for line in lines)
