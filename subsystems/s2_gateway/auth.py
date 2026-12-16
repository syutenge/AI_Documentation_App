"""Authentication and authorisation: password hashing, login with lockout, roles and session timeout."""

import re
import threading
import time
from dataclasses import dataclass

import bcrypt

from core.config import PLACEHOLDER_PREFIX, settings
from core.errors import AuthError
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER, User

# Lock an account for LOCKOUT_SECONDS after MAX_FAILED_LOGINS wrong passwords within that window.
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 5 * 60

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # bcrypt only uses the first 72 bytes, so longer passwords are refused.
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{3,30}$")

# Same message for unknown user and wrong password, so attackers cannot discover usernames.
LOGIN_FAILED_MESSAGE = "Incorrect username or password."

# A real bcrypt hash used when the username does not exist, so both cases take the same time.
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt())


@dataclass(frozen=True)
class CurrentUser:
    """The logged-in user, as passed around the interface (never includes the password hash)."""

    id: int
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        """True if this user has the admin role."""
        return self.role == ROLE_ADMIN


@dataclass(frozen=True)
class UserSummary:
    """A user as shown in the admin's user list."""

    id: int
    username: str
    role: str
    is_active: bool
    created_at: str
    last_login_at: str


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    """Hash a password with bcrypt (salted, slow by design)."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against its stored hash, returning False instead of raising on bad input."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except ValueError:
        return False


def password_problem(password: str, username: str = "") -> str | None:
    """Return why a new password is not acceptable, or None if it is fine."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return "Password is too long (maximum 72 characters)."
    if username and password.lower() == username.lower():
        return "Password must not be the same as the username."
    if password.startswith(PLACEHOLDER_PREFIX):
        return "Please choose a real password, not the placeholder."
    return None


# ---------------------------------------------------------------------------
# Login with lockout
# ---------------------------------------------------------------------------
class LoginGuard:
    """Counts failed logins per username in memory and blocks further attempts for a while."""

    def __init__(self, max_failures: int = MAX_FAILED_LOGINS, lockout_seconds: int = LOCKOUT_SECONDS):
        """Create an empty guard with the given limits."""
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        """Return failure times for this username that are still inside the lockout window."""
        return [t for t in self._failures.get(key, []) if now - t < self.lockout_seconds]

    def seconds_locked(self, username: str, now: float | None = None) -> int:
        """Return how many seconds this username is still locked out (0 if not locked)."""
        now = now or time.time()
        with self._lock:
            recent = self._recent(username.lower(), now)
            if len(recent) < self.max_failures:
                return 0
            return max(0, int(self.lockout_seconds - (now - recent[0])) + 1)

    def record_failure(self, username: str, now: float | None = None) -> None:
        """Remember one failed attempt."""
        now = now or time.time()
        with self._lock:
            key = username.lower()
            self._failures[key] = [*self._recent(key, now), now]

    def reset(self, username: str) -> None:
        """Forget failures after a successful login."""
        with self._lock:
            self._failures.pop(username.lower(), None)


login_guard = LoginGuard()


def authenticate(username: str, password: str) -> CurrentUser:
    """Check a username and password, returning the user or raising AuthError with a safe message."""
    username = username.strip()
    if not username or not password:
        raise AuthError("Please enter your username and password.")
    locked_for = login_guard.seconds_locked(username)
    if locked_for:
        raise AuthError(f"Too many failed attempts. Try again in {locked_for // 60 + 1} minute(s).")

    user = repo.get_user_by_username(username)
    if user is None:
        verify_password(password, _DUMMY_HASH.decode("ascii"))  # Same delay as a real check.
        login_guard.record_failure(username)
        raise AuthError(LOGIN_FAILED_MESSAGE)
    if not verify_password(password, user.password_hash):
        login_guard.record_failure(username)
        repo.log_action(user.id, "login_failed")
        raise AuthError(LOGIN_FAILED_MESSAGE)
    if not user.is_active:
        raise AuthError("This account has been deactivated. Please contact your administrator.")

    login_guard.reset(username)
    repo.record_login(user.id)
    repo.log_action(user.id, "login")
    return _to_current_user(user)


def _to_current_user(user: User) -> CurrentUser:
    """Convert a database user into the safe CurrentUser shape."""
    return CurrentUser(id=user.id, username=user.username, role=user.role)


