"""Tests for the admin library, downloads (with tamper detection) and backups."""

import dataclasses
import sqlite3

import pytest

from core.config import settings
from core.errors import AuthError, ExportError
from subsystems.s2_gateway import admin, documents
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.backup import create_backup
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER


@pytest.fixture
def setup(db, tmp_path, monkeypatch):
    """An admin, two users and three finalized documents, with exports in a temporary folder."""
    test_settings = dataclasses.replace(settings, data_dir=tmp_path / "data")
    monkeypatch.setattr(documents, "settings", test_settings)
    monkeypatch.setattr(admin, "settings", test_settings)
    boss = CurrentUser(repo.create_user("boss", "x", ROLE_ADMIN).id, "boss", ROLE_ADMIN)
    alice = CurrentUser(repo.create_user("alice", "x", ROLE_USER).id, "alice", ROLE_USER)
    bob = CurrentUser(repo.create_user("bob", "x", ROLE_USER).id, "bob", ROLE_USER)

    def make(user, template_id, title, company, topic, language="English"):
        """Finalize a small document for a user, as the workspace would."""
        chat_id = repo.create_chat(user.id).id
        draft = documents.FinalizeDraft(title, company, topic, template_id, template_id, language, 1, None, [])
        return documents.finalize(user, chat_id, f"# {title}\n\nBody text.", draft, title, company, topic, want_pdf=False)

    made = {
        "letter": make(alice, "formal_letter", "Complaint on Late Chairs", "Acme Supplies Pte Ltd", "Supplier complaint"),
        "minutes": make(bob, "meeting_minutes", "Q1 Budget Meeting", "", "Budget 50% approved"),
        "leave": make(alice, "leave_request", "年假申请", "", "Annual leave", language="Chinese (Simplified)"),
    }
    return boss, alice, bob, made, test_settings


def test_library_lists_all_users_documents_newest_first(setup):
    """The admin sees every user's finalized documents, grouped by month."""
    boss, *_ = setup
    rows = admin.library(boss)
    assert [r.title for r in rows] == ["年假申请", "Q1 Budget Meeting", "Complaint on Late Chairs"]
    groups = admin.group_by_month(rows)
    assert len(groups) == 1 and sum(len(v) for v in groups.values()) == 3


def test_library_filters(setup):
    """Search, type, company, author, language and dates each narrow the list."""
    boss, alice, bob, *_ = setup
    assert [r.title for r in admin.library(boss, search="acme")] == ["Complaint on Late Chairs"]
    assert [r.title for r in admin.library(boss, template_id="meeting_minutes")] == ["Q1 Budget Meeting"]
    assert [r.title for r in admin.library(boss, company="Acme Supplies Pte Ltd")] == ["Complaint on Late Chairs"]
    assert {r.title for r in admin.library(boss, author_id=alice.id)} == {"Complaint on Late Chairs", "年假申请"}
    assert [r.title for r in admin.library(boss, language="Chinese (Simplified)")] == ["年假申请"]
    assert admin.library(boss, date_from="2000-01-01", date_to="2000-12-31") == []
    today = admin.library(boss)[0].created  # e.g. "17 Dec 2026 09:30"
    assert len(admin.library(boss, date_from=None, date_to="2999-01-01")) == 3 and today


def test_search_treats_percent_as_text(setup):
    """A search for '50%' finds the text '50%', rather than acting as a wildcard."""
    boss, *_ = setup
    assert [r.title for r in admin.library(boss, search="50%")] == ["Q1 Budget Meeting"]
    assert admin.library(boss, search="%") == [] or all("%" in (r.title + r.company + r.topic) for r in admin.library(boss, search="%"))


def test_bad_dates_are_rejected(setup):
    """Invalid or reversed date ranges give clear messages."""
    boss, *_ = setup
    with pytest.raises(AuthError):
        admin.library(boss, date_from="17/12/2026")
    with pytest.raises(AuthError):
        admin.library(boss, date_from="2026-12-31", date_to="2026-01-01")


def test_non_admins_are_refused(setup):
    """A normal user cannot use any admin function."""
    _, alice, _, made, _ = setup
    for call in (lambda: admin.library(alice), lambda: admin.versions(alice, made["letter"].document_id),
                 lambda: admin.activity(alice), lambda: admin.backup_now(alice)):
        with pytest.raises(AuthError):
            call()


def test_download_checks_the_fingerprint(setup):
    """An untouched file downloads; a file changed on disk is refused and the attempt is logged."""
    boss, _, _, made, _ = setup
    version = admin.versions(boss, made["letter"].document_id)[0]
    file_id = version.files[0].id
    path, name = admin.file_for_download(boss, file_id)
    assert path.exists() and name.startswith("Complaint on Late Chairs v1")
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ExportError, match="changed since it was finalized"):
        admin.file_for_download(boss, file_id)
    assert any(r.action == "File failed its integrity check" for r in admin.activity(boss))


def test_preview_is_sanitised_html(setup):
    """The read-only preview is HTML of the finalized text."""
    boss, _, _, made, _ = setup
    version = admin.versions(boss, made["minutes"].document_id)[0]
    html = admin.version_preview(boss, version.id)
    assert "<h1>Q1 Budget Meeting</h1>" in html and "<script" not in html


def test_backup_copies_database_and_exports(setup, tmp_path):
    """A backup holds a valid copy of the database and every exported file; old backups are pruned."""
    boss, _, _, _, test_settings = setup
    message = admin.backup_now(boss)
    assert "3 exported files" in message
    folder = admin.recent_backups(boss)[0]
    copy = test_settings.backups_dir / folder / "test.db"  # The conftest database.
    # The copy is a working database with all three documents.
    with sqlite3.connect(copy) as connection:
        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 3
    # Only the newest `keep` backups remain.
    db_path = test_settings.data_dir / "plain.db"
    sqlite3.connect(db_path).close()
    for _ in range(3):
        create_backup(db_path, test_settings.exports_dir, tmp_path / "rotation", keep=2)
    assert len(list((tmp_path / "rotation").iterdir())) == 2
