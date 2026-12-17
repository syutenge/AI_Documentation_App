"""Tests for Phase 6b: 'My documents', new versions, the admin dashboard and Excel exports."""

import dataclasses
from datetime import datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook

from core.config import settings
from core.errors import AuthError, ExportError
from subsystems.s2_gateway import admin, chats, documents, records
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s4_documents.spreadsheet import safe_cell, table_to_xlsx
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER


@pytest.fixture
def setup(db, tmp_path, monkeypatch):
    """An admin, two users, and finalized documents with exports in a temporary folder."""
    test_settings = dataclasses.replace(settings, data_dir=tmp_path / "data")
    for module in (documents, admin, records):
        monkeypatch.setattr(module, "settings", test_settings)
    boss = CurrentUser(repo.create_user("boss", "x", ROLE_ADMIN).id, "boss", ROLE_ADMIN)
    alice = CurrentUser(repo.create_user("alice", "x", ROLE_USER).id, "alice", ROLE_USER)
    bob = CurrentUser(repo.create_user("bob", "x", ROLE_USER).id, "bob", ROLE_USER)

    def make(user, template_id, title, body="Body text."):
        """Finalize a small document for a user, as the workspace would."""
        chat_id = repo.create_chat(user.id).id
        draft = documents.FinalizeDraft(title, "Acme", "Topic", template_id, template_id, "English", 1, None, [])
        return documents.finalize(user, chat_id, f"# {title}\n\n{body}", draft, title, "Acme", "Topic", want_pdf=False)

    made = {
        "memo": make(alice, "memo", "Office Move", "Move on 5 January 2027."),
        "letter": make(alice, "formal_letter", "=HYPERLINK(\"http://x\")"),
        "minutes": make(bob, "meeting_minutes", "Budget Meeting"),
    }
    return boss, alice, bob, made


def test_users_see_only_their_own_documents(setup):
    """'My documents' lists the user's own finalized documents, never someone else's."""
    _, alice, bob, made = setup
    assert {r.title for r in records.my_documents(alice)} == {"Office Move", "=HYPERLINK(\"http://x\")"}
    assert [r.title for r in records.my_documents(bob)] == ["Budget Meeting"]
    assert [r.title for r in records.my_documents(alice, search="move")] == ["Office Move"]
    assert set(records.my_filters(alice).templates) == {"memo", "formal_letter"}


def test_other_peoples_documents_are_refused(setup):
    """Versions, previews, files and new versions of another user's document are refused."""
    _, alice, bob, made = setup
    bobs = made["minutes"].document_id
    with pytest.raises(AuthError):
        records.my_versions(alice, bobs)
    version = records.my_versions(bob, bobs)[0]
    with pytest.raises(AuthError):
        records.my_preview(alice, version.id)
    with pytest.raises(AuthError):
        records.my_file(alice, version.files[0].id)
    with pytest.raises(AuthError):
        records.start_new_version(alice, bobs)


def test_own_file_downloads_after_integrity_check(setup):
    """A user can download their own file, and a tampered file is refused."""
    _, alice, _, made = setup
    file_id = records.my_versions(alice, made["memo"].document_id)[0].files[0].id
    path, name = records.my_file(alice, file_id)
    assert path.exists() and name.endswith(".docx")
    path.write_bytes(b"changed")
    with pytest.raises(ExportError, match="changed since it was finalized"):
        records.my_file(alice, file_id)


def test_new_version_continues_the_document(setup):
    """'New version' opens a chat with the latest text; finalizing it saves version 2 of the same document."""
    _, alice, _, made = setup
    doc_id = made["memo"].document_id
    chat_id = records.start_new_version(alice, doc_id)
    assert "Move on 5 January 2027." in chats.latest_document(alice, chat_id)
    # The finalized text counts as approved by the user, not as an AI draft.
    assert chats.latest_ai_draft(alice, chat_id) is None
    assert "5 January 2027" in chats.approved_document(alice, chat_id)
    assert chats.history_for_ai(alice, chat_id) == []

    import asyncio
    draft = asyncio.run(documents.prepare_finalize(alice, chat_id, "# Office Move\n\nMove on 6 January 2027.", "memo", "English"))
    assert draft.existing_document_id == doc_id and draft.next_version == 2
    result = documents.finalize(alice, chat_id, "# Office Move\n\nMove on 6 January 2027.", draft, "ignored", "", "")
    assert (result.document_id, result.version_no) == (doc_id, 2)
    assert [v.version_no for v in records.my_versions(alice, doc_id)] == [2, 1]
    # Finalizing the same chat again makes version 3, not a new document.
    again = asyncio.run(documents.prepare_finalize(alice, chat_id, "# Office Move\n\nv3", "memo", "English"))
    assert again.existing_document_id == doc_id and again.next_version == 3


def test_dashboard_counts(setup):
    """The dashboard counts documents, versions, users, months, types and authors."""
    boss, alice, *_ = setup
    with pytest.raises(AuthError):
        admin.dashboard(alice)
    data = admin.dashboard(boss)
    assert (data.total_documents, data.total_versions, data.active_users) == (3, 3, 3)
    assert data.this_month == 3 and len(data.per_month) == 12 and data.per_month[-1][1] == 3
    assert data.by_author[0] == ("alice", 2)
    assert dict(data.by_type) == {"Internal Memo": 1, "Formal Letter": 1, "Meeting Minutes": 1}
    later = admin.dashboard(boss, today=datetime(2099, 1, 15))
    assert later.this_month == 0 and sum(n for _, n in later.per_month) == 0


def test_excel_cells_are_never_formulas():
    """Text starting with = + - @ is stored as text, so Excel never runs it."""
    assert safe_cell("=1+1") == "'=1+1" and safe_cell("@SUM(A1)") == "'@SUM(A1)" and safe_cell("Normal") == "Normal"
    assert safe_cell(5) == 5
    sheet = load_workbook(BytesIO(table_to_xlsx("T", ["A"], [["=HYPERLINK(\"http://x\")"], ["-2"]]))).active
    assert sheet["A2"].value == "'=HYPERLINK(\"http://x\")" and sheet["A2"].data_type == "s"
    assert sheet["A3"].value == "'-2"


def test_excel_exports(setup):
    """Admin and user exports contain the right rows, and non-admins cannot export the full library."""
    boss, alice, *_ = setup
    data, name = admin.library_xlsx(boss, search="")
    sheet = load_workbook(BytesIO(data)).active
    assert name.endswith(".xlsx") and sheet["A3"].value == "Title" and sheet.max_row == 3 + 3
    mine, _ = records.my_documents_xlsx(alice)
    titles = {row[0] for row in load_workbook(BytesIO(mine)).active.iter_rows(min_row=4, values_only=True)}
    assert titles == {"Office Move", "'=HYPERLINK(\"http://x\")"}
    with pytest.raises(AuthError):
        admin.library_xlsx(alice)
    log, _ = admin.activity_xlsx(boss)
    assert load_workbook(BytesIO(log)).active["C3"].value == "Action"
