"""Reset Grimoire to a fresh start: delete every account, chat, finalized document, exported file and setting.

Run from the project root with Grimoire stopped:  python -m scripts.reset_data
It asks you to type RESET, then makes a backup first (in data/backups/, which is kept) so a reset can be undone.
On the next start, Grimoire creates a new empty database and the admin account from .env.

Kept: .env (settings and the admin password), the backups folder, templates and logo files that are part of the
app itself (assets/), and the evaluation results.
"""

import shutil
import socket
import sqlite3
import sys
from pathlib import Path

from core.config import PROJECT_ROOT, settings
from subsystems.s5_records.backup import create_backup

CONFIRM_WORD = "RESET"
# Server-side login sessions. They remember a user id; after a reset that id belongs to a new account, so an old
# browser could otherwise be let in as someone else.
SESSION_FOLDER = PROJECT_ROOT / ".nicegui"
COUNTED_TABLES = {"users": "accounts", "chats": "chats", "messages": "chat messages", "documents": "finalized documents",
                  "document_versions": "document versions", "export_files": "exported files", "audit_log": "activity log entries"}


def app_is_running() -> bool:
    """True if something is answering on Grimoire's port, i.e. the app is still running."""
    host = "127.0.0.1" if settings.app_host in ("0.0.0.0", "::", "") else settings.app_host
    try:
        with socket.create_connection((host, settings.app_port), timeout=1):
            return True
    except OSError:
        return False


def counts(database: Path) -> dict[str, int]:
    """How many rows each table holds, read without changing anything; empty if there is no database."""
    if not database.exists():
        return {}
    found: dict[str, int] = {}
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        for table, label in COUNTED_TABLES.items():
            try:
                found[label] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                continue  # A table from a newer version may not exist yet.
    finally:
        connection.close()
    return found


def targets() -> list[Path]:
    """Every file and folder the reset deletes (those that exist)."""
    database = settings.database_path
    paths = [database, database.with_name(database.name + "-wal"), database.with_name(database.name + "-shm"),
             settings.exports_dir, settings.uploads_dir, settings.data_dir / "branding", SESSION_FOLDER]
    return [path for path in paths if path.exists()]


def delete(path: Path) -> None:
    """Delete one file or folder."""
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def main() -> int:
    """Show what will be deleted, ask for confirmation, back up, then delete; returns the exit code."""
    if app_is_running():
        print(f"Grimoire is still running (port {settings.app_port}). Close its window first, then run the reset again.")
        return 1
    found = targets()
    if not found:
        print("There is nothing to reset: Grimoire has no saved data yet.")
        return 0
    print("This deletes ALL of Grimoire's saved data:")
    for label, number in counts(settings.database_path).items():
        print(f"  - {number} {label}")
    print("  - every exported DOCX and PDF, uploaded file, custom logo and login session")
    print("\nKept: your .env settings, the backups folder and the app's own files.")
    print("A backup is made first, in data/backups/, so this can be undone.\n")
    answer = input(f"Type {CONFIRM_WORD} to delete everything, or press Enter to cancel: ").strip()
    if answer != CONFIRM_WORD:
        print("Cancelled. Nothing was deleted.")
        return 0
    if settings.database_path.exists():
        try:
            backup = create_backup(settings.database_path, settings.exports_dir, settings.backups_dir)
        except (OSError, RuntimeError) as error:
            print(f"The backup failed ({error}), so nothing was deleted.")
            return 1
        print(f"Backup made: {backup.folder}")
    failed = []
    for path in found:
        try:
            delete(path)
        except OSError as error:
            failed.append(f"{path} ({error.strerror or error})")
    if failed:
        print("Some items could not be deleted (is Grimoire or a file from it still open?):")
        print("\n".join(f"  - {item}" for item in failed))
        return 1
    print("\nGrimoire has been reset. Start it again and log in with the admin account from .env.")
    print("To bring the old data back, copy grimoire.db and the exports folder from the backup into data/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
