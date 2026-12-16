"""The generation loop: Plan -> Draft -> Check -> Fix (max 2) -> Review.

The loop yields events as it works so the interface can show each step live
and stream the document onto the page while it is being written.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ValidationError

from core.errors import AIResponseError
from subsystems.s3_ai.prompts import (
    CALENDAR_PROMPT,
    FIX_PROMPT,
    HOUSE_STYLE_PROMPT,
    NEW_REQUEST_PROMPT,
    OFF_TOPIC_REPLY,
    PLANNER_PROMPT,
    REVIEW_PROMPT,
    REVISION_REQUEST_PROMPT,
    TEMPLATE_BLOCK_PROMPT,
)
from subsystems.s3_ai.provider import LLMProvider, Message
from subsystems.s3_ai.validators import (
    DocumentRules,
    check_document,
    clean_output,
    find_placeholders,
    grounding_problems,
)

# Loop limits: stop fixing after this many attempts and hand remaining problems to the user.
MAX_FIX_ATTEMPTS = 2
# Tries for each JSON step (plan, review) before giving up with an error message.
JSON_ATTEMPTS = 2

# Temperatures per step: low for decisions and checks, a little higher for writing.
PLAN_TEMPERATURE = 0.1
DRAFT_TEMPERATURE = 0.4
FIX_TEMPERATURE = 0.2
REVIEW_TEMPERATURE = 0.1

# How many days ahead the calendar in the prompt covers.
CALENDAR_DAYS = 14

# Review findings containing these phrases are about known gaps, which the user already sees.
KNOWN_GAP_MARKERS = ("to be confirmed", "known gap", "placeholder")


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DocumentSpec:
    """A document type as the AI subsystem sees it (built from the template catalog by the gateway)."""

    id: str
    name: str
    description: str
    instructions: str
    required_headings: list[str] = field(default_factory=list)
    required_patterns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GenerationRequest:
    """Everything the loop needs for one user turn."""

    user_message: str
    specs: dict[str, DocumentSpec]
    organisation: str
    history: list[Message] = field(default_factory=list)  # Earlier turns, oldest first.
    current_document: str = ""  # The page as it is now, including the user's edits.
    current_template_id: str | None = None
    language: str = "English"


# ---------------------------------------------------------------------------
# Events streamed back to the caller
# ---------------------------------------------------------------------------
StepName = Literal["plan", "draft", "check", "fix", "review"]
StepState = Literal["running", "done", "warning"]


@dataclass(frozen=True)
class StepEvent:
    """A loop step started or finished (shown as the live step list)."""

    step: StepName
    state: StepState
    detail: str = ""


@dataclass(frozen=True)
class TokenEvent:
    """A piece of document text. reset=True means start the page again (used when a fix rewrites it)."""

    text: str
    reset: bool = False


@dataclass(frozen=True)
class ReviewIssue:
    """One problem found by the review step."""

    severity: str
    problem: str
    suggestion: str


@dataclass(frozen=True)
class ResultEvent:
    """The final outcome of the turn."""

    reply: str
    document: str
    template_id: str
    title: str
    needs_input: bool = False
    questions: list[str] = field(default_factory=list)
    unresolved_problems: list[str] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    review_issues: list[ReviewIssue] = field(default_factory=list)
    review_summary: str = ""


LoopEvent = StepEvent | TokenEvent | ResultEvent


# ---------------------------------------------------------------------------
# JSON schemas the model must follow (enforced by Ollama's `format` option)
# ---------------------------------------------------------------------------
class PlanOutput(BaseModel):
    """Planner answer: which document, whether to ask questions first, and a chat reply."""

    on_topic: bool
    template_id: str
    title: str
    ready: bool
    questions: list[str]
    reply: str


class ReviewIssueOutput(BaseModel):
    """One review finding as returned by the model."""

    severity: Literal["high", "medium", "low"]
    problem: str
    suggestion: str


class ReviewOutput(BaseModel):
    """Review answer: a list of issues and a one-sentence summary."""

    issues: list[ReviewIssueOutput]
    summary: str


async def ask_structured[T: BaseModel](provider: LLMProvider, messages: list[Message], model: type[T], temperature: float) -> T:
    """Ask the AI for JSON matching a Pydantic model, retrying once if the answer is broken."""
    last_error: AIResponseError | None = None
    for _ in range(JSON_ATTEMPTS):
        try:
            data = await provider.chat_json(messages, model.model_json_schema(), temperature)
            return model.model_validate(data)
        except ValidationError as error:
            last_error = AIResponseError("The AI returned an incomplete answer. Please try again.", detail=str(error))
        except AIResponseError as error:  # Empty, malformed or runaway answer: worth one retry.
            last_error = error
    raise last_error


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------
def format_today(today: date | None = None) -> str:
    """Format a date as '16 December 2026' (works on Windows, unlike %-d)."""
    today = today or date.today()
    return f"{today.day} {today:%B %Y}"


def today_with_weekday(today: date | None = None) -> str:
    """Format today as 'Wednesday 16 December 2026'; without the weekday the model guesses it wrongly."""
    today = today or date.today()
    return f"{today:%A} {format_today(today)}"


def format_calendar(today: date | None = None, days: int = CALENDAR_DAYS) -> str:
    """List today and the coming days with weekdays, so the model never has to work out dates."""
    today = today or date.today()
    lines = []
    for offset in range(days + 1):
        day = today + timedelta(days=offset)
        labels = {0: " (today)", 1: " (tomorrow)", 7: " (one week from today, same weekday)", 14: " (two weeks from today)"}
        label = labels.get(offset, "")
        lines.append(f"- {day:%A} {format_today(day)}{label}")
    return CALENDAR_PROMPT.format(days="\n".join(lines))


def filter_review_issues(issues: list[ReviewIssue]) -> list[ReviewIssue]:
    """Drop review findings about known [TO BE CONFIRMED] gaps; small models report them despite instructions."""
    return [
        issue for issue in issues
        if not any(marker in f"{issue.problem} {issue.suggestion}".lower() for marker in KNOWN_GAP_MARKERS)
    ]


def build_house_style(spec: DocumentSpec, organisation: str, language: str) -> str:
    """Combine the house-style prompt with the chosen document type's instructions."""
    if spec.required_headings:
        headings = ", ".join(f"'## {h}'" for h in spec.required_headings)
        headings_rule = f"Use exactly these section headings, in this order: {headings}."
    else:
        headings_rule = ""
    return HOUSE_STYLE_PROMPT.format(
        organisation=organisation, today=today_with_weekday(), language=language, calendar=format_calendar()
    ) + TEMPLATE_BLOCK_PROMPT.format(
        name=spec.name, instructions=spec.instructions, headings_rule=headings_rule
    )


