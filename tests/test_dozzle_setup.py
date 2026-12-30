import json
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.setup_dozzle_auth import generate_users, save_users


HASHED_USERS = 'users:\n  admin:\n    password: "$2a$11$test-hash"\n    roles: none\n'


def test_generator_keeps_password_out_of_arguments(monkeypatch, tmp_path):
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout=json.dumps({"services": {"dozzle": {"image": "test-image"}}})
                               if len(calls) == 1 else HASHED_USERS)
    monkeypatch.setattr(subprocess, "run", run)
    password = "test-password-only"
    assert generate_users("admin", password, tmp_path) == HASHED_USERS
    assert password not in " ".join(calls[1][0])
    assert calls[1][1]["input"] == password + "\n"
    assert calls[1][0][-2:] == ["--user-roles", "none"]


@pytest.mark.parametrize("username,password", [
    ("--malicious-option", "long-test-password"), ("admin", "short"),
    ("admin", "x" * 73), ("admin", "long-test-password\n"),
])
def test_invalid_credentials_do_not_invoke_docker(monkeypatch, username, password):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Docker must not run"))
    with pytest.raises(ValueError):
        generate_users(username, password)


def test_credentials_are_private_and_not_overwritten(tmp_path):
    destination = tmp_path / "secrets/dozzle/users.yml"
    save_users(destination, HASHED_USERS)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        save_users(destination, "replacement")
    assert destination.read_text() == HASHED_USERS
    save_users(destination, "replacement", replace=True)
    assert destination.read_text() == "replacement"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert list(destination.parent.glob(".users-*")) == []
