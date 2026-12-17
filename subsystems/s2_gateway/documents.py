"""Finalize and export: turn the page into permanent, versioned DOCX/PDF records.

Nothing reaches the database until the user confirms. Finalizing the same chat again adds a new
version to the same document; earlier versions and files are never changed (database triggers).
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from core.config import settings
from core.errors import ExportError, GrimoireError, NotFoundError
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s3_ai.loop import suggest_details
from subsystems.s3_ai.provider import get_provider
from subsystems.s3_ai.validators import find_placeholders
from subsystems.s2_gateway import app_settings
from subsystems.s4_documents.catalog import get_template
from subsystems.s4_documents.export import (
    DocumentProperties,
    download_name,
    export_basename,
    render_docx,
    render_pdf,
    sha256_of,
)
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import now
from subsystems.s5_records.privacy import mask_nric

logger = logging.getLogger("grimoire.documents")

MAX_TITLE_LENGTH = 120
MAX_FIELD_LENGTH = 120
TITLE_PATTERN = re.compile(r"^#\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class FinalizeDraft:
    """What the Finalize dialog shows before the user confirms."""

    title: str
    company: str
    topic: str
    template_id: str
    template_name: str
    language: str
    next_version: int
    existing_document_id: int | None  # Set when this chat was finalized before: the new copy is the next version.
    placeholders: list[str]
    suggestion_note: str = ""  # Explains when the AI could not suggest details.


@dataclass(frozen=True)
class ExportedFile:
    """One file ready to download."""

    format: str
    path: Path
    download_name: str


@dataclass(frozen=True)
class FinalizeResult:
    """Outcome of finalizing: the saved version and its files."""

    document_id: int
    version_no: int
    title: str
    files: list[ExportedFile]
    warnings: list[str]


def _owned_chat_id(user: CurrentUser, chat_id: int) -> int:
    """Check the chat belongs to the user."""
    if repo.get_chat(chat_id, user.id) is None:
        raise NotFoundError("This chat does not exist or is not yours.")
    return chat_id


def _clean(text: str, limit: int = MAX_FIELD_LENGTH) -> str:
    """Trim a user-entered field and collapse whitespace."""
    return re.sub(r"\s+", " ", text or "").strip()[:limit]


def _title_from_document(document_md: str) -> str:
    """Fallback title: the document's first top-level heading."""
    match = TITLE_PATTERN.search(document_md)
    return _clean(match.group(1).strip("*_ "), MAX_TITLE_LENGTH) if match else "Untitled document"


async def prepare_finalize(user: CurrentUser, chat_id: int, document_md: str, template_id: str | None, language: str) -> FinalizeDraft:
    """Gather what the Finalize dialog needs: AI-suggested details, or the existing document's details for a new version."""
    _owned_chat_id(user, chat_id)
    if not document_md.strip():
        raise ExportError("The page is empty. Ask for a document first.")
    document_md = mask_nric(document_md)
    template = get_template(template_id)
    placeholders = find_placeholders(document_md)

    # A chat can hold more than one kind of document (minutes, then a leave request): only a finalized
    # document of the same type gets a new version; a different type becomes a new document.
    previous = [d for d in repo.documents_for_chat(chat_id) if d.template_id == template.id]
    chat = repo.get_chat(chat_id, user.id)
    if not previous and chat.continues_document_id:  # Opened from "My documents" to make a new version.
        continued = repo.get_document(chat.continues_document_id)
        if continued is not None and continued.user_id == user.id:
            previous = [continued]
    if previous:
        existing = previous[-1]
        return FinalizeDraft(
            title=existing.title, company=existing.company, topic=existing.topic,
            template_id=existing.template_id, template_name=get_template(existing.template_id).name,
            language=existing.language, next_version=repo.latest_version_no(existing.id) + 1,
            existing_document_id=existing.id, placeholders=placeholders,
        )

    note = ""
    try:
        details = await suggest_details(get_provider(), document_md, app_settings.current().organisation_name)
        title, company, topic = details.title or _title_from_document(document_md), details.company, details.topic
    except GrimoireError as error:  # The AI is optional here: fall back to the heading and let the user type.
        logger.warning("Detail suggestion failed: %s | %s", error.user_message, error.detail)
        title, company, topic = _title_from_document(document_md), "", ""
        note = "The AI could not suggest details, so please check them."
    return FinalizeDraft(
        title=title, company=company, topic=topic, template_id=template.id, template_name=template.name,
        language=language, next_version=1, existing_document_id=None, placeholders=placeholders, suggestion_note=note,
    )


