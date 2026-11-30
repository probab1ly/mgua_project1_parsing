"""Create or replace an AI Regulation Monitor account without exposing its password."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import secrets
from pathlib import Path


def password_hash(password: str, iterations: int = 310_000) -> str:
    salt = secrets.token_urlsafe(18)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an AI Regulation Monitor account.")
    parser.add_argument("username", help="Login name")
    parser.add_argument("--role", choices=("viewer", "operator", "admin"), default="viewer")
    parser.add_argument("--file", default="data/users.json", help="Path to users.json")
    args = parser.parse_args()
    username = args.username.strip()
    if not username or len(username) > 128:
        parser.error("Username must contain 1 to 128 characters")

    password = getpass.getpass("Password: ")
    confirmation = getpass.getpass("Repeat password: ")
    if password != confirmation:
        parser.error("Passwords do not match")
    if len(password) < 12:
        parser.error("Use a password of at least 12 characters")

    path = Path(args.file)
    data = {"users": {}}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            parser.error(f"Cannot read {path}: {exc}")
    users = data.setdefault("users", {})
    if not isinstance(users, dict):
        parser.error("users.json has an invalid users field")
    users[username] = {"password_hash": password_hash(password), "role": args.role}

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    print(f"Account {username!r} with role {args.role!r} was saved to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
