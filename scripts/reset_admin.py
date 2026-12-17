"""Reset an admin's password from the command line, for when nobody can log in as admin any more.

Run on the server, from the project folder (with the virtual environment active):
    python -m scripts.reset_admin <username>
The password is typed twice without being shown. The account is reactivated if it was deactivated,
its open sessions are ended, and the reset is written to the audit log.
"""

import getpass
import sys

from core.config import settings
from subsystems.s2_gateway.auth import hash_password, password_problem
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.database import init_db
from subsystems.s5_records.models import ROLE_ADMIN


def reset_admin(username: str, new_password: str) -> str:
    """Set a new password for an admin account and return a message saying what happened."""
    user = repo.get_user_by_username(username)
    if user is None or user.role != ROLE_ADMIN:
        raise ValueError(f"There is no admin account called '{username}'.")
    problem = password_problem(new_password, user.username)
    if problem:
        raise ValueError(problem)
    repo.set_password_hash(user.id, hash_password(new_password), must_change_password=False)
    if not user.is_active:
        repo.set_user_active(user.id, True)
    repo.log_action(None, "password_reset_cli", "user", user.id)
    return f"Password for admin '{user.username}' was reset. Other sessions of this account were logged out."


def main() -> int:
    """Ask for the new password twice and reset it; return the process exit code."""
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.reset_admin <admin username>")
        return 2
    init_db(settings.database_path)
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("New password again: "):
        print("The passwords do not match. Nothing was changed.")
        return 1
    try:
        print(reset_admin(sys.argv[1], first))
    except ValueError as error:
        print(f"{error} Nothing was changed.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
