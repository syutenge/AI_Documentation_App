"""Admin services: the finalized-document library, dashboard, downloads, Excel exports, activity log and backups.

Every function checks that the caller is an active admin. Admins see finalized documents only;
chats stay private to their owners (there is deliberately no function here that reads chats).
"""

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from core.config import settings
from core.errors import AuthError, ExportError, NotFoundError
from subsystems.s2_gateway import library as lib
from subsystems.s2_gateway.auth import CurrentUser, require_admin
from subsystems.s2_gateway.library import FileInfo, LibraryRow, VersionInfo, group_by_month  # noqa: F401 (used by the page)
from subsystems.s2_gateway.orchestrator import SUPPORTED_LANGUAGES
from subsystems.s2_gateway import templates
from subsystems.s4_documents.spreadsheet import table_to_xlsx
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.backup import create_backup, list_backups
from subsystems.s5_records.database import current_database_path

logger = logging.getLogger("grimoire.admin")

ACTIVITY_LIMIT = 200
ACTIVITY_EXPORT_LIMIT = 5000
DASHBOARD_MONTHS = 12
DASHBOARD_TOP = 8  # Longest list of types or authors shown; the rest are added up as "Others".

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
    "new_version_started": "Started a new version of a document",
    "file_downloaded": "Downloaded a file",
    "file_integrity_failed": "File failed its integrity check",
    "library_exported": "Exported a document list to Excel",
    "activity_exported": "Exported the activity log to Excel",
    "backup_created": "Created a backup",
    "settings_changed": "Changed settings",
    "template_created": "Created a template",
    "template_sample_read": "Read a sample document for a new template",
    "template_changed": "Changed a template",
    "template_switched_on": "Switched a template on",
    "template_switched_off": "Switched a template off",
    "logo_changed": "Changed the logo",
    "example_status_changed": "Changed whether a document is used as an example",
    "api_token_issued": "Logged in to the API",
    "api_token_revoked": "Logged out of the API",
    "admin_created_from_env": "First admin created from .env",
    "logout": "Logged out",
}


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


@dataclass(frozen=True)
class Dashboard:
    """Totals and counts for the admin dashboard."""

    total_documents: int
    total_versions: int
    active_users: int
    this_month: int
    per_month: list[tuple[str, int]]  # Oldest first, e.g. ("Dec 2026", 4); always DASHBOARD_MONTHS entries.
    by_type: list[tuple[str, int]]  # Most used first.
    by_author: list[tuple[str, int]]
    by_language: list[tuple[str, int]]


def filter_options(admin: CurrentUser) -> FilterOptions:
    """Return the values the library's filters can choose from."""
    require_admin(admin)
    return FilterOptions(
        templates={r.template.id: r.template.name for r in templates.admin_list(admin)},
        companies=repo.distinct_companies(),
        authors=lib.usernames(),
        languages=list(SUPPORTED_LANGUAGES),
    )


def library(admin: CurrentUser, search: str = "", template_id: str = "", company: str = "",
            author_id: int | None = None, language: str = "", date_from: str | None = None,
            date_to: str | None = None) -> list[LibraryRow]:
    """Return finalized documents of every user matching the filters, newest first. date_to is inclusive."""
    require_admin(admin)
    return lib.rows(search, template_id, company, author_id, language, date_from, date_to)


def library_xlsx(admin: CurrentUser, **filters) -> tuple[bytes, str]:
    """Return the filtered library as an Excel file and its download name."""
    items = library(admin, **filters)
    stamp = datetime.now()
    data = table_to_xlsx("Documents", lib.LIBRARY_HEADERS, lib.library_table(items),
                         note=f"Grimoire document library, exported {stamp:%d %b %Y %H:%M} by {admin.username}. "
                              f"{len(items)} document(s).")
    repo.log_action(admin.id, "library_exported", "document", None, f"{len(items)} rows")
    return data, f"Grimoire_documents_{stamp:%Y%m%d_%H%M}.xlsx"


def versions(admin: CurrentUser, document_id: int) -> list[VersionInfo]:
    """Return every version of a document with its downloadable files, newest first."""
    require_admin(admin)
    if repo.get_document(document_id) is None:
        raise NotFoundError("That document does not exist.")
    return lib.versions_of(document_id)


def version_preview(admin: CurrentUser, version_id: int) -> str:
    """Return a finalized version as safe HTML for reading in the browser."""
    require_admin(admin)
    return lib.preview_html(version_id)


