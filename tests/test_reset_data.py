"""Tests for the reset script: it asks first, backs up, deletes the data and sessions, and keeps .env and backups."""

import dataclasses

import scripts.reset_data as reset
from core.config import settings
from subsystems.s5_records.database import close_db, init_db


def _setup(tmp_path, monkeypatch):
    """A temporary data folder with a database, an export and a session file; the app is not running."""
    data = tmp_path / "data"
    sessions = tmp_path / ".nicegui"
    monkeypatch.setattr(reset, "settings", dataclasses.replace(settings, data_dir=data))
    monkeypatch.setattr(reset, "SESSION_FOLDER", sessions)
    monkeypatch.setattr(reset, "app_is_running", lambda: False)
    init_db(data / "grimoire.db")
    close_db()
    (data / "exports" / "2026" / "12").mkdir(parents=True)
    (data / "exports" / "2026" / "12" / "minutes.docx").write_bytes(b"docx")
    sessions.mkdir()
    (sessions / "storage-user-abc.json").write_text('{"user_id": 1}')
    return data, sessions


def test_reset_needs_the_confirmation_word(tmp_path, monkeypatch):
    """Anything other than RESET cancels, and nothing is deleted."""
    data, sessions = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert reset.main() == 0
    assert (data / "grimoire.db").exists() and (sessions / "storage-user-abc.json").exists()


def test_reset_backs_up_then_deletes_data_and_sessions(tmp_path, monkeypatch):
    """After RESET the database, exports and login sessions are gone, and a backup holds the old data."""
    data, sessions = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr("builtins.input", lambda _prompt: "RESET")
    assert reset.main() == 0
    assert not (data / "grimoire.db").exists() and not (data / "exports").exists() and not sessions.exists()
    backups = list((data / "backups").iterdir())
    assert len(backups) == 1 and any(p.name.endswith(".db") for p in backups[0].rglob("*"))


def test_reset_refuses_while_grimoire_is_running(tmp_path, monkeypatch):
    """With the app still running nothing is asked or deleted."""
    data, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(reset, "app_is_running", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: (_ for _ in ()).throw(AssertionError("asked")))
    assert reset.main() == 1
    assert (data / "grimoire.db").exists()


def test_each_database_gets_its_own_id(tmp_path):
    """A new database file gets a new random id, which browser drafts are stored under."""
    from sqlmodel import select
    from subsystems.s5_records.database import get_session
    from subsystems.s5_records.models import AppSetting
    ids = []
    for name in ("one.db", "two.db"):
        init_db(tmp_path / name)
        with get_session() as session:
            ids.append(session.exec(select(AppSetting).where(AppSetting.key == "database_id")).one().value)
        close_db()
    assert len(set(ids)) == 2 and all(len(i) == 16 for i in ids)
