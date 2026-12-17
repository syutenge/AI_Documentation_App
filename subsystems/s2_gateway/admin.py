"""Admin services: the finalized-document library, file downloads, activity log and backups.

Every function checks that the caller is an active admin. Admins see finalized documents only;
chats stay private to their owners (there is deliberately no function here that reads chats).
"""

import logging
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from core.config import settings
from core.errors import AuthError, ExportError
from subsystems.s2_gateway.auth import CurrentUser, require_admin
from subsystems.s2_gateway.orchestrator import SUPPORTED_LANGUAGES
from subsystems.s4_documents.catalog import TEMPLATES, get_template
from subsystems.s4_documents.convert import markdown_to_html
from subsystems.s4_documents.export import download_name, sha256_of
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.backup import create_backup, list_backups
from subsystems.s5_records.database import current_database_path

logger = logging.getLogger("grimoire.admin")

ACTIVITY_LIMIT = 200
DATE_FORMAT = "%Y-%m-%d"

# Plain-language labels for audit log actions.
ACTION_LABELS = {
    "login": "Logged in",
    "login_failed": "Failed login",
    "user_created": "Created a user",
    "user_activated": "Reactivated a user",
    "user_deactivated": "Deactivated a user",
    "password_reset": "Reset a password",
    "password_changed": "Changed own password",
    "password_change_failed": "Wrong current password when changing password",
    "password_reset_cli": "Password reset from the command line",
    "chat_deleted": "Deleted a chat",
    "document_finalized": "Finalized a document",
    "file_downloaded": "Downloaded a file",
    "file_integrity_failed": "File failed its integrity check",
    "backup_created": "Created a backup",
    "admin_created_from_env": "First admin created from .env",
    "logout": "Logged out",
}


@dataclass(frozen=True)
class LibraryRow:
    """One finalized document in the library."""

    id: int
    title: str
    company: str
    topic: str
    template_name: str
    language: str
    author: str
    created: str
    month: str  # e.g. "December 2026", used for grouping.
    version_count: int
    latest: str


@dataclass(frozen=True)
class FileInfo:
    """A downloadable file of one version."""

    id: int
    format: str


@dataclass(frozen=True)
class VersionInfo:
    """One version of a document, with its files."""

    id: int
    version_no: int
    created: str
    author: str
    files: list[FileInfo]


@dataclass(frozen=True)
class FilterOptions:
    """Choices for the library's filter drop-downs."""

    templates: dict[str, str]  # id -> name
    companies: list[str]
    authors: dict[int, str]  # user id -> username
    languages: list[str]


@dataclass(frozen=True)
class ActivityRow:
    """One audit log entry in plain language."""

    when: str
    user: str
    action: str
    detail: str


def _local(moment: datetime) -> datetime:
    """Convert a stored (UTC) time to the computer's local time."""
    return moment.astimezone()


def _parse_day(text: str | None) -> datetime | None:
    """Turn 'YYYY-MM-DD' from the date picker into the start of that day in local time."""
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), DATE_FORMAT).astimezone()
    except ValueError as error:
        raise AuthError(f"'{text}' is not a valid date (use YYYY-MM-DD).") from error


def _usernames() -> dict[int, str]:
    """Map every user id to its username."""
    return {u.id: u.username for u in repo.list_users()}


def filter_options(admin: CurrentUser) -> FilterOptions:
    """Return the values the library's filters can choose from."""
    require_admin(admin)
    return FilterOptions(
        templates={t.id: t.name for t in TEMPLATES},
        companies=repo.distinct_companies(),
        authors=_usernames(),
        languages=list(SUPPORTED_LANGUAGES),
    )


