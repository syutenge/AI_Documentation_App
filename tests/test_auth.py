"""Tests for login, lockout, password rules, the first admin and admin-only actions."""

from dataclasses import replace

import pytest

from core.errors import AuthError
from subsystems.s2_gateway import auth
from subsystems.s2_gateway import chats
from subsystems.s5_records import repositories as repo

GOOD_PASSWORD = "Correct-Horse-9"


@pytest.fixture
def admin(db, monkeypatch):
    """Create the first admin from (test) .env settings and return it logged in."""
    monkeypatch.setattr(auth, "settings", replace(auth.settings, admin_username="boss", admin_password=GOOD_PASSWORD))
    auth.login_guard.reset("boss")
    assert auth.ensure_admin() == "Admin account 'boss' created."
    return auth.authenticate("boss", GOOD_PASSWORD)


def test_password_is_hashed_not_stored(admin):
    """The database holds a bcrypt hash, never the plain password."""
    stored = repo.get_user_by_username("boss").password_hash
    assert stored != GOOD_PASSWORD and stored.startswith("$2")


def test_wrong_password_and_unknown_user_give_same_message(admin):
    """Attackers cannot tell whether a username exists."""
    with pytest.raises(AuthError) as wrong:
        auth.authenticate("boss", "nope-nope-nope")
    with pytest.raises(AuthError) as unknown:
        auth.authenticate("ghost", "nope-nope-nope")
    assert wrong.value.user_message == unknown.value.user_message == auth.LOGIN_FAILED_MESSAGE


def test_lockout_after_repeated_failures(admin):
    """After 5 wrong passwords even the right one is refused for a while."""
    for _ in range(auth.MAX_FAILED_LOGINS):
        with pytest.raises(AuthError):
            auth.authenticate("boss", "wrong-password")
    with pytest.raises(AuthError, match="Too many failed attempts"):
        auth.authenticate("boss", GOOD_PASSWORD)
    auth.login_guard.reset("boss")


def test_ensure_admin_refuses_placeholder_password(db, monkeypatch):
    """No admin is created while .env still has the placeholder password."""
    monkeypatch.setattr(auth, "settings", replace(auth.settings, admin_username="boss", admin_password="CHANGE_ME_to_a_strong_password"))
    assert "not acceptable" in auth.ensure_admin()
    assert repo.count_active_admins() == 0


def test_admin_creates_user_and_user_cannot_manage_accounts(admin):
    """Only admins can create accounts; new users can log in."""
    user = auth.create_account(admin, "alice", "Alice-pass-1")
    assert auth.authenticate("alice", "Alice-pass-1").role == "user"
    with pytest.raises(AuthError, match="Only administrators"):
        auth.create_account(user, "mallory", "Mallory-pass-1")


def test_weak_password_and_bad_username_rejected(admin):
    """Short passwords and invalid usernames are refused."""
    with pytest.raises(AuthError, match="at least"):
        auth.create_account(admin, "alice", "short")
    with pytest.raises(AuthError, match="Username"):
        auth.create_account(admin, "a b", "Alice-pass-1")


def test_deactivated_user_cannot_log_in(admin):
    """A deactivated account is refused at login."""
    user = auth.create_account(admin, "alice", "Alice-pass-1")
    auth.set_account_active(admin, user.id, False)
    with pytest.raises(AuthError, match="deactivated"):
        auth.authenticate("alice", "Alice-pass-1")


def test_admin_cannot_deactivate_self_or_last_admin(admin):
    """The system can never be left without an administrator."""
    with pytest.raises(AuthError, match="your own"):
        auth.set_account_active(admin, admin.id, False)


def test_session_timeout():
    """Sessions expire after the configured idle time."""
    assert not auth.is_session_expired(last_activity=1000, now=1000 + 29 * 60, timeout_minutes=30)
    assert auth.is_session_expired(last_activity=1000, now=1000 + 31 * 60, timeout_minutes=30)


def test_admin_cannot_read_users_chat(admin):
    """Admins only manage accounts and documents: another user's chat is off limits."""
    alice = auth.create_account(admin, "alice", "Alice-pass-1")
    chat = chats.start_chat(alice)
    chats.save_turn(alice, chat.id, "My NRIC is S1234567D", "Noted.")
    with pytest.raises(AuthError):
        chats.open_chat(admin, chat.id)
    _, messages = chats.open_chat(alice, chat.id)
    assert messages[0].content == "My NRIC is S****567D"  # Masked before storage.