def version_text(admin: CurrentUser, version_id: int) -> lib.VersionText:
    """Return the Markdown text of any finalized version."""
    require_admin(admin)
    return lib.version_text(version_id)


def file_for_download(admin: CurrentUser, file_id: int):
    """Return the path and download name of an exported file, after checking it has not been altered."""
    require_admin(admin)
    return lib.checked_file(admin.id, file_id, settings.exports_dir)


EXAMPLE_CHOICES = {
    "": "Author's own drafts only (default)",
    "shared": "Shared example for everyone",
    "excluded": "Never use as an example",
}


def set_example_status(admin: CurrentUser, document_id: int, status: str) -> None:
    """Choose whether a finalized document may guide everyone's drafts, only its author's, or nobody's."""
    require_admin(admin)
    if status not in EXAMPLE_CHOICES:
        raise AuthError("Unknown example setting.")
    if repo.get_document(document_id) is None:
        raise NotFoundError("That document does not exist.")
    repo.set_example_status(document_id, status or None, admin.id)
    repo.log_action(admin.id, "example_status_changed", "document", document_id, status or "default")


def _ranked(counts: Counter) -> list[tuple[str, int]]:
    """Most common first; anything past DASHBOARD_TOP is added up as 'Others'."""
    ranked = counts.most_common()
    if len(ranked) <= DASHBOARD_TOP:
        return ranked
    head = ranked[:DASHBOARD_TOP - 1]
    return head + [("Others", sum(n for _, n in ranked[DASHBOARD_TOP - 1:]))]


def dashboard(admin: CurrentUser, today: datetime | None = None) -> Dashboard:
    """Count finalized documents per month, type, author and language for the dashboard."""
    require_admin(admin)
    today = (today or datetime.now()).astimezone()
    facts = repo.document_facts()
    names = lib.usernames()
    months: list[tuple[int, int]] = []
    year, month = today.year, today.month
    for _ in range(DASHBOARD_MONTHS):
        months.append((year, month))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    per_month = Counter()
    for fact in facts:
        created = lib.local(fact.created_at)
        per_month[(created.year, created.month)] += 1
    return Dashboard(
        total_documents=len(facts),
        total_versions=repo.count_versions(),
        active_users=sum(1 for u in repo.list_users() if u.is_active),
        this_month=per_month[(today.year, today.month)],
        per_month=[(f"{datetime(y, m, 1):%b %Y}", per_month[(y, m)]) for y, m in months],
        by_type=_ranked(Counter(templates.get(f.template_id).name for f in facts)),
        by_author=_ranked(Counter(names.get(f.user_id, "unknown") for f in facts)),
        by_language=_ranked(Counter(f.language for f in facts)),
    )


def activity(admin: CurrentUser, limit: int = ACTIVITY_LIMIT) -> list[ActivityRow]:
    """Return recent audit log entries in plain language, newest first."""
    require_admin(admin)
    names = lib.usernames()
    return [
        ActivityRow(
            when=f"{lib.local(e.created_at):%d %b %Y %H:%M}",
            user=names.get(e.user_id, "-") if e.user_id else "-",
            action=ACTION_LABELS.get(e.action, e.action),
            # For actions on an account, name the account (e.g. "demo.user (role=user)").
            detail=(f"{names.get(e.target_id, '?')}" + (f" ({e.detail})" if e.detail else ""))
            if e.target_type == "user" and e.target_id else e.detail,
        )
        for e in repo.recent_audit_entries(limit)
    ]


def activity_xlsx(admin: CurrentUser) -> tuple[bytes, str]:
    """Return the activity log (newest first) as an Excel file and its download name."""
    entries = activity(admin, ACTIVITY_EXPORT_LIMIT)
    stamp = datetime.now()
    data = table_to_xlsx("Activity", ["When", "User", "Action", "Detail"],
                         [[e.when, e.user, e.action, e.detail] for e in entries],
                         note=f"Grimoire activity log, exported {stamp:%d %b %Y %H:%M} by {admin.username}. "
                              f"Newest {len(entries)} entries.")
    repo.log_action(admin.id, "activity_exported", "audit_log", None, f"{len(entries)} rows")
    return data, f"Grimoire_activity_{stamp:%Y%m%d_%H%M}.xlsx"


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
