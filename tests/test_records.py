"""Tests for the database rules: append-only records and keeping documents when a chat is deleted."""

import pytest
from sqlalchemy.exc import DatabaseError
from sqlmodel import select

from subsystems.s5_records import repositories as repo
from subsystems.s5_records.database import get_session
from subsystems.s5_records.models import AuditLog, Document, DocumentVersion, Message, User


def _make_finalized_document(user_id: int, chat_id: int | None) -> int:
    """Insert a finalized document with one version and return its id."""
    with get_session() as session:
        doc = Document(user_id=user_id, chat_id=chat_id, template_id="formal_letter", title="Letter")
        session.add(doc)
        session.flush()
        session.add(DocumentVersion(document_id=doc.id, version_no=1, content_md="# Letter", created_by=user_id))
        return doc.id


def test_deleting_chat_removes_messages_but_keeps_documents(db):
    """Deleting a chat removes its history; its finalized document stays with the link cleared."""
    user = repo.create_user("alice", "hash", "user")
    chat = repo.create_chat(user.id)
    repo.add_message(chat.id, "user", "Write a letter")
    doc_id = _make_finalized_document(user.id, chat.id)

    assert repo.delete_chat(chat.id, user.id)

    with get_session() as session:
        assert session.exec(select(Message)).all() == []
        doc = session.get(Document, doc_id)
        assert doc is not None and doc.chat_id is None


def test_finalized_document_cannot_be_changed_or_deleted(db):
    """Database triggers block edits and deletes on finalized documents."""
    user = repo.create_user("alice", "hash", "user")
    doc_id = _make_finalized_document(user.id, None)

    with pytest.raises(DatabaseError, match="cannot be changed"):
        with get_session() as session:
            session.get(Document, doc_id).title = "Tampered"

    with pytest.raises(DatabaseError, match="cannot be deleted"):
        with get_session() as session:
            session.delete(session.get(Document, doc_id))


def test_versions_and_audit_log_are_append_only(db):
    """Document versions and audit entries can be added but not edited or removed."""
    user = repo.create_user("alice", "hash", "user")
    _make_finalized_document(user.id, None)
    repo.log_action(user.id, "login")

    with pytest.raises(DatabaseError):
        with get_session() as session:
            session.exec(select(DocumentVersion)).first().content_md = "changed"
    with pytest.raises(DatabaseError):
        with get_session() as session:
            session.delete(session.exec(select(AuditLog)).first())


def test_users_cannot_be_deleted(db):
    """Users are deactivated, never deleted."""
    user = repo.create_user("alice", "hash", "user")
    with pytest.raises(DatabaseError, match="deactivate"):
        with get_session() as session:
            session.delete(session.get(User, user.id))


def test_user_cannot_open_or_delete_another_users_chat(db):
    """Chat lookups are always filtered by owner."""
    alice = repo.create_user("alice", "hash", "user")
    bob = repo.create_user("bob", "hash", "admin")
    chat = repo.create_chat(alice.id)

    assert repo.get_chat(chat.id, bob.id) is None
    assert repo.delete_chat(chat.id, bob.id) is False
    assert repo.get_chat(chat.id, alice.id) is not None
