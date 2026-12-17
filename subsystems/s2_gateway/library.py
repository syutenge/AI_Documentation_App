"""Shared code for browsing finalized records, used by the admin library and the user's "My documents".

These helpers do not check permissions themselves: admin.py checks the caller is an admin, and
records.py limits a user to their own documents, before calling them.
"""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from core.errors import AuthError, ExportError, NotFoundError
from subsystems.s2_gateway import templates
from subsystems.s4_documents.convert import markdown_to_html
from subsystems.s4_documents.export import download_name, sha256_of
from subsystems.s5_records import repositories as repo

DATE_FORMAT = "%Y-%m-%d"


@dataclass(frozen=True)
class LibraryRow:
    """One finalized document in a list."""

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
    example_status: str = ""  # "shared", "excluded" or "" (used only for its author's drafts).
    template_id: str = ""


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


def local(moment: datetime) -> datetime:
    """Convert a stored (UTC) time to the computer's local time."""
    return moment.astimezone()


def parse_day(text: str | None) -> datetime | None:
    """Turn 'YYYY-MM-DD' from the date picker into the start of that day in local time."""
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), DATE_FORMAT).astimezone()
    except ValueError as error:
        raise AuthError(f"'{text}' is not a valid date (use YYYY-MM-DD).") from error


def usernames() -> dict[int, str]:
    """Map every user id to its username."""
    return {u.id: u.username for u in repo.list_users()}


def rows(search: str = "", template_id: str = "", company: str = "", author_id: int | None = None,
         language: str = "", date_from: str | None = None, date_to: str | None = None) -> list[LibraryRow]:
    """Return finalized documents matching the filters, newest first. date_to is inclusive."""
    start, end = parse_day(date_from), parse_day(date_to)
    if start and end and end < start:
        raise AuthError("The 'to' date is before the 'from' date.")
    filters = repo.DocumentFilters(
        search=search or "", template_id=template_id or "", company=company or "", author_id=author_id,
        language=language or "", date_from=start, date_to=end + timedelta(days=1) if end else None,
    )
    result = []
    statuses = repo.example_statuses()
    for item in repo.list_documents(filters):
        doc, created = item.document, local(item.document.created_at)
        result.append(LibraryRow(
            id=doc.id, title=doc.title, company=doc.company, topic=doc.topic,
            template_name=templates.get(doc.template_id).name, language=doc.language, author=item.author,
            created=f"{created:%d %b %Y %H:%M}", month=f"{created:%B %Y}",
            version_count=item.version_count, latest=f"{local(item.latest_version_at):%d %b %Y %H:%M}",
            example_status=statuses.get(doc.id, ""),
            template_id=doc.template_id,
        ))
    return result


def group_by_month(items: list[LibraryRow]) -> "OrderedDict[str, list[LibraryRow]]":
    """Group library rows by month, keeping newest-first order."""
    groups: OrderedDict[str, list[LibraryRow]] = OrderedDict()
    for row in items:
        groups.setdefault(row.month, []).append(row)
    return groups


def versions_of(document_id: int) -> list[VersionInfo]:
    """Return every version of a document with its downloadable files, newest first."""
    names = usernames()
    return [
        VersionInfo(
            id=v.id, version_no=v.version_no, created=f"{local(v.created_at):%d %b %Y %H:%M}",
            author=names.get(v.created_by, "unknown"),
            files=[FileInfo(f.id, f.format) for f in repo.export_files_for_version(v.id)],
        )
        for v in repo.versions_for_document(document_id)
    ]


@dataclass(frozen=True)
class VersionText:
    """The full text of one finalized version (Markdown)."""

    id: int
    document_id: int
    version_no: int
    created: str
    content_md: str


def version_text(version_id: int) -> VersionText:
    """Return one finalized version's Markdown text."""
    version = repo.get_version(version_id)
    if version is None:
        raise NotFoundError("That version does not exist.")
    return VersionText(version.id, version.document_id, version.version_no,
                       local(version.created_at).isoformat(timespec="seconds"), version.content_md)


def preview_html(version_id: int) -> str:
    """Return a finalized version as safe HTML for reading in the browser."""
    version = repo.get_version(version_id)
    if version is None:
        raise NotFoundError("That version does not exist.")
    return markdown_to_html(version.content_md)


def document_of_file(file_id: int) -> int:
    """Return the id of the document an exported file belongs to."""
    record = repo.get_export_file(file_id)
    version = repo.get_version(record.version_id) if record else None
    if version is None:
        raise NotFoundError("That file does not exist.")
    return version.document_id


def checked_file(actor_id: int, file_id: int, exports_root: Path) -> tuple[Path, str]:
    """Return the path and download name of an exported file, after checking it has not been altered."""
    record = repo.get_export_file(file_id)
    if record is None:
        raise NotFoundError("That file does not exist.")
    root = exports_root.resolve()
    path = (root / record.file_path).resolve()
    if not path.is_relative_to(root):  # Never serve anything outside the exports folder.
        raise ExportError("That file path is not allowed.", detail=record.file_path)
    if not path.exists():
        raise ExportError("The file is missing from the exports folder. Restore it from a backup.", detail=str(path))
    if sha256_of(path) != record.sha256:
        repo.log_action(actor_id, "file_integrity_failed", "export_file", file_id, record.file_path)
        raise ExportError("This file has been changed since it was finalized, so it was not downloaded. "
                          "Restore it from a backup.", detail=record.file_path)
    version = repo.get_version(record.version_id)
    document = repo.get_document(version.document_id)
    repo.log_action(actor_id, "file_downloaded", "export_file", file_id, record.file_path)
    return path, download_name(document.title, version.version_no, local(version.created_at), record.format)


LIBRARY_HEADERS = ["Title", "Type", "Company", "Topic", "Language", "Author", "Finalized", "Versions", "Latest version"]


def library_table(items: list[LibraryRow]) -> list[list[str | int]]:
    """Turn library rows into spreadsheet rows matching LIBRARY_HEADERS."""
    return [[r.title, r.template_name, r.company, r.topic, r.language, r.author, r.created, r.version_count, r.latest]
            for r in items]
