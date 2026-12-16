"""Tests for exporting and finalizing (DOCX only, so no Microsoft Word needed; the AI is not called)."""

import asyncio
import dataclasses
from datetime import datetime

import pytest
from docx import Document as WordDocument
from sqlalchemy.exc import IntegrityError

from core.config import settings
from core.errors import AuthError, ExportError
from subsystems.s2_gateway import documents
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s4_documents.export import DocumentProperties, download_name, export_basename, render_docx, slugify
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.database import get_session
from subsystems.s5_records.models import ROLE_USER, DocumentVersion

MINUTES = (
    "# Meeting Minutes\n\n## Meeting Details\n\nDate: 16 December 2026  \nVenue: [TO BE CONFIRMED: venue]\n\n"
    "## Action Items\n\n| No. | Action | Owner |\n|---|---|---|\n| 1 | Chase vendor | Priya |\n\n"
    "Patient NRIC S1234567D"
)


def test_file_names_are_safe_and_informative():
    """Disk names are ASCII with type, title, version and date; download names keep the real title."""
    when = datetime(2026, 12, 16)
    assert slugify("Q1 Budget (Draft)!") == "Q1_Budget_Draft"
    assert slugify("会议纪要") == "document"
    assert export_basename("memo", "Office Move: Phase 2", 3, when) == "memo_Office_Move_Phase_2_v3_20261216"
    assert download_name('会议纪要 / Q1?', 2, when, "pdf") == "会议纪要 Q1 v2 2026-12-16.pdf"


def test_docx_has_content_table_and_properties(tmp_path):
    """The Word file contains the text and the table, and its properties record author and version."""
    out = tmp_path / "minutes.docx"
    props = DocumentProperties("Q1 Budget Meeting", "alice", "Grimoire Pte Ltd", "Budget", "Meeting Minutes", 2,
                               "English", datetime(2026, 12, 16, 10, 0).astimezone())
    render_docx(MINUTES, out, props)
    word = WordDocument(str(out))
    text = "\n".join(p.text for p in word.paragraphs)
    assert "Meeting Details" in text and "[TO BE CONFIRMED: venue]" in text
    assert word.tables and word.tables[0].cell(1, 1).text == "Chase vendor"
    assert word.core_properties.author == "alice"
    assert word.core_properties.version == "v2" and word.core_properties.title == "Q1 Budget Meeting"
    assert word.sections[0].header.paragraphs[0].text.strip().startswith("Grimoire Pte Ltd")


@pytest.fixture
def user_and_chat(db, tmp_path, monkeypatch):
    """A user with one chat, and exports going to a temporary folder."""
    monkeypatch.setattr(documents, "settings", dataclasses.replace(settings, data_dir=tmp_path / "data"))
    account = repo.create_user("alice", "x", ROLE_USER)
    user = CurrentUser(account.id, "alice", ROLE_USER)
    chat = repo.create_chat(user.id)
    return user, chat.id


def _draft(user, chat_id):
    """Prepare the Finalize details without calling the AI (title taken from the heading)."""
    async def no_ai(*_args, **_kwargs):
        """Stand-in for the AI detail suggestion: behave as if the AI is unavailable."""
        raise ExportError("AI unavailable")
    documents.suggest_details, original = no_ai, documents.suggest_details
    try:
        return asyncio.run(documents.prepare_finalize(user, chat_id, MINUTES, "meeting_minutes", "English"))
    finally:
        documents.suggest_details = original


def test_finalize_saves_files_and_versions(user_and_chat):
    """Finalizing writes the DOCX, saves version 1 with masked NRIC; finalizing again makes version 2."""
    user, chat_id = user_and_chat
    draft = _draft(user, chat_id)
    assert draft.title == "Meeting Minutes" and draft.next_version == 1 and draft.placeholders == ["venue"]
    assert draft.suggestion_note  # Explains that the AI could not suggest details.

    first = documents.finalize(user, chat_id, MINUTES, draft, "Q1 Budget Meeting", "Acme", "Budget", want_pdf=False)
    assert first.version_no == 1 and [f.format for f in first.files] == ["docx"]
    assert first.files[0].path.exists() and first.files[0].path.name.startswith("meeting_minutes_Q1_Budget_Meeting_v1_")
    assert "S****567D" in repo.versions_for_document(first.document_id)[0].content_md

    again = _draft(user, chat_id)
    assert again.existing_document_id == first.document_id and again.next_version == 2
    second = documents.finalize(user, chat_id, MINUTES + "\n\nUpdated.", again, "Ignored title", "", "", want_pdf=False)
    assert second.version_no == 2 and second.title == "Q1 Budget Meeting"  # A new version keeps the filing details.
    assert [v.version_no for v in repo.versions_for_document(first.document_id)] == [2, 1]
    assert len(repo.export_files_for_version(repo.versions_for_document(first.document_id)[0].id)) == 1


def test_finalize_rejects_other_users_chat_and_empty_page(user_and_chat):
    """Another user's chat and an empty page are refused with clear messages."""
    user, chat_id = user_and_chat
    draft = _draft(user, chat_id)
    stranger = CurrentUser(user.id + 99, "mallory", ROLE_USER)
    with pytest.raises(AuthError):
        documents.finalize(stranger, chat_id, MINUTES, draft, "x", "", "", want_pdf=False)
    with pytest.raises(ExportError):
        documents.finalize(user, chat_id, "   ", draft, "x", "", "", want_pdf=False)


def test_version_numbers_are_unique_per_document(user_and_chat):
    """The database refuses two copies with the same version number (e.g. two people finalizing at once)."""
    user, chat_id = user_and_chat
    result = documents.finalize(user, chat_id, MINUTES, _draft(user, chat_id), "Minutes", "", "", want_pdf=False)
    with pytest.raises(IntegrityError):
        with get_session() as session:
            session.add(DocumentVersion(document_id=result.document_id, version_no=1, content_md="x", created_by=user.id))
