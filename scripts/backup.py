"""Back up Grimoire's database and exported files.

Run from the project root (safe while the app is running):  python -m scripts.backup
Schedule it daily with Windows Task Scheduler for regular backups. The newest 10 are kept.
"""

import sys

from core.config import settings
from subsystems.s5_records.backup import create_backup


def main() -> int:
    """Create one backup and print where it went; return a non-zero exit code on failure."""
    try:
        result = create_backup(settings.database_path, settings.exports_dir, settings.backups_dir)
    except (OSError, RuntimeError) as error:
        print(f"Backup failed: {error}")
        return 1
    print(f"Backup created: {result.folder}")
    print(f"  database: {result.database_bytes / 1024:.0f} KB, exported files: {result.export_files}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
