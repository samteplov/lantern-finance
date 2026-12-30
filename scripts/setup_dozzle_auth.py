#!/usr/bin/env python3
"""Generate Dozzle credentials locally without exposing passwords in argv or Git."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def generate_users(username: str, password: str, repo: Path = ROOT) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", username):
        raise ValueError("Use a username of 1–64 letters, digits, dots, underscores or hyphens.")
    if (len(password) < 12 or len(password.encode()) > 72
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in password)):
        raise ValueError("Use at least 12 characters, at most 72 UTF-8 bytes, and no control characters.")
    try:
        # Use the exact image selected by Compose, rather than a separate latest
        # image. Capture config privately: it may contain other service secrets.
        config = subprocess.run(
            ["docker", "compose", "config", "--format", "json"],
            cwd=repo, capture_output=True, text=True, check=True,
        )
        image = json.loads(config.stdout)["services"]["dozzle"]["image"]
        result = subprocess.run(
            ["docker", "run", "--rm", "-i", image, "generate", username,
             "--user-roles", "none"],
            input=password + "\n", capture_output=True, text=True, check=True,
        )
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError):
        raise RuntimeError("Credential generation failed. Check Docker access and pull the configured Dozzle image.") from None
    output = result.stdout
    if (not output.startswith("users:")
            or not re.search(r"password:\s*['\"]?\$2[aby]\$", output)
            or password in output):
        raise RuntimeError("Dozzle did not return the expected hashed credentials; nothing was saved.")
    return output


def save_users(destination: Path, content: str, *, replace: bool = False) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".users-", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        # mkstemp creates a 0600 file. Link refuses to overwrite even if another
        # setup process created credentials while this process was prompting.
        if replace:
            os.replace(temporary, destination)
        else:
            os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", default="admin")
    parser.add_argument("--replace", action="store_true", help="Replace existing credentials (password rotation)")
    args = parser.parse_args()
    destination = ROOT / "secrets/dozzle/users.yml"
    if destination.exists() and not args.replace:
        parser.exit(1, "Credentials already exist; use --replace only to rotate them.\n")
    password = getpass.getpass("New Dozzle password: ")
    if password != getpass.getpass("Confirm password: "):
        parser.exit(1, "Passwords do not match; nothing was changed.\n")
    os.umask(0o077)
    try:
        content = generate_users(args.username, password)
        save_users(destination, content, replace=args.replace)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved hashed credentials to {destination}")
    print("Recreate Dozzle to load the file: docker compose up -d --no-deps --force-recreate dozzle")


if __name__ == "__main__":
    main()
