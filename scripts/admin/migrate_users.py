"""Convert legacy TechRegulation Monitor users.json records to explicit roles.

Usage:
    python scripts/admin/migrate_users.py --admin adm24

The command never prints password hashes. Make a backup of the data directory
before running it on a production server.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


VALID_ROLES = {"viewer", "operator", "admin"}


def atomic_write(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Assign explicit application roles to existing users.")
    parser.add_argument("--file", default="data/users.json", help="Path to users.json")
    parser.add_argument("--admin", required=True, help="Existing username that will receive the admin role")
    parser.add_argument("--default-role", choices=("viewer", "operator"), default="operator")
    args = parser.parse_args()

    path = Path(args.file)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        users = data.get("users", {})
    except (OSError, ValueError, AttributeError) as exc:
        parser.error(f"Cannot read {path}: {exc}")
    if not isinstance(users, dict) or args.admin not in users:
        parser.error("The specified --admin username is not present in users.json")

    migrated = {}
    for username, record in users.items():
        if isinstance(record, dict):
            password_hash = str(record.get("password_hash", ""))
            role = str(record.get("role", args.default_role)).lower()
        else:
            password_hash = str(record)
            role = args.default_role
        if not password_hash.startswith("pbkdf2_sha256$"):
            parser.error(f"User {username!r} does not contain a supported password hash")
        migrated[str(username)] = {
            "password_hash": password_hash,
            "role": "admin" if username == args.admin else role if role in VALID_ROLES else args.default_role,
        }

    atomic_write(path, {"users": migrated})
    print(f"Migrated {len(migrated)} account(s). Administrator: {args.admin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