def _reserve_base(folder: Path, base: str) -> str:
    """Claim a file name nobody else is using, even if two people finalize the same title at the same moment.

    The empty .docx is created with exclusive mode ("x"): the operating system lets only one caller
    create it, so a second finalize gets the next name instead of overwriting the first file.
    """
    candidate, counter = base, 2
    while True:
        try:
            if not (folder / f"{candidate}.pdf").exists():
                (folder / f"{candidate}.docx").open("xb").close()
                return candidate
        except FileExistsError:
            pass
        candidate = f"{base}_{counter}"
        counter += 1


def finalize(
    user: CurrentUser,
    chat_id: int,
    document_md: str,
    draft: FinalizeDraft,
    title: str,
    company: str,
    topic: str,
    want_pdf: bool = True,
) -> FinalizeResult:
    """Export the page to DOCX (and PDF) and save it permanently as the next version. Runs in a worker thread."""
    _owned_chat_id(user, chat_id)
    content = mask_nric(document_md).strip()
    if not content:
        raise ExportError("The page is empty. Ask for a document first.")
    if draft.existing_document_id is not None:  # A new version keeps the original filing details.
        title, company, topic = draft.title, draft.company, draft.topic
    title = _clean(title, MAX_TITLE_LENGTH)
    if not title:
        raise ExportError("Please give the document a title.")
    company, topic = _clean(company), _clean(topic)

    version_no = (repo.latest_version_no(draft.existing_document_id) + 1) if draft.existing_document_id else 1
    when = now()
    exports_root = settings.exports_dir
    folder = exports_root / f"{when:%Y}" / f"{when:%m}"
    folder.mkdir(parents=True, exist_ok=True)
    base = _reserve_base(folder, export_basename(draft.template_id, title, version_no, when))
    docx_path, pdf_path = folder / f"{base}.docx", folder / f"{base}.pdf"

    branding = app_settings.current()  # Saved into the file now; later changes do not alter this record.
    properties = DocumentProperties(
        title=title, author=user.username, organisation=branding.organisation_name, topic=topic,
        template_name=draft.template_name, version_no=version_no, language=draft.language, created=when,
    )
    written: list[Path] = []
    warnings: list[str] = []
    try:
        render_docx(content, docx_path, properties, branding.header)
        written.append(docx_path)
        if want_pdf:
            try:
                render_pdf(docx_path, pdf_path)
                written.append(pdf_path)
            except ExportError as error:
                warnings.append(error.user_message)
        records = [(p.suffix.lstrip("."), p.relative_to(exports_root).as_posix(), sha256_of(p)) for p in written]
        document, version = repo.save_finalized(
            user_id=user.id, chat_id=chat_id, document_id=draft.existing_document_id,
            template_id=draft.template_id, title=title, company=company, topic=topic,
            language=draft.language, content_md=content, version_no=version_no, files=records,
        )
    except Exception as error:
        for path in {docx_path, *written}:  # Never leave files (or the reserved name) the database does not know about.
            path.unlink(missing_ok=True)
        if isinstance(error, GrimoireError):
            raise
        logger.exception("Finalize failed")
        raise ExportError("The document could not be saved. Please try again.", detail=repr(error)) from error

    files = [ExportedFile(p.suffix.lstrip("."), p, download_name(title, version_no, when, p.suffix.lstrip("."))) for p in written]
    return FinalizeResult(document_id=document.id, version_no=version.version_no, title=title, files=files, warnings=warnings)
