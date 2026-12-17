"""Tests for Phase 6d part B: date grounding, sessions and passwords, document type, settings and small fixes."""

import asyncio
from datetime import date

import pytest

import subsystems.s1_presentation.session as session
from core.config import config_problems, load_settings
from core.errors import AuthError
from scripts.reset_admin import reset_admin
from subsystems.s2_gateway import auth, chats
from subsystems.s2_gateway.documents import _reserve_base
from subsystems.s2_gateway.orchestrator import document_specs
from subsystems.s3_ai.loop import GenerationRequest, dates_note, run_generation, user_written_parts
from subsystems.s3_ai.provider import LLMProvider
from subsystems.s3_ai.validators import clean_output, ungrounded_dates
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER

TODAY = date(2026, 12, 17)  # A Thursday.
PASSWORD = "Correct-Horse-42"


# ---------------------------------------------------------------------------
# H1: dates
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name, document, said, flagged", [
    ("wrong year", "Meeting on 5 January 2025.", "meeting on 5 jan", True),
    ("year resolved to next January", "Meeting on 5 January 2027.", "meeting on 5 jan", False),
    ("numeric date the user never gave", "Leave from 28/12/2026.", "leave next week", True),
    ("US style date in the document", "Dated December 30, 2026.", "write a letter", True),
    ("Chinese date in the document", "日期：2026年12月30日", "写一封信", True),
    ("Chinese request, correct date", "Leave from 24 December 2026 to 26 December 2026.", "从12月24日到12月26日请年假", False),
    ("Chinese request, misread date", "Leave from 18 December 2026.", "从12月24日到12月26日请年假", True),
    ("Chinese numerals", "Leave on 24 December 2026.", "十二月二十四日请假", False),
    ("Malay month", "Cuti pada 24 Disember 2026.", "cuti 24 Disember", False),
    ("day and month far apart", "Due 30 December 2026.", "30 staff attended. decided to buy chairs", True),
    ("Chinese 'tomorrow'", "Meeting on 18 December 2026.", "明天开会", False),
    ("Malay 'tomorrow'", "Mesyuarat pada 18 Disember 2026.", "mesyuarat esok", False),
    ("ISO date in the request", "Due 31 December 2026.", "due 2026-12-31", False),
    ("US style in the request", "Due 30 December 2026.", "due Dec 30", False),
    ("impossible date", "Due 31 February 2027.", "due 31 feb", True),
])
def test_date_grounding(name, document, said, flagged):
    """Dates are checked in every common format, with the year, and only against what the user said."""
    assert bool(ungrounded_dates(document, [said], TODAY)) == flagged, name


def test_request_dates_are_spelled_out_for_the_model():
    """Dates the model might misread (12月24日, 24/12) are given to it in house style."""
    note = dates_note("从12月24日到12月26日请年假, back on 5/1", TODAY)
    assert "'12月24日' means 24 December 2026" in note and "'5/1' means 5 January 2027" in note


def test_earlier_ai_drafts_do_not_count_as_the_users_words():
    """A date the AI invented in an earlier draft is still flagged; a date the user typed into the page is not."""
    ai_draft = "# Memo\n\nDeadline: 30 December 2026.\n\n| Task | Owner |\n|---|---|\n| Chairs | Tan |"
    page = "# Memo\n\nDeadline: 30 December 2026.\n\n| Task   | Owner |\n|--------|-------|\n| Chairs | Tan   |\n\nMeeting moved to 2 January 2027."
    users_part = user_written_parts(page, ai_draft)
    assert users_part == "Meeting moved to 2 January 2027."
    assert ungrounded_dates(page, ["make it more formal", users_part], TODAY) == ["30 December 2026"]


# ---------------------------------------------------------------------------
# H6: sessions end when a password changes; temporary passwords must be replaced
# ---------------------------------------------------------------------------
@pytest.fixture
def admin(db, monkeypatch):
    """An admin account, logged in."""
    auth.login_guard.clear()
    user = repo.create_user("boss", auth.hash_password(PASSWORD), ROLE_ADMIN)
    return auth.authenticate("boss", PASSWORD)


def test_new_and_reset_accounts_must_change_password(admin):
    """Accounts created or reset by an admin must choose their own password first."""
    created = auth.create_account(admin, "alice", "Temp-Pass-123")
    assert created.must_change_password
    alice = auth.authenticate("alice", "Temp-Pass-123")
    mine = auth.change_own_password(alice, "Temp-Pass-123", "Alice-Own-456")
    assert not mine.must_change_password and mine.session_version > alice.session_version
    auth.reset_password(admin, alice.id, "Temp-Again-789")
    assert auth.get_active_user(alice.id).must_change_password


def test_change_own_password_checks_the_current_one(admin):
    """A wrong current password, or reusing it, is refused."""
    with pytest.raises(AuthError, match="current password is not correct"):
        auth.change_own_password(admin, "wrong", "Another-Pass-1")
    with pytest.raises(AuthError, match="different"):
        auth.change_own_password(admin, PASSWORD, PASSWORD)


