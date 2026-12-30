#!/usr/bin/env python3
"""Generate an AUTH_PASSWORD hash for .env.

Usage: python scripts/hash_password.py
Prompts for the password (not read from argv/env, so it never lands in
shell history or a process listing) and prints a pbkdf2_sha256$... string
to paste into AUTH_PASSWORD.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import hash_password


def main() -> None:
    password = getpass.getpass("Password to hash: ")
    if not password:
        print("No password entered.", file=sys.stderr)
        sys.exit(1)
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("Passwords did not match.", file=sys.stderr)
        sys.exit(1)
    hashed = hash_password(password)
    print(f"Hash: {hashed}")
    print()
    print("Paste this line into .env (docker compose interpolates bare '$' in")
    print("env_file values, so every '$' must be doubled or the hash gets silently")
    print("truncated):")
    print(f"AUTH_PASSWORD={hashed.replace('$', '$$')}")


if __name__ == "__main__":
    main()
