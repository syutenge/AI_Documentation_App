"""Grimoire entry point: creates data folders, registers the pages and starts the web app."""

import os
import secrets

from nicegui import app, ui

from core.config import settings
from subsystems.s1_presentation.api import create_api
from subsystems.s1_presentation.pages import admin, login, my_documents, password, status, workspace
from subsystems.s2_gateway.orchestrator import startup
from subsystems.s5_records.privacy import install_log_masking


def prepare_folders() -> None:
    """Create the git-ignored data, exports and uploads folders if they do not exist."""
    for folder in (settings.data_dir, settings.exports_dir, settings.uploads_dir):
        folder.mkdir(parents=True, exist_ok=True)


def proxy_options() -> dict:
    """Extra server options when Grimoire runs behind an HTTPS reverse proxy (see the README).

    Cookies are then sent over HTTPS only, and the visitor's real address is taken from the proxy's
    X-Forwarded-For header, so login lockout still works per computer instead of per proxy.
    """
    if not settings.behind_https_proxy:
        return {}
    return {
        "session_middleware_kwargs": {"https_only": True, "same_site": "lax"},
        "proxy_headers": True,
        "forwarded_allow_ips": "127.0.0.1",  # Trust forwarded addresses only from a proxy on this computer.
    }


def storage_secret() -> str:
    """Return the session secret from .env, or a temporary one so the app still starts."""
    if settings.session_secret and not settings.session_secret.startswith("CHANGE_ME"):
        return settings.session_secret
    return secrets.token_hex(32)  # Sessions reset on restart; the status page warns about this.


install_log_masking()  # Before anything logs: NRICs never reach the console or log files.
prepare_folders()
for startup_message in startup():
    print(startup_message)
login.register()
workspace.register()
admin.register()
password.register()
my_documents.register()
app.mount("/api", create_api())  # REST API, documented at /api/docs.
status.register()

if __name__ in {"__main__", "__mp_main__"}:
    try:
        ui.run(
            title="Grimoire",
            host=settings.app_host,
            port=settings.app_port,
            storage_secret=storage_secret(),
            reload=False,
            show=os.environ.get("GRIMOIRE_OPEN_BROWSER") == "1",  # Set by start.bat.
            **proxy_options(),
        )
    except KeyboardInterrupt:
        print("Grimoire stopped.")  # Ctrl+C: exit quietly instead of printing a traceback.
