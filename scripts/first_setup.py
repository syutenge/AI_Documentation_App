"""First-time setup for people who do not use the terminal: create .env with a random session secret and
ask for the first admin password (typed without being shown). Run by setup.bat; safe to run again.

Usage: python -m scripts.first_setup
"""

import getpass
import re
import secrets
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"
PLACEHOLDER = "CHANGE_ME"


def _set(text: str, key: str, value: str) -> str:
    """Set KEY=value in .env text, replacing the existing line."""
    return re.sub(rf"(?m)^{key}=.*$", lambda _: f"{key}={value}", text, count=1)


def _value(text: str, key: str) -> str:
    """Read KEY's value from .env text ('' if missing)."""
    match = re.search(rf"(?m)^{key}=(.*)$", text)
    return match.group(1).strip() if match else ""


def _ask_password() -> str:
    """Ask for the admin password twice, without showing it, until it is acceptable."""
    from subsystems.s2_gateway.auth import password_problem  # Imported here: needs the project on the path.
    while True:
        first = getpass.getpass("Choose a password for the admin account (typing is hidden): ")
        problem = password_problem(first, "admin")
        if problem:
            print(f"  {problem}")
            continue
        if getpass.getpass("Type it again: ") != first:
            print("  The two passwords did not match. Try again.")
            continue
        return first


def main() -> int:
    """Create or complete .env; returns a process exit code."""
    if not ENV_FILE.exists():
        ENV_FILE.write_text(ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        print("Created the settings file (.env).")
    text = ENV_FILE.read_text(encoding="utf-8")
    if PLACEHOLDER in _value(text, "SESSION_SECRET"):
        text = _set(text, "SESSION_SECRET", secrets.token_hex(32))
        print("Generated a random session secret.")
    if PLACEHOLDER in _value(text, "ADMIN_PASSWORD"):
        # Only used to create the first admin on first start; change it in the app afterwards.
        text = _set(text, "ADMIN_PASSWORD", _ask_password())
        print("Saved the admin password. Log in as 'admin' with it.")
    ENV_FILE.write_text(text, encoding="utf-8")
    print("Settings are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
