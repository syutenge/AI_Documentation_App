"""Coordinates the other subsystems. The interface calls only the functions in this module."""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

from core.config import config_problems, settings
from core.errors import GrimoireError
from subsystems.s2_gateway.auth import ensure_admin
from subsystems.s3_ai.loop import (  # Event types are re-exported here so the interface only imports from S2.
    DocumentSpec,
    GenerationRequest,
    LoopEvent,
    ResultEvent,
    ReviewIssue,
    StepEvent,
    TokenEvent,
    run_generation,
)
from subsystems.s3_ai.provider import Message, get_provider
from subsystems.s4_documents.catalog import ORGANISATION_NAME, TEMPLATES
from subsystems.s5_records.database import init_db
from subsystems.s5_records.privacy import mask_nric

logger = logging.getLogger("grimoire.gateway")

# How many earlier chat messages are sent to the AI with each request (Phase 3 adds compaction).
HISTORY_LIMIT = 8

SUPPORTED_LANGUAGES = ["English", "Chinese (Simplified)", "Tamil", "Bahasa Melayu"]


@dataclass(frozen=True)
class SystemStatus:
    """Overall readiness of the app, shown on the start page."""

    ai_ok: bool
    ai_message: str
    config_problems: list[str]
    model_name: str


@dataclass(frozen=True)
class ErrorEvent:
    """A failure the interface should show to the user instead of crashing."""

    message: str


GatewayEvent = LoopEvent | ErrorEvent


def startup() -> list[str]:
    """Prepare the database and the first admin account; return messages to print in the terminal."""
    init_db(settings.database_path)
    return [ensure_admin()]


def system_status() -> SystemStatus:
    """Check the AI provider and configuration, returning a summary the interface can display."""
    ai = get_provider().health()
    return SystemStatus(
        ai_ok=ai.ok,
        ai_message=ai.message,
        config_problems=config_problems(settings),
        model_name=settings.model_name,
    )


def document_specs() -> dict[str, DocumentSpec]:
    """Convert the template catalog (S4) into the form the AI subsystem (S3) understands."""
    return {
        t.id: DocumentSpec(t.id, t.name, t.description, t.instructions, t.required_headings, t.required_patterns)
        for t in TEMPLATES
    }


def _mask_history(history: list[Message]) -> list[Message]:
    """Mask NRIC numbers in earlier messages and keep only the most recent ones."""
    recent = history[-HISTORY_LIMIT:]
    return [{"role": m["role"], "content": mask_nric(m["content"])} for m in recent]


async def generate(
    user_message: str,
    history: list[Message] | None = None,
    current_document: str = "",
    current_template_id: str | None = None,
    language: str = "English",
) -> AsyncIterator[GatewayEvent]:
    """Run one chat turn through the AI loop, masking NRICs and turning failures into ErrorEvents."""
    if not user_message.strip():
        yield ErrorEvent("Please type a request first.")
        return
    request = GenerationRequest(
        user_message=mask_nric(user_message.strip()),
        specs=document_specs(),
        organisation=ORGANISATION_NAME,
        history=_mask_history(history or []),
        current_document=mask_nric(current_document),
        current_template_id=current_template_id,
        language=language if language in SUPPORTED_LANGUAGES else "English",
    )
    try:
        async for event in run_generation(get_provider(), request):
            # Mask NRICs in AI output too, in case the model reproduces one.
            if isinstance(event, TokenEvent):
                yield event  # Partial tokens are masked once complete, in the ResultEvent.
            elif isinstance(event, ResultEvent):
                yield _masked_result(event)
            else:
                yield event
    except GrimoireError as error:
        logger.warning("Generation failed: %s | %s", error.user_message, error.detail)
        yield ErrorEvent(error.user_message)
    except Exception:  # Last-resort safety net: never crash the interface.
        logger.exception("Unexpected error during generation")
        yield ErrorEvent("Something unexpected went wrong. Please try again.")


def _masked_result(result: ResultEvent) -> ResultEvent:
    """Return a copy of the result with NRIC numbers masked in the document and reply."""
    return replace(result, document=mask_nric(result.document), reply=mask_nric(result.reply))
