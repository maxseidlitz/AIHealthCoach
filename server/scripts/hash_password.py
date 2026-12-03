"""Create the Argon2 hash for ``APP_PASSWORD_HASH`` (docs/setup-login.md).

Usage (from ``server/``)::

    python -m scripts.hash_password

The password is read with ``getpass`` (no echo, never an argument); only the hash is printed.
Argon2id with the library defaults: https://argon2-cffi.readthedocs.io/en/stable/api.html
"""

from __future__ import annotations

import getpass
import sys

from argon2 import PasswordHasher

MIN_LENGTH = 12


def main() -> int:
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat: ") != password:
        print("Passwords differ.", file=sys.stderr)
        return 1
    if len(password) < MIN_LENGTH:
        print(f"Use at least {MIN_LENGTH} characters.", file=sys.stderr)
        return 1
    print(PasswordHasher().hash(password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
