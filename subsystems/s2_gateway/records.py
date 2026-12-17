"""'My documents': a user's own finalized documents - list, read, download, export and start a new version.

Every function limits the user to documents they finalized themselves. Admins use admin.py instead,
which shows everyone's documents.
"""

from dataclasses import dataclass
from datetime import datetime

from core.config import settings
from core.errors import NotFoundError
from subsystems.s2_gateway import library as lib
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s2_gateway.library import LibraryRow, VersionInfo
from subsystems.s4_documents.catalog import TEMPLATES
from subsystems.s4_documents.spreadsheet import table_to_xlsx
from subsystems.s5_records import repositories as repo

# The chat note that opens a new version; its document is the version the user starts from.
NEW_VERSION_NOTE = "Started from version {version_no} of \"{title}\". Ask for changes, or edit the page, then Finalize to save version {next_no}."


@dataclass(frozen=True)
class MyFilters:
    """Choices for the filters on 'My documents'."""

    templates: dict[str, str]  # id -> name, only types the user has finalized


def _own_document(user: CurrentUser, document_id: int):
    """Return the document if this user finalized it; otherwise refuse without saying whether it exists."""
    document = repo.get_document(document_id)
    if document is None or document.user_id != user.id:
        raise NotFoundError("That document does not exist or is not yours.")
    return document


def my_filters(user: CurrentUser) -> MyFilters:
    """Return the document types the user has finalized, for the type filter."""
    used = {r.template_name for r in lib.rows(author_id=user.id)}
    return MyFilters(templates={t.id: t.name for t in TEMPLATES if t.name in used})


def my_documents(user: CurrentUser, search: str = "", template_id: str = "",
                 date_from: str | None = None, date_to: str | None = None) -> list[LibraryRow]:
    """Return the user's own finalized documents matching the filters, newest first."""
    return lib.rows(search=search, template_id=template_id, author_id=user.id, date_from=date_from, date_to=date_to)


def my_documents_xlsx(user: CurrentUser, **filters) -> tuple[bytes, str]:
    """Return the user's filtered document list as an Excel file and its download name."""
    items = my_documents(user, **filters)
    stamp = datetime.now()
    data = table_to_xlsx("My documents", lib.LIBRARY_HEADERS, lib.library_table(items),
                         note=f"Documents finalized by {user.username}, exported {stamp:%d %b %Y %H:%M}. "
                              f"{len(items)} document(s).")
    repo.log_action(user.id, "library_exported", "document", None, f"own, {len(items)} rows")
    return data, f"Grimoire_my_documents_{stamp:%Y%m%d_%H%M}.xlsx"


def my_versions(user: CurrentUser, document_id: int) -> list[VersionInfo]:
    """Return every version of one of the user's documents, newest first."""
    _own_document(user, document_id)
    return lib.versions_of(document_id)


def my_preview(user: CurrentUser, version_id: int) -> str:
    """Return one of the user's finalized versions as safe HTML."""
    version = repo.get_version(version_id)
    if version is None:
        raise NotFoundError("That version does not exist.")
    _own_document(user, version.document_id)
    return lib.preview_html(version_id)


def my_version_text(user: CurrentUser, version_id: int) -> lib.VersionText:
    """Return the Markdown text of one of the user's finalized versions."""
    text = lib.version_text(version_id)
    _own_document(user, text.document_id)
    return text


def my_file(user: CurrentUser, file_id: int):
    """Return the path and download name of one of the user's files, after the integrity check."""
    _own_document(user, lib.document_of_file(file_id))
    return lib.checked_file(user.id, file_id, settings.exports_dir)


def start_new_version(user: CurrentUser, document_id: int) -> int:
    """Open a new chat holding the latest version of the user's document; finalizing it saves the next version.

    Returns the new chat's id. The finalized text goes in as an app note, so the AI does not treat
    it as its own earlier draft, and the dates in it count as approved by the user.
    """
    document = _own_document(user, document_id)
    latest = repo.versions_for_document(document_id)[0]
    chat = repo.create_chat(user.id, document.language, title=document.title, template_id=document.template_id,
                            continues_document_id=document.id)
    repo.add_message(chat.id, "note", NEW_VERSION_NOTE.format(
        version_no=latest.version_no, title=document.title, next_no=latest.version_no + 1), latest.content_md)
    repo.log_action(user.id, "new_version_started", "document", document_id, f"from v{latest.version_no}")
    return chat.id