def build_planner_messages(request: GenerationRequest) -> list[Message]:
    """Build the messages for the planning step."""
    menu = "\n".join(f"- {s.id}: {s.description}" for s in request.specs.values())
    current = request.specs[request.current_template_id].name if request.current_template_id in request.specs else "none (blank page)"
    system = PLANNER_PROMPT.format(
        organisation=request.organisation, template_menu=menu, current_document_type=current
    )
    return [{"role": "system", "content": system}, *request.history, {"role": "user", "content": request.user_message}]


def build_draft_messages(request: GenerationRequest, spec: DocumentSpec) -> list[Message]:
    """Build the messages for writing (or revising) the document."""
    system = build_house_style(spec, request.organisation, request.language)
    if request.current_document.strip():
        user = REVISION_REQUEST_PROMPT.format(document=request.current_document, request=request.user_message)
    else:
        user = NEW_REQUEST_PROMPT.format(request=request.user_message)
    return [{"role": "system", "content": system}, *request.history, {"role": "user", "content": user}]


def build_fix_messages(request: GenerationRequest, spec: DocumentSpec, document: str, problems: list[str]) -> list[Message]:
    """Build the messages asking the model to repair specific problems."""
    system = build_house_style(spec, request.organisation, request.language)
    listed = "\n".join(f"- {p}" for p in problems)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": FIX_PROMPT.format(problems=listed, document=document)},
    ]


