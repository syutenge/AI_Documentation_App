"""Authentication and authorisation: password hashing, login with lockout, roles and session timeout."""

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt

from core.config import PLACEHOLDER_PREFIX, settings
from core.errors import AuthError, NotFoundError, PermissionDeniedError
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER, User

# Lockout is per username AND computer (IP address): five wrong passwords lock that username for
# that computer only, so a stranger cannot lock the admin out of their own computer.
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 5 * 60
# Separately, one computer that fails too often across any usernames (password spraying) is blocked.
MAX_FAILURES_PER_IP = 20
IP_WINDOW_SECONDS = 15 * 60
# Upper limit on remembered usernames/computers, so random usernames cannot fill the memory.
MAX_TRACKED_KEYS = 10_000
LOCAL_IP = "local"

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
    session_version: int = 0  # Sessions holding an older number are logged out.
    must_change_password: bool = False  # True after an admin set a temporary password.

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
    """Counts failed logins in memory, per username-and-computer and per computer, and blocks for a while."""

    def __init__(self, max_failures: int = MAX_FAILED_LOGINS, lockout_seconds: int = LOCKOUT_SECONDS,
                 max_ip_failures: int = MAX_FAILURES_PER_IP, ip_window_seconds: int = IP_WINDOW_SECONDS):
        """Create an empty guard with the given limits."""
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self.max_ip_failures = max_ip_failures
        self.ip_window_seconds = ip_window_seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _pair_key(username: str, ip: str) -> str:
        """Key for one username tried from one computer."""
        return f"user:{username.lower()}|{ip}"

    @staticmethod
    def _ip_key(ip: str) -> str:
        """Key for all attempts from one computer."""
        return f"ip:{ip}"

    def _recent(self, key: str, now: float, window: float) -> list[float]:
        """Return failure times for a key that are still inside the window."""
        return [t for t in self._failures.get(key, []) if now - t < window]

    def _wait(self, key: str, now: float, limit: int, window: float) -> int:
        """Seconds until a key is allowed again (0 if it is not blocked)."""
        recent = self._recent(key, now, window)
        if len(recent) < limit:
            return 0
        return max(0, int(window - (now - recent[-limit])) + 1)

    def seconds_locked(self, username: str, ip: str = LOCAL_IP, now: float | None = None) -> int:
        """Return how many seconds this username is locked for this computer (0 if not locked)."""
        now = now or time.time()
        with self._lock:
            return max(
                self._wait(self._pair_key(username, ip), now, self.max_failures, self.lockout_seconds),
                self._wait(self._ip_key(ip), now, self.max_ip_failures, self.ip_window_seconds),
            )

    def record_failure(self, username: str, ip: str = LOCAL_IP, now: float | None = None) -> None:
        """Remember one failed attempt for the username-and-computer and for the computer."""
        now = now or time.time()
        with self._lock:
            if len(self._failures) >= MAX_TRACKED_KEYS:
                self._prune(now)
            for key, window in ((self._pair_key(username, ip), self.lockout_seconds),
                                (self._ip_key(ip), self.ip_window_seconds)):
                self._failures[key] = [*self._recent(key, now, window), now]

    def _prune(self, now: float) -> None:
        """Forget expired entries; if still too many, forget the oldest ones."""
        longest = max(self.lockout_seconds, self.ip_window_seconds)
        self._failures = {k: v for k, v in self._failures.items() if v and now - v[-1] < longest}
        if len(self._failures) >= MAX_TRACKED_KEYS:
            oldest_first = sorted(self._failures, key=lambda k: self._failures[k][-1])
            for key in oldest_first[: len(oldest_first) // 2]:
                del self._failures[key]

    def reset(self, username: str, ip: str = LOCAL_IP) -> None:
        """Forget a username's failures from this computer after a successful login."""
        with self._lock:
            self._failures.pop(self._pair_key(username, ip), None)

    def clear(self) -> None:
        """Forget everything (used by tests)."""
        with self._lock:
            self._failures.clear()


login_guard = LoginGuard()


def authenticate(username: str, password: str, ip: str = LOCAL_IP) -> CurrentUser:
    """Check a username and password from a computer (IP), returning the user or raising AuthError."""
    username = username.strip()
    if not username or not password:
        raise AuthError("Please enter your username and password.")
    locked_for = login_guard.seconds_locked(username, ip)
    if locked_for:
        raise AuthError(f"Too many failed attempts. Try again in {locked_for // 60 + 1} minute(s).")

    user = repo.get_user_by_username(username)
    if user is None:
        verify_password(password, _DUMMY_HASH.decode("ascii"))  # Same delay as a real check.
        login_guard.record_failure(username, ip)
        raise AuthError(LOGIN_FAILED_MESSAGE)
    if not verify_password(password, user.password_hash):
        login_guard.record_failure(username, ip)
        repo.log_action(user.id, "login_failed")
        raise AuthError(LOGIN_FAILED_MESSAGE)
    if not user.is_active:
        raise AuthError("This account has been deactivated. Please contact your administrator.")

    login_guard.reset(username, ip)
    repo.record_login(user.id)
    repo.log_action(user.id, "login")
    return _to_current_user(user)


def _to_current_user(user: User) -> CurrentUser:
    """Convert a database user into the safe CurrentUser shape."""
    return CurrentUser(id=user.id, username=user.username, role=user.role,
                       session_version=user.session_version, must_change_password=user.must_change_password)


def is_session_expired(last_activity: float, now: float | None = None, timeout_minutes: int | None = None) -> bool:
    """True if the user has been inactive for longer than the session timeout."""
    now = now or time.time()
    minutes = timeout_minutes if timeout_minutes is not None else settings.session_timeout_minutes
    return now - last_activity >= minutes * 60  # Same boundary as seconds_left() <= 0.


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
        raise PermissionDeniedError("Only administrators can do this.")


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
    # The admin chose this password, so the user must replace it with their own at first login.
    user = repo.create_user(username, hash_password(password), role, must_change_password=True)
    repo.log_action(actor.id, "user_created", "user", user.id, f"role={role}")
    return _to_current_user(user)


def set_account_active(actor: CurrentUser, user_id: int, active: bool) -> None:
    """Admin activates or deactivates an account (never their own, never the last admin)."""
    require_admin(actor)
    target = repo.get_user(user_id)
    if target is None:
        raise NotFoundError("That user does not exist.")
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
        raise NotFoundError("That user does not exist.")
    problem = password_problem(new_password, target.username)
    if problem:
        raise AuthError(problem)
    # Ends the user's open sessions, and they must choose their own password at next login.
    repo.set_password_hash(user_id, hash_password(new_password), must_change_password=True)
    repo.log_action(actor.id, "password_reset", "user", user_id)


def change_own_password(user: CurrentUser, current_password: str, new_password: str) -> CurrentUser:
    """A user replaces their own password; other open sessions are logged out. Returns the refreshed user."""
    account = repo.get_user(user.id)
    if account is None or not account.is_active:
        raise AuthError("This account is not active.")
    if not verify_password(current_password or "", account.password_hash):
        repo.log_action(user.id, "password_change_failed")
        raise AuthError("Your current password is not correct.")
    if current_password == new_password:
        raise AuthError("The new password must be different from the current one.")
    problem = password_problem(new_password or "", account.username)
    if problem:
        raise AuthError(problem)
    repo.set_password_hash(user.id, hash_password(new_password), must_change_password=False)
    repo.log_action(user.id, "password_changed")
    refreshed = get_active_user(user.id)
    if refreshed is None:
        raise AuthError("This account is not active.")
    return refreshed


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


# ---------------------------------------------------------------------------
# REST API tokens
# ---------------------------------------------------------------------------
API_TOKEN_HOURS = 8  # A working day; after that the program logs in again.
API_TOKEN_PREFIX = "grm_"  # Makes a leaked token easy to recognise (for example by secret scanners).


@dataclass(frozen=True)
class IssuedToken:
    """A new API token. The token itself is shown once and never stored."""

    token: str
    expires_at: datetime


def _token_hash(token: str) -> str:
    """Fingerprint stored instead of the token, so a copy of the database cannot be used to log in."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_api_token(username: str, password: str, ip: str = LOCAL_IP) -> IssuedToken:
    """Log in for the API (same checks and lockout as the login page) and return a new token."""
    user = authenticate(username, password, ip)
    if user.must_change_password:
        raise PermissionDeniedError("Please log in to the website once and choose your own password first.")
    token = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=API_TOKEN_HOURS)
    record = repo.create_api_token(user.id, _token_hash(token), user.session_version, expires)
    repo.log_action(user.id, "api_token_issued", "api_token", record.id)
    return IssuedToken(token, expires)


def user_for_api_token(token: str) -> CurrentUser | None:
    """Return the user a token belongs to, or None if it is unknown, expired, revoked or out of date."""
    if not token or not token.startswith(API_TOKEN_PREFIX) or len(token) > 200:
        return None
    record = repo.get_api_token(_token_hash(token))
    if record is None or record.revoked_at is not None:
        return None
    expires = record.expires_at if record.expires_at.tzinfo else record.expires_at.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        return None
    user = get_active_user(record.user_id)
    if user is None or user.session_version != record.session_version or user.must_change_password:
        return None  # Password changed, account deactivated or reset since the token was issued.
    repo.mark_api_token_used(record.id)
    return user


def revoke_api_token(token: str) -> None:
    """End a token before it expires (API log out)."""
    record = repo.get_api_token(_token_hash(token or ""))
    if record is not None and record.revoked_at is None:
        repo.revoke_api_token(record.id)
        repo.log_action(record.user_id, "api_token_revoked", "api_token", record.id)