@pytest.fixture
def browser_session(monkeypatch):
    """A browser session stored in a plain dict."""
    storage: dict = {}
    monkeypatch.setattr(session, "app", type("App", (), {"storage": type("S", (), {"user": storage})})())
    return storage


def test_password_reset_logs_out_open_sessions(admin, browser_session):
    """A session opened before a password reset or deactivation stops working."""
    auth.create_account(admin, "bob", "Temp-Pass-123")
    bob = auth.authenticate("bob", "Temp-Pass-123")
    session.log_in(bob)
    assert session.current_user() is not None
    auth.reset_password(admin, bob.id, "Temp-Again-789")
    assert session.current_user() is None

    session.log_in(auth.authenticate("bob", "Temp-Again-789"))
    auth.set_account_active(admin, bob.id, False)
    assert session.current_user() is None


# ---------------------------------------------------------------------------
# H8: the open document keeps its type
# ---------------------------------------------------------------------------
class PlannerOnly(LLMProvider):
    """Stand-in AI whose planner picks another template; drafting returns the page unchanged."""

    def __init__(self, different_document: bool):
        """Choose whether the planner says the user asked for a different kind of document."""
        self.plan = {"on_topic": True, "template_id": "memo", "different_document": different_document,
                     "title": "T", "ready": True, "questions": [], "reply": "Done."}
        self.calls = 0

    def health(self):
        """Not used."""

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Return a short document."""
        yield "# Formal Letter\n\nDear Sir,\n\nText.\n\nYours faithfully,\n\nTan"

    async def chat_json(self, messages, schema, temperature):
        """Plan first, then an empty review."""
        self.calls += 1
        return self.plan if self.calls == 1 else {"issues": [], "summary": "ok"}


@pytest.mark.parametrize("different, expected", [(False, "formal_letter"), (True, "memo")])
def test_revision_keeps_document_type_unless_asked(different, expected):
    """'Make it more formal' keeps the letter a letter; 'turn it into a memo' changes it."""
    request = GenerationRequest("make it more formal", document_specs(), "Org",
                                current_document="# Letter\n\nDear Sir,\n\nText.", current_template_id="formal_letter")

    async def last_event():
        return [e async for e in run_generation(PlannerOnly(different), request)][-1]
    assert asyncio.run(last_event()).template_id == expected


# ---------------------------------------------------------------------------
# C5 + M7: settings
# ---------------------------------------------------------------------------
def test_bad_settings_are_reported(monkeypatch):
    """Invalid numbers fall back to safe defaults with a note, and a network-facing host is warned about."""
    monkeypatch.setenv("OLLAMA_NUM_CTX", "lots")
    monkeypatch.setenv("SESSION_TIMEOUT_MINUTES", "0")
    monkeypatch.setenv("APP_HOST", "0.0.0.0")
    settings = load_settings()
    assert settings.ollama_num_ctx == 8192 and settings.session_timeout_minutes == 30
    problems = " ".join(config_problems(settings))
    assert "OLLAMA_NUM_CTX" in problems and "SESSION_TIMEOUT_MINUTES" in problems and "plain HTTP" in problems


# ---------------------------------------------------------------------------
# M1, M3, M8, M11
# ---------------------------------------------------------------------------
def test_copied_request_markers_are_removed():
    """If the model copies the prompt's request markers into the document, they are removed."""
    assert clean_output("<<<REQUEST\n# Memo\n\nText.\nREQUEST>>>") == "# Memo\n\nText."


def test_export_names_are_reserved(tmp_path):
    """Two finalizes with the same name at the same moment get different files."""
    first, second = _reserve_base(tmp_path, "memo_Test_v1_20261217"), _reserve_base(tmp_path, "memo_Test_v1_20261217")
    assert first != second and (tmp_path / f"{first}.docx").exists()


def test_app_notes_are_not_sent_to_the_ai(admin):
    """'Saved as version 1' notes show in the chat but are left out of the AI's history."""
    chat = chats.start_chat(admin)
    chats.save_turn(admin, chat.id, "write a memo", "Here it is.", document_md="# Memo")
    chats.save_turn(admin, chat.id, None, "Saved \"Memo\" as version 1 in the records.", note=True)
    assert [m["role"] for m in chats.history_for_ai(admin, chat.id)] == ["user", "assistant"]
    assert len(chats.open_chat(admin, chat.id)[1]) == 3


def test_reset_admin_from_command_line(admin):
    """The recovery script resets an admin's password, and refuses normal users and weak passwords."""
    repo.create_user("carol", auth.hash_password(PASSWORD), ROLE_USER)
    assert "was reset" in reset_admin("boss", "Recovered-Pass-1")
    assert auth.authenticate("boss", "Recovered-Pass-1").username == "boss"
    with pytest.raises(ValueError, match="no admin account"):
        reset_admin("carol", "Recovered-Pass-1")
    with pytest.raises(ValueError, match="at least 8"):
        reset_admin("boss", "short")