def library(
    admin: CurrentUser,
    search: str = "",
    template_id: str = "",
    company: str = "",
    author_id: int | None = None,
    language: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[LibraryRow]:
    """Return finalized documents matching the filters, newest first. date_to is inclusive."""
    require_admin(admin)
    start, end = _parse_day(date_from), _parse_day(date_to)
    if start and end and end < start:
        raise AuthError("The 'to' date is before the 'from' date.")
    filters = repo.DocumentFilters(
        search=search or "", template_id=template_id or "", company=company or "", author_id=author_id,
        language=language or "", date_from=start, date_to=end + timedelta(days=1) if end else None,
    )
    rows = []
    for item in repo.list_documents(filters):
        doc, created = item.document, _local(item.document.created_at)
        rows.append(LibraryRow(
            id=doc.id, title=doc.title, company=doc.company, topic=doc.topic,
            template_name=get_template(doc.template_id).name, language=doc.language, author=item.author,
            created=f"{created:%d %b %Y %H:%M}", month=f"{created:%B %Y}",
            version_count=item.version_count, latest=f"{_local(item.latest_version_at):%d %b %Y %H:%M}",
        ))
    return rows


def group_by_month(rows: list[LibraryRow]) -> "OrderedDict[str, list[LibraryRow]]":
    """Group library rows by month, keeping newest-first order."""
    groups: OrderedDict[str, list[LibraryRow]] = OrderedDict()
    for row in rows:
        groups.setdefault(row.month, []).append(row)
    return groups


def versions(admin: CurrentUser, document_id: int) -> list[VersionInfo]:
    """Return every version of a document with its downloadable files, newest first."""
    require_admin(admin)
    if repo.get_document(document_id) is None:
        raise AuthError("That document does not exist.")
    names = _usernames()
    return [
        VersionInfo(
            id=v.id, version_no=v.version_no, created=f"{_local(v.created_at):%d %b %Y %H:%M}",
            author=names.get(v.created_by, "unknown"),
            files=[FileInfo(f.id, f.format) for f in repo.export_files_for_version(v.id)],
        )
        for v in repo.versions_for_document(document_id)
    ]


def version_preview(admin: CurrentUser, version_id: int) -> str:
    """Return a finalized version as safe HTML for reading in the browser."""
    require_admin(admin)
    version = repo.get_version(version_id)
    if version is None:
        raise AuthError("That version does not exist.")
    return markdown_to_html(version.content_md)


def file_for_download(admin: CurrentUser, file_id: int) -> tuple[Path, str]:
    """Return the path and download name of an exported file, after checking it has not been altered."""
    require_admin(admin)
    record = repo.get_export_file(file_id)
    if record is None:
        raise ExportError("That file does not exist.")
    root = settings.exports_dir.resolve()
    path = (root / record.file_path).resolve()
    if not path.is_relative_to(root):  # Never serve anything outside the exports folder.
        raise ExportError("That file path is not allowed.", detail=record.file_path)
    if not path.exists():
        raise ExportError("The file is missing from the exports folder. Restore it from a backup.", detail=str(path))
    if sha256_of(path) != record.sha256:
        repo.log_action(admin.id, "file_integrity_failed", "export_file", file_id, record.file_path)
        raise ExportError("This file has been changed since it was finalized, so it was not downloaded. "
                          "Restore it from a backup.", detail=record.file_path)
    version = repo.get_version(record.version_id)
    document = repo.get_document(version.document_id)
    repo.log_action(admin.id, "file_downloaded", "export_file", file_id, record.file_path)
    return path, download_name(document.title, version.version_no, _local(version.created_at), record.format)


def activity(admin: CurrentUser, limit: int = ACTIVITY_LIMIT) -> list[ActivityRow]:
    """Return recent audit log entries in plain language, newest first."""
    require_admin(admin)
    names = _usernames()
    return [
        ActivityRow(
            when=f"{_local(e.created_at):%d %b %Y %H:%M}",
            user=names.get(e.user_id, "-") if e.user_id else "-",
            action=ACTION_LABELS.get(e.action, e.action),
            # For actions on an account, name the account (e.g. "demo.user (role=user)").
            detail=(f"{names.get(e.target_id, '?')}" + (f" ({e.detail})" if e.detail else ""))
            if e.target_type == "user" and e.target_id else e.detail,
        )
        for e in repo.recent_audit_entries(limit)
    ]


def backup_now(admin: CurrentUser) -> str:
    """Create a backup of the database and exported files; return a message for the admin."""
    require_admin(admin)
    try:
        result = create_backup(current_database_path(), settings.exports_dir, settings.backups_dir)
    except (OSError, RuntimeError) as error:
        logger.exception("Backup failed")
        raise ExportError("The backup could not be created. Check that there is enough disk space.",
                          detail=repr(error)) from error
    repo.log_action(admin.id, "backup_created", "backup", None, result.folder.name)
    return (f"Backup created: {result.folder.name} "
            f"(database {result.database_bytes / 1024:.0f} KB, {result.export_files} exported files).")


def recent_backups(admin: CurrentUser) -> list[str]:
    """Return the names of existing backups, newest first."""
    require_admin(admin)
    return [p.name for p in list_backups(settings.backups_dir)]
