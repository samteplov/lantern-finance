"""scripts/backup_db.sh: only verified dumps are kept, failures never evict good backups.

Runs the real script with a fake `docker` first on PATH, so no Docker or Postgres
is needed. The fake's behaviour is selected with FAKE_DB / FAKE_DUMP.
"""
import gzip
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "backup_db.sh"
MARKER = "-- PostgreSQL database dump complete"

pytestmark = pytest.mark.skipif(
    not (shutil.which("bash") and shutil.which("gzip")), reason="needs bash and gzip"
)

FAKE_DOCKER = r"""#!/usr/bin/env bash
# Fake `docker compose ...` for backup_db.sh tests.
args="$*"
case "$args" in
  "compose ps --status running --services")
    if [ "${FAKE_DB:-running}" = running ]; then printf 'app\ndb\nworker\n'; else printf 'app\n'; fi
    exit 0 ;;
  "compose ps db --status running")
    # The form older script versions used: real Compose exits 0 even with no match.
    echo "NAME IMAGE SERVICE STATUS"
    [ "${FAKE_DB:-running}" = running ] && echo "finance-tracker-db-1 postgres:16-alpine db Up"
    exit 0 ;;
  "compose exec -T db "*)
    body() { head -c 3000 /dev/urandom | base64; }
    case "${FAKE_DUMP:-ok}" in
      ok)         echo "-- PostgreSQL database dump"; body; echo ""; echo "-- PostgreSQL database dump complete"; echo "" ;;
      unrestrict) echo "-- PostgreSQL database dump"; body; echo "-- PostgreSQL database dump complete"; echo ""; echo '\unrestrict AbC123'; echo "" ;;
      nomarker)   echo "-- PostgreSQL database dump"; body ;;
      fail)       echo "-- PostgreSQL database dump"; body; echo "pg_dump: error: connection lost" >&2; exit 1 ;;
      tiny)       echo "-- PostgreSQL database dump complete" ;;
    esac
    exit 0 ;;
esac
echo "fake docker: unexpected args: $args" >&2
exit 99
"""


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    base = tmp_path / "backups"
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "BACKUP_BASE_DIR": str(base),
        "WEEKLY_BACKUP_DAY": "0",  # never a weekday number, so no weekly copy by default
    }


def run(env, **extra):
    return subprocess.run(
        ["bash", str(SCRIPT)], env={**env, **extra}, capture_output=True, text=True, timeout=60, check=False
    )


def daily(env) -> Path:
    return Path(env["BACKUP_BASE_DIR"]) / "daily"


def seed_existing(env, count=7) -> list[Path]:
    """Pre-existing good dumps, oldest first, with distinct past mtimes."""
    d = daily(env)
    d.mkdir(parents=True, exist_ok=True)
    files = []
    now = time.time()
    for i in range(count):
        f = d / f"finance_tracker_2026-11-{20 + i:02d}_021501.sql.gz"
        f.write_bytes(gzip.compress(f"old {i}\n{MARKER}\n".encode()))
        mtime = now - (count - i) * 86400
        os.utime(f, (mtime, mtime))
        files.append(f)
    return files


def dumps(env) -> list[Path]:
    return sorted(daily(env).glob("*.sql.gz"))


def partials(env) -> list[Path]:
    return sorted(daily(env).glob("*.partial"))


def test_success_creates_one_verified_dump(env):
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    [dump] = dumps(env)
    assert dump.stat().st_mode & 0o777 == 0o600   # the whole database: owner only
    assert MARKER in gzip.decompress(dump.read_bytes()).decode()
    assert not partials(env)
    assert "Verified backup" in result.stdout


def test_unrestrict_line_after_marker_is_accepted(env):
    # Newer pg_dump appends "\unrestrict <token>" after the completion comment.
    result = run(env, FAKE_DUMP="unrestrict")
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(dumps(env)) == 1


@pytest.mark.parametrize(
    "mode, message",
    [
        ("fail", "pg_dump failed"),
        ("nomarker", "no pg_dump completion marker"),
        ("tiny", "minimum 1024"),
    ],
)
def test_failed_dump_never_evicts_good_backups(env, mode, message):
    existing = seed_existing(env)
    result = run(env, FAKE_DUMP=mode)
    assert result.returncode != 0
    assert message in result.stdout
    assert dumps(env) == existing, "a failed run must not add or prune any backup"
    assert not partials(env)


def test_good_run_after_seven_backups_prunes_only_the_oldest(env):
    existing = seed_existing(env)
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    remaining = dumps(env)
    assert len(remaining) == 7
    assert existing[0] not in remaining
    assert set(existing[1:]) <= set(remaining)


def test_db_not_running_writes_nothing(env):
    existing = seed_existing(env)
    result = run(env, FAKE_DB="stopped")
    assert result.returncode == 1
    assert "db container is not running" in result.stdout
    assert dumps(env) == existing
    assert not partials(env)


def test_stale_partial_is_cleaned_and_never_counted(env):
    existing = seed_existing(env)
    stale = daily(env) / "finance_tracker_2026-11-01_021501.sql.gz.partial"
    stale.write_bytes(b"half a dump")
    old = time.time() - 2 * 3600
    os.utime(stale, (old, old))
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not stale.exists()
    assert len(dumps(env)) == 7
    assert set(existing[1:]) <= set(dumps(env))


def test_weekly_copy_is_made_from_the_verified_dump(env):
    today = subprocess.run(["date", "+%u"], capture_output=True, text=True, check=True).stdout.strip()
    result = run(env, WEEKLY_BACKUP_DAY=today)
    assert result.returncode == 0, result.stdout + result.stderr
    [weekly] = (Path(env["BACKUP_BASE_DIR"]) / "weekly").glob("*.sql.gz")
    [dump] = dumps(env)
    assert weekly.read_bytes() == dump.read_bytes()


def test_weekly_copy_skipped_when_dump_fails(env):
    today = subprocess.run(["date", "+%u"], capture_output=True, text=True, check=True).stdout.strip()
    result = run(env, WEEKLY_BACKUP_DAY=today, FAKE_DUMP="nomarker")
    assert result.returncode != 0
    assert not list((Path(env["BACKUP_BASE_DIR"]) / "weekly").glob("*.sql.gz"))


def test_older_world_readable_dumps_are_locked_down(env):
    [old] = seed_existing(env, count=1)
    old.chmod(0o644)
    daily(env).chmod(0o755)
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert old.stat().st_mode & 0o777 == 0o600
    assert daily(env).stat().st_mode & 0o077 == 0


def test_a_failed_permission_tidy_up_does_not_stop_the_backup(env):
    """A file the cron user can't chmod (left by a sudo run) must not cost a night's dump."""
    fake_chmod = Path(env["PATH"].split(os.pathsep)[0]) / "chmod"
    fake_chmod.write_text("#!/bin/sh\necho 'chmod: Operation not permitted' >&2\nexit 1\n")
    fake_chmod.chmod(0o755)
    result = run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert dumps(env)
    assert "couldn't make every file" in result.stderr
