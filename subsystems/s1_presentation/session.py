"""Login session for the browser: who is logged in, and logging them out after inactivity."""

import time

from nicegui import app

from core.config import settings
from subsystems.s2_gateway.auth import CurrentUser, get_active_user, is_session_expired

# Only refresh the "last activity" time this often, so typing does not write on every keystroke.
TOUCH_INTERVAL_SECONDS = 20


def log_in(user: CurrentUser) -> None:
    """Remember the logged-in user for this browser."""
    app.storage.user.update(user_id=user.id, session_version=user.session_version, last_activity=time.time())


def log_out() -> None:
    """Forget the logged-in user for this browser."""
    app.storage.user.clear()


def touch() -> None:
    """Record user activity, which resets the inactivity timer."""
    last = app.storage.user.get("last_activity", 0)
    if time.time() - last > TOUCH_INTERVAL_SECONDS:
        app.storage.user["last_activity"] = time.time()


def seconds_left() -> float:
    """Seconds until this session times out for inactivity."""
    last = app.storage.user.get("last_activity", 0)
    return settings.session_timeout_minutes * 60 - (time.time() - last)


def current_user() -> CurrentUser | None:
    """Return the logged-in user, or None if not logged in, timed out or deactivated.

    This only checks the session; it does not count as activity. Pages and actions call touch()
    themselves, so a timer that checks the session cannot keep an idle tab logged in forever.
    """
    user_id = app.storage.user.get("user_id")
    if user_id is None:
        return None
    if is_session_expired(app.storage.user.get("last_activity", 0)):
        log_out()
        return None
    user = get_active_user(user_id)
    # A password change or deactivation raises the account's session version, ending older sessions.
    if user is None or user.session_version != app.storage.user.get("session_version", 0):
        log_out()
        return None
    return user
