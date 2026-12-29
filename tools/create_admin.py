"""Create the first administrator.

Usage, from the project root:  python tools/create_admin.py

The password is typed without being shown and is stored only as a hash.
"""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import accounts  # noqa: E402


def main() -> int:
    username = input("User name: ")
    password = getpass.getpass("Password (not shown): ")
    if password != getpass.getpass("Repeat the password: "):
        print("The passwords are not the same.")
        return 1
    try:
        engine = accounts.create_app_engine()
        accounts.create_user(engine, username, password, "admin")
        accounts.add_audit(engine, username.strip().lower(), "user created", "with create_admin.py")
    except accounts.AccountError as error:
        print(error)
        return 1
    print("The administrator is created. Set APP_AUTH_ENABLED=true in .env and start the app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