def build_review_messages(request: GenerationRequest, document: str) -> list[Message]:
    """Build the messages for the independent review step."""
    system = REVIEW_PROMPT.format(
        organisation=request.organisation, today=today_with_weekday(), calendar=format_calendar()
    )
    gaps = find_placeholders(document)
    known_gaps = "\n".join(f"- {g}" for g in gaps) if gaps else "- none"
    context = (
        f"The user's request was:\n{request.user_message}\n\n"
        f"Known gaps (do not report):\n{known_gaps}\n\n"
        f"Document to review:\n---\n{document}\n---"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": context}]


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------
async def _stream_into(provider: LLMProvider, messages: list[Message], temperature: float, reset: bool) -> AsyncIterator[TokenEvent | str]:
    """Stream text as TokenEvents, then yield the complete text as a final plain string."""
    parts: list[str] = []
    first = True
    async for piece in provider.stream_text(messages, temperature):
        parts.append(piece)
        yield TokenEvent(piece, reset=reset and first)
        first = False
    yield "".join(parts)


async def run_generation(provider: LLMProvider, request: GenerationRequest) -> AsyncIterator[LoopEvent]:
    """Run Plan -> Draft -> Check -> Fix -> Review for one user turn, yielding events as it goes."""
    # 1. Plan: choose the document type and decide whether to ask questions first.
    yield StepEvent("plan", "running")
    plan = await ask_structured(provider, build_planner_messages(request), PlanOutput, PLAN_TEMPERATURE)
    template_id = plan.template_id if plan.template_id in request.specs else "general"
    spec = request.specs[template_id]
    if not plan.on_topic:
        # Code, not the model, writes the refusal so off-topic requests are handled consistently.
        yield StepEvent("plan", "done", "Not a document request")
        yield ResultEvent(
            reply=OFF_TOPIC_REPLY,
            document=request.current_document,
            template_id=request.current_template_id or "general",
            title="",
            needs_input=True,
        )
        return
    yield StepEvent("plan", "done", spec.name)

    if not plan.ready:
        questions = [q for q in plan.questions if q.strip()][:3]
        yield ResultEvent(
            reply=plan.reply,
            document=request.current_document,
            template_id=request.current_template_id or template_id,
            title=plan.title,
            needs_input=True,
            questions=questions,
        )
        return

    # 2. Draft: stream the document onto the page.
    yield StepEvent("draft", "running")
    document = ""
    async for item in _stream_into(provider, build_draft_messages(request, spec), DRAFT_TEMPERATURE, reset=True):
        if isinstance(item, TokenEvent):
            yield item
        else:
            document = clean_output(item)
    yield StepEvent("draft", "done")

    # 3 + 4. Check with code; if problems are found, ask the model to fix them (limited attempts).
    rules = DocumentRules(spec.required_headings, spec.required_patterns, request.language)
    # Everything the user has told us: a date or detail not found here was invented by the model.
    sources = [request.user_message, request.current_document, *(m["content"] for m in request.history)]

    def find_problems(text: str) -> list[str]:
        """Run the structure checks and the grounding checks on a draft."""
        return check_document(text, rules) + grounding_problems(text, sources, date.today())

    problems = find_problems(document)
    attempt = 0
    while problems and attempt < MAX_FIX_ATTEMPTS:
        attempt += 1
        yield StepEvent("check", "warning", f"{len(problems)} problem(s) found")
        yield StepEvent("fix", "running", f"Attempt {attempt} of {MAX_FIX_ATTEMPTS}")
        async for item in _stream_into(provider, build_fix_messages(request, spec, document, problems), FIX_TEMPERATURE, reset=True):
            if isinstance(item, TokenEvent):
                yield item
            else:
                document = clean_output(item)
        yield StepEvent("fix", "done")
        problems = find_problems(document)
    yield StepEvent("check", "warning" if problems else "done", f"{len(problems)} problem(s) left" if problems else "All checks passed")

    # 5. Review: an independent pass looking for contradictions and invented details.
    yield StepEvent("review", "running")
    review = await ask_structured(provider, build_review_messages(request, document), ReviewOutput, REVIEW_TEMPERATURE)
    issues = filter_review_issues([ReviewIssue(i.severity, i.problem, i.suggestion) for i in review.issues])
    yield StepEvent("review", "warning" if issues else "done", f"{len(issues)} issue(s)" if issues else "No issues")

    yield ResultEvent(
        reply=plan.reply,
        document=document,
        template_id=template_id,
        title=plan.title,
        unresolved_problems=problems,
        placeholders=find_placeholders(document),
        review_issues=issues,
        review_summary=review.summary,
    )