def is_session_expired(last_activity: float, now: float | None = None, timeout_minutes: int | None = None) -> bool:
    """True if the user has been inactive for longer than the session timeout."""
    now = now or time.time()
    minutes = timeout_minutes if timeout_minutes is not None else settings.session_timeout_minutes
    return now - last_activity > minutes * 60


def get_active_user(user_id: int) -> CurrentUser | None:
    """Reload a logged-in user, returning None if the account was deactivated meanwhile."""
    user = repo.get_user(user_id)
    return _to_current_user(user) if user and user.is_active else None


# ---------------------------------------------------------------------------
# First admin account
# ---------------------------------------------------------------------------
def ensure_admin() -> str:
    """Create the first admin from .env if no admin exists yet; return a status message."""
    if repo.count_active_admins() > 0:
        return "Admin account exists."
    username, password = settings.admin_username.strip(), settings.admin_password
    if not USERNAME_PATTERN.match(username):
        return "No admin created: ADMIN_USERNAME in .env is not a valid username."
    problem = password_problem(password, username)
    if problem:
        return f"No admin created: ADMIN_PASSWORD in .env is not acceptable. {problem}"
    if repo.get_user_by_username(username):
        return f"No admin created: a non-admin user called '{username}' already exists."
    user = repo.create_user(username, hash_password(password), ROLE_ADMIN)
    repo.log_action(None, "admin_created_from_env", "user", user.id)
    return f"Admin account '{username}' created."


# ---------------------------------------------------------------------------
# Admin-only user management
# ---------------------------------------------------------------------------
def require_admin(actor: CurrentUser) -> None:
    """Raise AuthError unless the user is an active admin."""
    fresh = get_active_user(actor.id)
    if fresh is None or not fresh.is_admin:
        raise AuthError("Only administrators can do this.")


def create_account(actor: CurrentUser, username: str, password: str, role: str = ROLE_USER) -> CurrentUser:
    """Admin creates a new account after validating the username, password and role."""
    require_admin(actor)
    username = username.strip()
    if not USERNAME_PATTERN.match(username):
        raise AuthError("Username must be 3-30 characters: letters, numbers, dot, dash or underscore.")
    if role not in (ROLE_USER, ROLE_ADMIN):
        raise AuthError("Role must be 'user' or 'admin'.")
    if repo.get_user_by_username(username):
        raise AuthError(f"The username '{username}' is already taken.")
    problem = password_problem(password, username)
    if problem:
        raise AuthError(problem)
    user = repo.create_user(username, hash_password(password), role)
    repo.log_action(actor.id, "user_created", "user", user.id, f"role={role}")
    return _to_current_user(user)


def set_account_active(actor: CurrentUser, user_id: int, active: bool) -> None:
    """Admin activates or deactivates an account (never their own, never the last admin)."""
    require_admin(actor)
    target = repo.get_user(user_id)
    if target is None:
        raise AuthError("That user does not exist.")
    if not active:
        if target.id == actor.id:
            raise AuthError("You cannot deactivate your own account.")
        if target.role == ROLE_ADMIN and target.is_active and repo.count_active_admins() <= 1:
            raise AuthError("You cannot deactivate the last active administrator.")
    repo.set_user_active(user_id, active)
    repo.log_action(actor.id, "user_activated" if active else "user_deactivated", "user", user_id)


def reset_password(actor: CurrentUser, user_id: int, new_password: str) -> None:
    """Admin sets a new password for a user."""
    require_admin(actor)
    target = repo.get_user(user_id)
    if target is None:
        raise AuthError("That user does not exist.")
    problem = password_problem(new_password, target.username)
    if problem:
        raise AuthError(problem)
    repo.set_password_hash(user_id, hash_password(new_password))
    repo.log_action(actor.id, "password_reset", "user", user_id)


def list_accounts(actor: CurrentUser) -> list[UserSummary]:
    """Admin lists all accounts (without password hashes)."""
    require_admin(actor)
    return [
        UserSummary(
            id=u.id, username=u.username, role=u.role, is_active=u.is_active,
            created_at=f"{u.created_at.astimezone():%d %b %Y}",
            last_login_at=f"{u.last_login_at.astimezone():%d %b %Y %H:%M}" if u.last_login_at else "Never",
        )
        for u in repo.list_users()
    ]
