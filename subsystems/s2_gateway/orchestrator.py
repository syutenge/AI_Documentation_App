"""Coordinates the other subsystems. The interface calls only the functions in this module."""

import asyncio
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
    ReviewReport,
    StepEvent,
    TokenEvent,
    review_document,
    run_generation,
)
from subsystems.s3_ai.provider import Message, get_provider
from subsystems.s3_ai.retrieval import Example
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s5_records import repositories as repo
from subsystems.s2_gateway import app_settings
from subsystems.s2_gateway import templates
from subsystems.s4_documents.catalog import with_names
from subsystems.s5_records.database import init_db
from subsystems.s5_records.privacy import mask_nric

logger = logging.getLogger("grimoire.gateway")

# The laptop GPU writes one document at a time (Ollama queues the rest). Grimoire keeps its own queue so a
# second person can be told they are waiting, instead of watching "Planning" spin with no explanation.
AI_WRITERS_AT_ONCE = 1
_ai_slots = asyncio.Semaphore(AI_WRITERS_AT_ONCE)
WAITING_NOTE = "Waiting for another document to finish"

# How many earlier chat messages are sent to the AI with each request (older ones are left out).
HISTORY_LIMIT = 8

SUPPORTED_LANGUAGES = ["English", "Chinese (Simplified)", "Tamil", "Bahasa Melayu"]

# Longest message accepted in the chat (about 1,300 English words); longer pastes would crowd out
# the house-style rules in the model's memory.
MAX_REQUEST_CHARS = 8000
# For the on-demand review, only the most recent part of everything the user asked is sent.
REVIEW_REQUEST_CHARS = 4000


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


def document_specs(organisation: str | None = None, clinic: str | None = None,
                   keep: str | None = None) -> dict[str, DocumentSpec]:
    """Convert the templates into the form the AI subsystem (S3) understands, with the current names.

    Only switched-on templates are offered, plus `keep`: the type of the open document, so a document whose
    template an admin has since switched off can still be revised as what it is.
    """
    if organisation is None or clinic is None:
        current = app_settings.current()
        organisation, clinic = organisation or current.organisation_name, clinic or current.clinic_name
    return {
        t.id: DocumentSpec(t.id, t.name, t.description, with_names(t.instructions, organisation, clinic),
                           t.required_headings, t.required_patterns, t.ready_when, templates.local_names(t.id))
        for t in templates.active_templates() + ([templates.get(keep)] if keep and not templates.is_active(keep) else [])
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
    ai_document: str = "",
    approved_document: str = "",
    user: CurrentUser | None = None,
) -> AsyncIterator[GatewayEvent]:
    """Run one chat turn through the AI loop, masking NRICs and turning failures into ErrorEvents."""
    if not user_message.strip():
        yield ErrorEvent("Please type a request first.")
        return
    if len(user_message) > MAX_REQUEST_CHARS:
        yield ErrorEvent(f"Your message is too long ({len(user_message):,} characters). Please keep it under "
                         f"{MAX_REQUEST_CHARS:,} characters, or send long notes in parts.")
        return
    request = GenerationRequest(
        user_message=mask_nric(user_message.strip()),
        specs=document_specs(keep=current_template_id),
        organisation=app_settings.current().organisation_name,
        history=_mask_history(history or []),
        current_document=mask_nric(current_document),
        current_template_id=current_template_id,
        language=language if language in SUPPORTED_LANGUAGES else "English",
        context_tokens=settings.ollama_num_ctx,
        # Facts the user gave or approved: their messages, plus a finalized version they started from.
        user_texts=[mask_nric(m["content"]) for m in (history or []) if m["role"] == "user"]
        + ([mask_nric(approved_document)] if approved_document else []),
        ai_document=mask_nric(ai_document),
        example_pool=example_pool(user),
    )
    if _ai_slots.locked():
        yield StepEvent("plan", "waiting", WAITING_NOTE)
    try:
        async with _ai_slots:
            async for event in _run(request):
                yield event
    except GrimoireError as error:
        logger.warning("Generation failed: %s | %s", error.user_message, error.detail)
        yield ErrorEvent(error.user_message)
    except Exception:  # Last-resort safety net: never crash the interface.
        logger.exception("Unexpected error during generation")
        yield ErrorEvent("Something unexpected went wrong. Please try again.")


async def _run(request: GenerationRequest) -> AsyncIterator[GatewayEvent]:
    """Run the AI loop for one request, masking NRICs in what it returns."""
    async for event in run_generation(get_provider(), request):
        # Mask NRICs in AI output too, in case the model reproduces one.
        if isinstance(event, TokenEvent):
            yield event  # Partial tokens are masked once complete, in the ResultEvent.
        elif isinstance(event, ResultEvent):
            yield _masked_result(event)
        else:
            yield event


def example_pool(user: CurrentUser | None) -> list[Example]:
    """Finalized documents this user's drafts may follow (RAG): their own and shared ones, never excluded ones.

    Read-only: retrieval only reads the latest finalized version of each document and never changes it.
    Finalized documents are left out when an admin has switched examples off in Settings; samples attached
    to templates are always included, because the admin added them to show the layout.
    """
    # Samples an admin attached to a template always guide its layout (they are not finalized records).
    samples = [Example(0, f"{s.name} sample", s.template_id, "English", 1, s.text) for s in templates.layout_samples()]
    if user is None or not app_settings.current().use_examples:
        return samples
    return [Example(r.document_id, r.title, r.template_id, r.language, r.version_no, mask_nric(r.content_md))
            for r in repo.example_candidates(user.id)] + samples


def _masked_result(result: ResultEvent) -> ResultEvent:
    """Return a copy of the result with NRIC numbers masked in the document and reply."""
    return replace(result, document=mask_nric(result.document), reply=mask_nric(result.reply))


async def review(
    current_document: str,
    history: list[Message] | None = None,
    template_id: str | None = None,
    language: str = "English",
) -> ReviewReport | ErrorEvent:
    """Review the page on demand (after the user's edits); returns a report, or an ErrorEvent on failure."""
    if not current_document.strip():
        return ErrorEvent("The page is empty. Ask for a document first.")
    requests = [m["content"] for m in (history or []) if m["role"] == "user"]
    request = GenerationRequest(
        user_message=mask_nric("\n".join(requests)[-REVIEW_REQUEST_CHARS:] or "(no request: the user wrote this document themselves)"),
        specs=document_specs(keep=template_id),
        organisation=app_settings.current().organisation_name,
        current_document=mask_nric(current_document),
        current_template_id=template_id,
        language=language if language in SUPPORTED_LANGUAGES else "English",
        context_tokens=settings.ollama_num_ctx,
    )
    try:
        return await review_document(get_provider(), request)
    except GrimoireError as error:
        logger.warning("Review failed: %s | %s", error.user_message, error.detail)
        return ErrorEvent(error.user_message)
    except Exception:  # Last-resort safety net: never crash the interface.
        logger.exception("Unexpected error during review")
        return ErrorEvent("Something unexpected went wrong. Please try again.")
