"""Loads Grimoire's settings from the .env file into one typed Settings object."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Placeholder values from .env.example that must be changed before real use.
PLACEHOLDER_PREFIX = "CHANGE_ME"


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
    def uploads_dir(self) -> Path:
        """Return the folder where uploaded images are stored."""
        return self.data_dir / "uploads"


def _int_env(name: str, default: int) -> int:
    """Read an integer environment variable, falling back to a default if missing or invalid."""
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def load_settings() -> Settings:
    """Load settings from .env (if present) and environment variables."""
    load_dotenv(PROJECT_ROOT / ".env")
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir
    return Settings(
        ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434"),
        model_name=os.getenv("MODEL_NAME", "qwen3:8b"),
        ollama_num_ctx=_int_env("OLLAMA_NUM_CTX", 8192),
        ollama_timeout=_int_env("OLLAMA_TIMEOUT", 180),
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        session_secret=os.getenv("SESSION_SECRET", ""),
        session_timeout_minutes=_int_env("SESSION_TIMEOUT_MINUTES", 30),
        app_host=os.getenv("APP_HOST", "127.0.0.1"),
        app_port=_int_env("APP_PORT", 8080),
        data_dir=data_dir,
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
    return problems


settings = load_settings()
