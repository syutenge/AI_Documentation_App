"""Coordinates the other subsystems. The interface calls only the functions in this module."""

from dataclasses import dataclass

from core.config import config_problems, settings
from subsystems.s3_ai.provider import get_provider


@dataclass(frozen=True)
class SystemStatus:
    """Overall readiness of the app, shown on the start page."""

    ai_ok: bool
    ai_message: str
    config_problems: list[str]
    model_name: str


def system_status() -> SystemStatus:
    """Check the AI provider and configuration, returning a summary the interface can display."""
    ai = get_provider().health()
    return SystemStatus(
        ai_ok=ai.ok,
        ai_message=ai.message,
        config_problems=config_problems(settings),
        model_name=settings.model_name,
    )
