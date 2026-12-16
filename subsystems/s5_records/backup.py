"""Backups: a consistent copy of the database plus every exported file, in a timestamped folder.

The database is copied with SQLite's backup API, which is safe while the app is running
(copying the .db file directly can produce a corrupted copy if a write happens at the same time).
"""

import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Keep this many most recent backups; older ones are removed automatically.
KEEP_BACKUPS = 10
BACKUP_PREFIX = "grimoire_backup_"


@dataclass(frozen=True)
class BackupResult:
    """Where the backup was written and what it contains."""

    folder: Path
    database_bytes: int
    export_files: int


def _check_integrity(database: Path) -> None:
    """Make sure the copied database opens and passes SQLite's own integrity check."""
    connection = sqlite3.connect(database)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()
    if result != "ok":
        raise RuntimeError(f"Backup database failed its integrity check: {result}")


def create_backup(database: Path, exports_dir: Path, backups_dir: Path, keep: int = KEEP_BACKUPS) -> BackupResult:
    """Copy the database (safely, while live) and the exports folder into backups/grimoire_backup_<time>/."""
    if not database.exists():
        raise FileNotFoundError(f"Database not found: {database}")
    folder = backups_dir / f"{BACKUP_PREFIX}{datetime.now():%Y%m%d_%H%M%S}"
    counter = 2
    while folder.exists():  # Two backups in the same second.
        folder = folder.with_name(f"{folder.name}_{counter}")
        counter += 1
    folder.mkdir(parents=True)

    target = folder / database.name
    source_connection = sqlite3.connect(database)
    target_connection = sqlite3.connect(target)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()
    _check_integrity(target)

    copied = 0
    if exports_dir.exists():
        shutil.copytree(exports_dir, folder / "exports")
        copied = sum(1 for p in (folder / "exports").rglob("*") if p.is_file())

    _remove_old_backups(backups_dir, keep)
    return BackupResult(folder=folder, database_bytes=target.stat().st_size, export_files=copied)


def _remove_old_backups(backups_dir: Path, keep: int) -> None:
    """Delete the oldest backup folders beyond the newest `keep`."""
    backups = sorted((p for p in backups_dir.glob(f"{BACKUP_PREFIX}*") if p.is_dir()), key=lambda p: p.name)
    for old in backups[:-keep] if keep > 0 else []:
        shutil.rmtree(old, ignore_errors=True)


def list_backups(backups_dir: Path) -> list[Path]:
    """Return existing backup folders, newest first."""
    if not backups_dir.exists():
        return []
    return sorted((p for p in backups_dir.glob(f"{BACKUP_PREFIX}*") if p.is_dir()), key=lambda p: p.name, reverse=True)
