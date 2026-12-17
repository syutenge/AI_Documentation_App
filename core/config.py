"""Loads Grimoire's settings from the .env file into one typed Settings object."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Placeholder values from .env.example that must be changed before real use.
PLACEHOLDER_PREFIX = "CHANGE_ME"

# Accepted ranges for numeric settings: (default, minimum, maximum). Values outside are replaced by
# the default and reported on the /status page, instead of being used or silently ignored.
NUMBER_SETTINGS = {
    "OLLAMA_NUM_CTX": (8192, 6144, 131072),  # Below 6144 there is no room left for the prompt.
    "OLLAMA_TIMEOUT": (180, 30, 3600),
    "SESSION_TIMEOUT_MINUTES": (30, 5, 1440),
    "APP_PORT": (8080, 1024, 65535),
}
# Addresses that only this computer can reach; anything else exposes the app to the network.
LOCAL_ONLY_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class Settings:
    """All configurable values for the app, read once at startup."""

    ollama_host: str
    model_name: str
    ollama_num_ctx: int
    ollama_timeout: int
    admin_username: str
    admin_password: str
    session_secret: str
    session_timeout_minutes: int
    app_host: str
    app_port: int
    data_dir: Path
    behind_https_proxy: bool = False  # BEHIND_HTTPS_PROXY=true once a reverse proxy serves Grimoire over HTTPS.
    setting_problems: tuple[str, ...] = ()  # Values from .env that were invalid and replaced by defaults.

    @property
    def database_path(self) -> Path:
        """Return the path of the SQLite database file."""
        return self.data_dir / "grimoire.db"

    @property
    def exports_dir(self) -> Path:
        """Return the folder where finalized DOCX/PDF files are stored."""
        return self.data_dir / "exports"

    @property
    def backups_dir(self) -> Path:
        """Return the folder where database and export backups are written."""
        return self.data_dir / "backups"

    @property
    def branding_dir(self) -> Path:
        """Return the folder where an uploaded organisation logo is stored."""
        return self.data_dir / "branding"

    @property
    def uploads_dir(self) -> Path:
        """Return the folder where uploaded images are stored."""
        return self.data_dir / "uploads"


def _int_env(name: str, problems: list[str]) -> int:
    """Read a numeric setting; if it is not a whole number or out of range, use the default and note why."""
    default, low, high = NUMBER_SETTINGS[name]
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        problems.append(f"{name}={raw!r} in .env is not a whole number; using {default}.")
        return default
    if not low <= value <= high:
        problems.append(f"{name}={value} in .env is outside {low}-{high}; using {default}.")
        return default
    return value


def load_settings() -> Settings:
    """Load settings from .env (if present) and environment variables."""
    load_dotenv(PROJECT_ROOT / ".env")
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir
    problems: list[str] = []
    return Settings(
        ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434"),
        model_name=os.getenv("MODEL_NAME", "qwen3:8b"),
        ollama_num_ctx=_int_env("OLLAMA_NUM_CTX", problems),
        ollama_timeout=_int_env("OLLAMA_TIMEOUT", problems),
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        session_secret=os.getenv("SESSION_SECRET", ""),
        session_timeout_minutes=_int_env("SESSION_TIMEOUT_MINUTES", problems),
        app_host=os.getenv("APP_HOST", "127.0.0.1").strip(),
        app_port=_int_env("APP_PORT", problems),
        data_dir=data_dir,
        behind_https_proxy=os.getenv("BEHIND_HTTPS_PROXY", "").strip().lower() in {"1", "true", "yes"},
        setting_problems=tuple(problems),
    )


def config_problems(settings: Settings) -> list[str]:
    """List setup mistakes (missing or placeholder values) to show the user at startup."""
    problems = []
    if not (PROJECT_ROOT / ".env").exists():
        problems.append("No .env file found. Copy .env.example to .env and fill it in.")
    if not settings.admin_password or settings.admin_password.startswith(PLACEHOLDER_PREFIX):
        problems.append("ADMIN_PASSWORD in .env is missing or still the placeholder.")
    if not settings.session_secret or settings.session_secret.startswith(PLACEHOLDER_PREFIX):
        problems.append("SESSION_SECRET in .env is missing or still the placeholder.")
    problems.extend(settings.setting_problems)
    if settings.app_host not in LOCAL_ONLY_HOSTS:  # Even with a proxy, the plain-HTTP port would stay open.
        problems.append(
            f"APP_HOST={settings.app_host} lets other computers connect over plain HTTP, so passwords and documents "
            "cross the network unencrypted. Set APP_HOST=127.0.0.1 and share Grimoire through an HTTPS reverse "
            "proxy instead (README: Running as a shared server)."
        )
    return problems


settings = load_settings()
