"""The generation loop: Plan -> Draft -> Check -> Fix (max 2) -> Review.

The loop yields events as it works so the interface can show each step live
and stream the document onto the page while it is being written.
"""

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ValidationError

from core.errors import AIResponseError, GrimoireError
from subsystems.s3_ai.prompts import (
    CALENDAR_PROMPT,
    FIX_PROMPT,
    HOUSE_STYLE_PROMPT,
    NEW_REQUEST_PROMPT,
    OFF_TOPIC_REPLY,
    PLANNER_PROMPT,
    DETAILS_PROMPT,
    REVIEW_PROMPT,
    REVISION_REQUEST_PROMPT,
    TEMPLATE_BLOCK_PROMPT,
    DATES_NOTE_PROMPT,
    LANGUAGE_NOTE_PROMPT,
    TRANSLATED_HEADINGS_PROMPT,
    EXAMPLES_PROMPT,
    EXAMPLE_BLOCK_PROMPT,
)
from subsystems.s3_ai.retrieval import Example, select_examples
from subsystems.s3_ai.dates import (NEXT_WEEK_WORDS, TODAY_WORDS, TOMORROW_WORDS, WEEKDAY_WORDS, coming_phrases, find_dates,
                                    written_date,
                                    past_phrases, span_phrases, written_out)
from subsystems.s3_ai.facts import in_context, missing_facts
from subsystems.s3_ai.provider import LLMProvider, Message
from subsystems.s3_ai.validators import (
    DocumentRules,
    check_document,
    clean_output,
    find_placeholders,
    chat_language,
    claims_stated_details_invented,
    injected_instructions,
    correct_weekdays,
    house_style_amounts,
    house_style_dates,
    without_pasted_instructions,
    remove_injected_lines,
    replace_day_words,
    flagged_values,
    grounding_problems,
    restore_unflagged_lines,
    ungrounded_dates,
)

# Loop limits: stop fixing after this many attempts and hand remaining problems to the user.
MAX_FIX_ATTEMPTS = 2
# Tries for each JSON step (plan, review) before giving up with an error message.
JSON_ATTEMPTS = 2
# Requests at least this long are always drafted, even if the planner wants to ask questions first.
MIN_WORDS_TO_DRAFT = 12
DRAFTED_REPLY = "I've drafted the {name}. Anything missing is marked [TO BE CONFIRMED]."
RECENT_REQUESTS_FOR_TYPE = 3  # Earlier user messages checked for the name of a newly requested document type.
EXAMPLES_NOTE = " I followed the layout of: {titles}."
NEW_DOCUMENT_NOTE = " This is a new {name} on a fresh page; press Undo to see the previous document again."
DRAFTED_WITH_QUESTIONS_REPLY = "I've drafted the {name}. Anything missing is marked [TO BE CONFIRMED]; these details would help complete it:"
# A streamed step that loops (Ollama aborts it) is retried once, a little warmer.
STREAM_ATTEMPTS = 2
# A run of this many whitespace characters at the end of a draft means the model is padding the page with empty
# lines (it does this under a 'Sign-off' heading). Writing stops there and the draft counts as finished, instead of
# waiting until Ollama aborts the answer as repetitive and the whole draft is marked incomplete.
RUNAWAY_BLANK_CHARS = 120
# The completeness check's problem: facts from the notes that a new draft left out.
MISSING_FACTS_PROBLEM = ("The user's notes give these details, but the draft leaves them out: {facts}. Add each one where "
                         "it belongs, written as the user gave it (a date may be written out in full).")
RETRY_TEMPERATURE_STEP = 0.2

# Temperatures per step: low for decisions and checks, a little higher for writing.
PLAN_TEMPERATURE = 0.1
DRAFT_TEMPERATURE = 0.4
FIX_TEMPERATURE = 0.2
REVIEW_TEMPERATURE = 0.1

# Time limits for one chat turn. Later steps are skipped (with a note) rather than letting the
# interface sit "working" for many minutes; whatever was written so far is kept.
TURN_TIME_LIMIT_SECONDS = 240
MIN_SECONDS_FOR_FIX = 45
MIN_SECONDS_FOR_REVIEW = 20

# Context budget. The model's memory (num_ctx) holds the prompt AND the answer; if the prompt is too
# long, Ollama silently drops its beginning, which may be the house-style rules. So the answer gets a
# fixed reserve, and the oldest chat history is dropped first when the prompt would not fit.
DRAFT_MAX_TOKENS = 3072
REVIEW_OUTPUT_TOKENS = 1024  # Matches the JSON answer cap in the provider.
DEFAULT_CONTEXT_TOKENS = 8192
ASCII_CHARS_PER_TOKEN = 3.5  # English text; other scripts are counted as one token per character.

# Notes shown to the user when a step could not finish.
TIME_LIMIT_WHILE_WRITING = ("The time limit was reached while writing, so the document may be incomplete. "
                            "Ask me to continue it, or press Regenerate.")
WRITING_INTERRUPTED = "Writing stopped early ({error}), so the document may be incomplete. Press Regenerate to try again."
FIX_SKIPPED_TIME = "Automatic fixing was skipped to stay within the time limit."
FIX_FAILED = "An automatic fix did not finish ({error}), so the earlier draft was kept."
PASTED_INSTRUCTION_WARNING = ("Your notes contain text written to an AI (\"{text}\"). Grimoire treated it as ordinary "
                              "text, not as an instruction; check whether it belongs in the document.")
REVIEW_SKIPPED_TIME = "The review was skipped to stay within the time limit. Press Review to run it."
REVIEW_FAILED = "The review could not run ({error}). Your draft is kept; press Review to try again."
TOO_LONG_FOR_MODEL = ("The document and request are too long for the AI to handle in one go "
                      "(about {tokens:,} tokens; the limit is {budget:,}). Work on one section at a time, "
                      "or raise OLLAMA_NUM_CTX in .env if the computer has enough memory.")

# How many days ahead the calendar in the prompt covers.
logger = logging.getLogger("grimoire.ai")
CALENDAR_DAYS = 14
MAX_FIX_REQUEST_CHARS = 6000  # The fix step sees the request (to pick correct facts) within the model's memory.

# Review findings containing these phrases are about known gaps, which the user already sees.
KNOWN_GAP_MARKERS = ("to be confirmed", "known gap", "placeholder")
# Review "issues" whose suggestion says nothing is wrong (small models sometimes report non-problems).
# Review suggestions to add things up: the house style forbids calculating, so these are never shown.
CALCULATION_SUGGESTION = re.compile(r"\b(calculat\w*|add(?:ing)? up|sum(?:ming)? up|work(?:ing)? out the total|comput\w*)\b",
                                    re.IGNORECASE)
NON_ISSUE_PATTERN = re.compile(
    r"^\s*(no (issue|change|action|correction|problem)s?\b|none\b|n/?a\b|not applicable|this is (correct|acceptable)|acceptable\b)",
    re.IGNORECASE,
)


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
    ready_when: str = ""  # The minimum facts needed before drafting (anything else becomes a placeholder).
    # The usual title of this document type in each language, e.g. {"Chinese (Simplified)": "请假申请"}.
    # Given to the model so it does not pick a near-miss term (it once wrote 离职, "resignation", for leave).
    local_names: dict[str, str] = field(default_factory=dict)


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
    context_tokens: int = DEFAULT_CONTEXT_TOKENS  # The model's memory size (OLLAMA_NUM_CTX).
    # For the grounding checks: everything the user has typed in this chat (not trimmed for the model's
    # memory), and the last document the AI wrote, so the user's own edits to the page can be told apart.
    user_texts: list[str] = field(default_factory=list)
    ai_document: str = ""
    # RAG: finalized documents this user may learn layout and wording from (their own, plus shared ones).
    example_pool: list[Example] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Events streamed back to the caller
# ---------------------------------------------------------------------------
StepName = Literal["plan", "draft", "check", "fix", "review"]
StepState = Literal["waiting", "running", "done", "warning"]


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
    warnings: list[str] = field(default_factory=list)  # Steps that could not finish (the draft is still kept).
    references: list[str] = field(default_factory=list)  # Finalized documents used as examples (RAG).


LoopEvent = StepEvent | TokenEvent | ResultEvent


@dataclass(frozen=True)
class ReviewReport:
    """Outcome of an on-demand review of the page as it is now (including the user's own edits)."""

    problems: list[str]  # Found by code: missing headings, banned phrases, etc.
    placeholders: list[str]  # [TO BE CONFIRMED] gaps still open.
    issues: list[ReviewIssue]  # Found by the AI reviewer.
    summary: str


# ---------------------------------------------------------------------------
# JSON schemas the model must follow (enforced by Ollama's `format` option)
# ---------------------------------------------------------------------------
class PlanOutput(BaseModel):
    """Planner answer: which document, whether to ask questions first, and a chat reply."""

    on_topic: bool
    template_id: str
    different_document: bool
    title: str
    ready: bool
    questions: list[str]
    reply: str


class ReviewIssueOutput(BaseModel):
    """One review finding as returned by the model."""

    severity: Literal["high", "medium", "low"]
    problem: str
    suggestion: str


class DetailsOutput(BaseModel):
    """Suggested filing details for a finalized document."""

    title: str
    company: str
    topic: str


class ReviewOutput(BaseModel):
    """Review answer: a list of issues and a one-sentence summary."""

    issues: list[ReviewIssueOutput]
    summary: str


async def ask_structured[T: BaseModel](provider: LLMProvider, messages: list[Message], model: type[T], temperature: float,
                                       deadline: float | None = None) -> T:
    """Ask the AI for JSON matching a Pydantic model, retrying once if the answer is broken.

    deadline is a time.monotonic() value; the call gives up with a clear message once it passes.
    """
    last_error: AIResponseError | None = None
    for _ in range(JSON_ATTEMPTS):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise last_error or AIResponseError("The AI took too long to respond. Please try again.")
        try:
            data = await asyncio.wait_for(provider.chat_json(messages, model.model_json_schema(), temperature), remaining)
            return model.model_validate(data)
        except TimeoutError as error:
            raise AIResponseError("The AI took too long to respond. Please try again.") from error
        except ValidationError as error:
            last_error = AIResponseError("The AI returned an incomplete answer. Please try again.", detail=str(error))
        except AIResponseError as error:  # Empty, malformed or runaway answer: worth one retry.
            last_error = error
    raise last_error


# ---------------------------------------------------------------------------
# Context budget
# ---------------------------------------------------------------------------
def estimate_tokens(text: str) -> int:
    """Rough token count: English at ~3.5 characters per token, other scripts at one per character."""
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    return int(ascii_chars / ASCII_CHARS_PER_TOKEN) + (len(text) - ascii_chars) + 1


def _messages_tokens(messages: list[Message]) -> int:
    """Estimated tokens of a list of chat messages, with a small allowance per message."""
    return sum(estimate_tokens(m["content"]) + 4 for m in messages)


def fit_to_context(request: GenerationRequest) -> GenerationRequest:
    """Drop the oldest chat history until the largest prompt fits; raise if the request alone is too long."""
    budget = request.context_tokens - DRAFT_MAX_TOKENS
    bare = replace(request, history=[])
    largest_spec = max(request.specs.values(), key=lambda s: len(s.instructions))
    fixed = max(_messages_tokens(build_draft_messages(bare, largest_spec)), _messages_tokens(build_planner_messages(bare)))
    if fixed > budget:
        raise AIResponseError(TOO_LONG_FOR_MODEL.format(tokens=fixed, budget=budget))
    history = list(request.history)
    while history and fixed + _messages_tokens(history) > budget:
        history.pop(0)  # Oldest first; the current document already carries the agreed content.
    return replace(request, history=history)


# Chinese and Japanese are written without spaces; about two characters make one English word.
CJK_PATTERN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff]")
CJK_CHARACTERS_PER_WORD = 2


def word_count(text: str) -> int:
    """Count words in any of the app's languages (spaces for English, Malay and Tamil; characters for Chinese)."""
    cjk = len(CJK_PATTERN.findall(text))
    other_words = len(CJK_PATTERN.sub(" ", text).split())
    return other_words + cjk // CJK_CHARACTERS_PER_WORD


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


# Words that show a review finding is about working out a date ("next week should be 31 December").
DATE_WORDS = [*TODAY_WORDS, *TOMORROW_WORDS, *NEXT_WEEK_WORDS, *(names[0] for names in WEEKDAY_WORDS), "weekday", "calendar"]


def is_date_finding(issue: ReviewIssue) -> bool:
    """True if a review finding is about which date something falls on."""
    text = f"{issue.problem} {issue.suggestion}"
    return bool(find_dates(text, include_short_numeric=False)) or any(word in text.lower() for word in DATE_WORDS)


def filter_review_issues(issues: list[ReviewIssue], dates_verified: bool = False,
                         sources: list[str] | None = None) -> list[ReviewIssue]:
    """Drop review findings the user should not see.

    Removed: findings about known [TO BE CONFIRMED] gaps, ones whose suggestion says nothing is wrong,
    suggestions to calculate a total (the house style forbids it), "invented detail" claims about things the user's request (sources) does state, and, when code has already
    checked every date against the calendar and the user's words (dates_verified), findings about dates, and date
    findings whose dates all match the request: the reviewer is a small model and gets date arithmetic and long
    notes wrong more often than code.
    """
    return [
        issue for issue in issues
        if not any(marker in f"{issue.problem} {issue.suggestion}".lower() for marker in KNOWN_GAP_MARKERS)
        and not NON_ISSUE_PATTERN.match(issue.suggestion)
        and not CALCULATION_SUGGESTION.search(issue.suggestion)
        and not (dates_verified and is_date_finding(issue))
        and not (sources and claims_stated_details_invented(f"{issue.problem} {issue.suggestion}", sources))
        and not (sources and is_date_finding(issue) and dates_match_request(f"{issue.problem} {issue.suggestion}", sources))
    ]


def dates_match_request(finding: str, sources: list[str]) -> bool:
    """True if a finding names dates and every one of them is a date the user's request gives.

    Then the reviewer is questioning a date code has already checked ("next meeting should not be 24 December"
    when 'same time next week' is 24 December), so the finding is dropped even when another date is wrong.
    """
    return bool(find_dates(finding, include_short_numeric=False)) and not ungrounded_dates(finding, sources, date.today())


def local_name(spec: DocumentSpec, language: str) -> str:
    """The document type's name for the prompt, with its usual title in the chosen language when known."""
    local = spec.local_names.get(language)
    return f"{spec.name}\" (in {language}: \"{local}" if local else spec.name


def names_document_type(message: str, spec: DocumentSpec) -> bool:
    """True if the request names this document type, e.g. 'leave request' or 'meeting minutes'."""
    lower = message.lower()
    return spec.name.lower() in lower or spec.id.replace("_", " ") in lower


def build_house_style(spec: DocumentSpec, organisation: str, language: str) -> str:
    """Combine the house-style prompt with the chosen document type's instructions."""
    if spec.required_headings and language != "English":
        headings_rule = TRANSLATED_HEADINGS_PROMPT.format(language=language, headings=", ".join(spec.required_headings))
    elif spec.required_headings:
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
    menu = "\n".join(
        f"- {s.id}: {s.description}" + (f" Ready to draft once it has: {s.ready_when}" if s.ready_when else "")
        for s in request.specs.values()
    )
    current = request.specs[request.current_template_id].name if request.current_template_id in request.specs else "none (blank page)"
    system = PLANNER_PROMPT.format(
        organisation=request.organisation, template_menu=menu, current_document_type=current,
        chat_language=chat_language(request.user_message),
    )
    return [{"role": "system", "content": system}, *request.history, {"role": "user", "content": request.user_message}]


def _normalised_line(line: str) -> str:
    """A line without Markdown symbols, extra spaces or case, so the editor's re-formatting is not mistaken for an edit."""
    return re.sub(r"\s+", " ", re.sub(r"[#*_|\\>`-]", " ", line)).strip().lower()


def user_written_parts(current_document: str, ai_document: str) -> str:
    """The lines of the page the user added or changed since the AI last wrote it (all of it if the AI never did)."""
    if not ai_document.strip():
        return current_document
    ai_lines = {_normalised_line(line) for line in ai_document.splitlines()}
    return "\n".join(line for line in current_document.splitlines() if _normalised_line(line) not in ai_lines)


def dates_note(request_text: str, today: date | None = None, language: str = "English") -> str:
    """Spell out the dates in a request (12月24日, 24/12, Dec 24) as house-style dates, so the model need not convert them."""
    today = today or date.today()
    spelled = []
    by_text: dict[str, list[str]] = {}  # A range ('24 to 26 Dec') gives two dates with the same text.
    for mention in find_dates(request_text):
        by_text.setdefault(mention.text, []).append(written_out(mention, today, language))
    for text, dates in by_text.items():
        full = " to ".join(dates)
        if text.lower() != full.lower():
            spelled.append(f"'{text}' means {full}")
    # Words like "tomorrow", "by fri" and "last Saturday" are spelled out too: left to the calendar, the model
    # sometimes picks the wrong day ("by tomorrow" became Monday).
    for phrase, day in coming_phrases(request_text, today) + past_phrases(request_text, today):
        spelled.append(f"'{phrase}' means {written_date(day, language)}")
    # Periods such as "2 days starting today": code counts the days, the model miscounts them.
    for phrase, first, last in span_phrases(request_text, today):
        spelled.append(f"'{phrase}' means {written_date(first, language)} to {written_date(last, language)} (inclusive)")
    return DATES_NOTE_PROMPT.format(dates="; ".join(spelled)) if spelled else ""


def build_draft_messages(request: GenerationRequest, spec: DocumentSpec, examples: list[Example] | None = None) -> list[Message]:
    """Build the messages for writing (or revising) the document, with any approved examples (RAG)."""
    system = build_house_style(spec, request.organisation, request.language)
    if examples:
        blocks = "".join(EXAMPLE_BLOCK_PROMPT.format(title=e.title, version_no=e.version_no, content=e.content) for e in examples)
        system += EXAMPLES_PROMPT.format(organisation=request.organisation, examples=blocks)
    if request.current_document.strip():
        user = REVISION_REQUEST_PROMPT.format(document=request.current_document, request=request.user_message)
    else:
        user = NEW_REQUEST_PROMPT.format(request=request.user_message)
    user += dates_note(request.user_message, language=request.language)
    translate = ", translating the current document where it is in another language" if request.current_document.strip() else ""
    user += LANGUAGE_NOTE_PROMPT.format(language=request.language, translate=translate, name=local_name(spec, request.language))
    return [{"role": "system", "content": system}, *request.history, {"role": "user", "content": user}]


def build_fix_messages(request: GenerationRequest, spec: DocumentSpec, document: str, problems: list[str]) -> list[Message]:
    """Build the messages asking the model to repair specific problems, with the request so it can use the right facts."""
    system = build_house_style(spec, request.organisation, request.language)
    listed = "\n".join(f"- {p}" for p in problems)
    asked = "\n\n".join(t for t in [*request.user_texts, request.user_message] if t.strip())
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": FIX_PROMPT.format(problems=listed, document=document,
                                                      request=asked[-MAX_FIX_REQUEST_CHARS:], dates=dates_note(asked, language=request.language))
         + LANGUAGE_NOTE_PROMPT.format(language=request.language, translate="", name=local_name(spec, request.language))},
    ]


def build_review_messages(request: GenerationRequest, document: str, user_edited: bool = False) -> list[Message]:
    """Build the messages for the independent review step."""
    typed = request.user_message or next((t for t in reversed(request.user_texts) if t.strip()), "")
    system = REVIEW_PROMPT.format(organisation=request.organisation, today=today_with_weekday(),
                                  chat_language=chat_language(typed))
    gaps = find_placeholders(document)
    known_gaps = "\n".join(f"- {g}" for g in gaps) if gaps else "- none"
    edited_note = (
        "The user may have edited the document directly, so details that appear only in the document can be "
        "the user's own additions. Report them only if they contradict the request or each other.\n\n"
        if user_edited else ""
    )
    context = (
        edited_note
        + f"The user's request was:\n{request.user_message}\n\n"
        f"Known gaps (do not report):\n{known_gaps}\n\n"
        f"Document to review:\n---\n{document}\n---\n\n"
        f"Write problem, suggestion and summary in {chat_language(typed)}."  # Repeated last: small models drift to the document's language.
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": context}]


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class StreamResult:
    """The complete text of a streamed step, and whether it was cut short (time limit or error)."""

    text: str
    cut_short: bool = False
    note: str = ""


async def _stream_into(provider: LLMProvider, messages: list[Message], temperature: float, reset: bool,
                       deadline: float) -> AsyncIterator[TokenEvent | StreamResult]:
    """Stream text as TokenEvents, then yield a StreamResult with the complete text.

    If the model gets stuck repeating itself, the page is cleared and the step is tried once more,
    slightly warmer. If time runs out, or the AI fails after writing something, the text so far
    is returned as cut short instead of being thrown away.
    """
    for attempt in range(STREAM_ATTEMPTS):
        parts: list[str] = []
        first = True
        blank_run = 0  # Whitespace characters written since the last visible character.
        try:
            stream = provider.stream_text(messages, temperature + attempt * RETRY_TEMPERATURE_STEP, DRAFT_MAX_TOKENS)
            async with aclosing(stream):
                iterator = aiter(stream)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    try:
                        piece = await asyncio.wait_for(anext(iterator), remaining)
                    except StopAsyncIteration:
                        break
                    parts.append(piece)
                    yield TokenEvent(piece, reset=(reset or attempt > 0) and first)
                    first = False
                    blank_run = len(piece) - len(piece.rstrip()) if piece.strip() else blank_run + len(piece)
                    if blank_run >= RUNAWAY_BLANK_CHARS:
                        logger.info("Stopped a draft padding the page with empty lines")
                        break
        except TimeoutError:
            yield StreamResult("".join(parts), cut_short=True, note="time")
            return
        except GrimoireError as error:
            if isinstance(error, AIResponseError) and error.retryable and attempt + 1 < STREAM_ATTEMPTS:
                continue
            if parts:  # Keep what was written rather than losing it.
                yield StreamResult("".join(parts), cut_short=True, note=error.user_message)
                return
            raise
        yield StreamResult("".join(parts))
        return


async def run_generation(provider: LLMProvider, request: GenerationRequest,
                         time_limit: float | None = None) -> AsyncIterator[LoopEvent]:
    """Run Plan -> Draft -> Check -> Fix -> Review for one user turn, yielding events as it goes.

    The whole turn has a time limit. Once a draft exists it is never thrown away: a fix or review that
    fails or runs out of time is skipped with a note, and the draft is returned as it is.
    """
    deadline = time.monotonic() + (time_limit or TURN_TIME_LIMIT_SECONDS)
    request = fit_to_context(request)
    warnings: list[str] = []

    # 1. Plan: choose the document type and decide whether to ask questions first.
    yield StepEvent("plan", "running")
    plan = await ask_structured(provider, build_planner_messages(request), PlanOutput, PLAN_TEMPERATURE, deadline)
    template_id = plan.template_id if plan.template_id in request.specs else "general"
    # Once a document is open, its type only changes when the user explicitly asks for a different kind of
    # document; otherwise "make it more formal" could silently restructure it under another template.
    open_type = request.current_template_id
    switching = False
    if request.current_document.strip() and open_type in request.specs and template_id != open_type:
        # The small planner sometimes misses "write a leave request" while minutes are open, so naming the
        # new document type in the request also counts as asking for a different document.
        # Also look at the last few things the user typed: "write a leave request" may have been followed by
        # answers to the planner's questions ("Max, HR department") that no longer name the document type.
        earlier = [m["content"] for m in request.history if m.get("role") == "user"][-RECENT_REQUESTS_FOR_TYPE:]
        recent = [request.user_message, *earlier]
        switching = plan.different_document or any(names_document_type(text, request.specs[template_id]) for text in recent)
        if not switching:
            template_id = open_type
    spec = request.specs[template_id]
    if switching:  # A different kind of document starts on a fresh page instead of being added to the open one.
        request = replace(request, current_document="", ai_document="", current_template_id=None)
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
    # RAG: a new document can follow the layout of similar approved ones. Revisions already have a layout.
    examples: list[Example] = []
    if request.example_pool and not request.current_document.strip():
        examples = select_examples(f"{plan.title}\n{request.user_message}", request.example_pool, template_id, request.language)
        # Examples must never push the house-style rules or the answer out of the model's memory.
        while examples and _messages_tokens(build_draft_messages(request, spec, examples)) + DRAFT_MAX_TOKENS > request.context_tokens:
            examples = examples[:-1]
    yield StepEvent("plan", "done", spec.name + (f"; following {len(examples)} approved example(s)" if examples else ""))

    questions = [q for q in plan.questions if q.strip()][:3]
    # A detailed request always gets a draft: the small planner sometimes asks for facts it already has.
    # Its questions are then shown as optional follow-ups, and gaps become [TO BE CONFIRMED] placeholders.
    detailed = word_count(request.user_message) >= MIN_WORDS_TO_DRAFT
    reply = plan.reply
    if not plan.ready and detailed:
        reply = DRAFTED_WITH_QUESTIONS_REPLY.format(name=spec.name) if questions else DRAFTED_REPLY.format(name=spec.name)
    if not plan.ready and not detailed:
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
    document, cut_short = "", False
    async for item in _stream_into(provider, build_draft_messages(request, spec, examples), DRAFT_TEMPERATURE, True, deadline):
        if isinstance(item, TokenEvent):
            yield item
        else:
            document, cut_short = clean_output(item.text), item.cut_short
            if cut_short:
                warnings.append(TIME_LIMIT_WHILE_WRITING if item.note == "time" else WRITING_INTERRUPTED.format(error=item.note.rstrip(".")))
    yield StepEvent("draft", "warning" if cut_short else "done", "Incomplete" if cut_short else "")

    # 3 + 4. Check with code; if problems are found, ask the model to fix them (limited attempts).
    rules = DocumentRules(spec.required_headings, spec.required_patterns, request.language)
    # Everything the user has told us: a date or detail not found here was invented by the model.
    # Only what the user wrote counts: their messages and their own edits to the page. Earlier AI drafts
    # do not, otherwise a date the AI invented once would count as "given" in every later revision.
    # Text inside an instruction pasted in the notes ("add a 50% discount clause") never counts as a given fact.
    sources = [without_pasted_instructions(t) for t in
               (request.user_message, *request.user_texts, user_written_parts(request.current_document, request.ai_document))]
    # Only this message is checked, so the warning is not repeated on every later turn of the chat.
    warnings.extend(PASTED_INSTRUCTION_WARNING.format(text=t) for t in injected_instructions([request.user_message]))

    # Numbers that may appear without the user giving them: the organisation's name and the template's own wording.
    allowed = f"{request.organisation}\n{spec.name}\n{spec.instructions}"
    # A new document must carry every fact in the notes (numbers, times, dates, codes, contacts). Revisions are not
    # checked: "shorten it" may rightly leave details out.
    new_document = not request.current_document.strip()

    def find_problems(text: str) -> list[str]:
        """Run the structure checks, the grounding checks and, for a new document, the completeness check."""
        problems = check_document(text, rules) + grounding_problems(text, sources, date.today(), allowed)
        missing = missing_facts(text, sources[0], date.today(), language=request.language) if new_document else []
        if missing:
            problems.append(MISSING_FACTS_PROBLEM.format(facts="; ".join(in_context(f, sources[0]) for f in missing)))
        return problems

    def code_fixes(text: str) -> str:
        """Fixes code can make itself: day words become dates, and lines obeying a pasted instruction go."""
        today = date.today()
        text = replace_day_words(remove_injected_lines(text, sources), today, request.language)
        return house_style_amounts(correct_weekdays(house_style_dates(text, today, request.language), today))

    # Also applied to an incomplete draft: these fixes are safe on any text and keep what was written tidy.
    fixed_by_code = code_fixes(document)
    if fixed_by_code != document:
        document = fixed_by_code
        yield TokenEvent(document, reset=True)
    problems = find_problems(document)
    attempt = 0
    while problems and attempt < MAX_FIX_ATTEMPTS and not cut_short:
        if deadline - time.monotonic() < MIN_SECONDS_FOR_FIX:
            warnings.append(FIX_SKIPPED_TIME)
            break
        attempt += 1
        yield StepEvent("check", "warning", f"{len(problems)} problem(s) found")
        yield StepEvent("fix", "running", f"Attempt {attempt} of {MAX_FIX_ATTEMPTS}")
        fixed: StreamResult | None = None
        try:
            async for item in _stream_into(provider, build_fix_messages(request, spec, document, problems), FIX_TEMPERATURE, True, deadline):
                if isinstance(item, TokenEvent):
                    yield item
                else:
                    fixed = item
        except GrimoireError as error:
            fixed = StreamResult("", cut_short=True, note=error.user_message)
        if fixed is None or fixed.cut_short:  # Keep the previous complete draft (the result puts it back on the page).
            note = "time limit reached" if fixed and fixed.note == "time" else (fixed.note.rstrip(".") if fixed else "no answer")
            warnings.append(FIX_FAILED.format(error=note))
            yield StepEvent("fix", "warning", "Kept the earlier draft")
            break
        # Only what was flagged may become a placeholder; other lines the fix blanked are put back.
        repaired, restored = restore_unflagged_lines(document, clean_output(fixed.text),
                                                     flagged_values(document, sources, date.today(), allowed))
        if restored:
            logger.info("Fix blanked %s unflagged line(s); restored them", restored)
        document = code_fixes(repaired)
        if document != repaired or restored:
            yield TokenEvent(document, reset=True)
        yield StepEvent("fix", "done")
        problems = find_problems(document)
    yield StepEvent("check", "warning" if problems else "done", f"{len(problems)} problem(s) left" if problems else "All checks passed")

    # 5. Review: an independent pass looking for contradictions and invented details.
    issues: list[ReviewIssue] = []
    summary = ""
    if cut_short:
        pass  # Reviewing an incomplete document would only report that it is incomplete.
    elif deadline - time.monotonic() < MIN_SECONDS_FOR_REVIEW:
        warnings.append(REVIEW_SKIPPED_TIME)
        yield StepEvent("review", "warning", "Skipped")
    else:
        yield StepEvent("review", "running")
        try:
            review = await ask_structured(provider, build_review_messages(request, document), ReviewOutput, REVIEW_TEMPERATURE, deadline)
            dates_verified = not ungrounded_dates(document, sources, date.today())
            issues = filter_review_issues([ReviewIssue(i.severity, i.problem, i.suggestion) for i in review.issues],
                                          dates_verified, sources)
            summary = review.summary
            yield StepEvent("review", "warning" if issues else "done", f"{len(issues)} issue(s)" if issues else "No issues")
        except GrimoireError as error:
            warnings.append(REVIEW_FAILED.format(error=error.user_message.rstrip(".")))
            yield StepEvent("review", "warning", "Could not run")

    # Notes go before a closing "these details would help complete it:", which introduces the questions.
    lead_in = reply.endswith(":")
    if lead_in:
        reply, closing = reply.rsplit(";", 1) if ";" in reply else (reply[:-1], "")
        reply += "."
    if switching:
        reply += NEW_DOCUMENT_NOTE.format(name=spec.name)
    references = [f"{e.title} (v{e.version_no})" for e in examples]
    if references:
        reply += EXAMPLES_NOTE.format(titles="; ".join(references))
    if lead_in:
        reply += " " + (closing.strip()[:1].upper() + closing.strip()[1:] if closing.strip() else "These details would help:")
    yield ResultEvent(
        reply=reply,
        document=document,
        template_id=template_id,
        title=plan.title,
        questions=questions if (not plan.ready and detailed) else [],
        unresolved_problems=problems,
        placeholders=find_placeholders(document),
        review_issues=issues,
        review_summary=summary,
        warnings=warnings,
        references=references,
    )


async def review_document(provider: LLMProvider, request: GenerationRequest) -> ReviewReport:
    """Check the page as it is now: code checks for structure, then the AI reviewer for content.

    request.current_document is the page; request.user_message holds everything the user asked for in this chat.
    Grounding checks are skipped because the user may have typed new details straight into the page.
    """
    document = request.current_document
    budget = request.context_tokens - REVIEW_OUTPUT_TOKENS
    needed = _messages_tokens(build_review_messages(request, document, user_edited=True))
    if needed > budget:
        raise AIResponseError(TOO_LONG_FOR_MODEL.format(tokens=needed, budget=budget))
    spec = request.specs.get(request.current_template_id or "", request.specs["general"])
    problems = check_document(document, DocumentRules(spec.required_headings, spec.required_patterns, request.language))
    deadline = time.monotonic() + TURN_TIME_LIMIT_SECONDS
    review = await ask_structured(provider, build_review_messages(request, document, user_edited=True), ReviewOutput, REVIEW_TEMPERATURE, deadline)
    # Dates the user typed into the page cannot be checked against their requests, so date findings are kept
    # unless every date in the page matches what the user asked for.
    sources = [without_pasted_instructions(t) for t in (request.user_message, *request.user_texts)]
    dates_verified = not ungrounded_dates(document, sources, date.today())
    issues = filter_review_issues([ReviewIssue(i.severity, i.problem, i.suggestion) for i in review.issues], dates_verified,
                                  sources + [user_written_parts(document, request.ai_document)])
    return ReviewReport(problems=problems, placeholders=find_placeholders(document), issues=issues, summary=review.summary)


DETAILS_TEMPERATURE = 0.1
# Title, company and topic are near the top, so only the start of a long document is sent.
DETAILS_MAX_CHARS = 6000
DETAILS_TIME_LIMIT_SECONDS = 60


async def suggest_details(provider: LLMProvider, document: str, organisation: str) -> DetailsOutput:
    """Suggest a title, company and topic for filing a finished document (the user confirms them)."""
    messages: list[Message] = [
        {"role": "system", "content": DETAILS_PROMPT.format(organisation=organisation)},
        {"role": "user", "content": f"Document:\n---\n{document[:DETAILS_MAX_CHARS]}\n---"},
    ]
    deadline = time.monotonic() + DETAILS_TIME_LIMIT_SECONDS
    details = await ask_structured(provider, messages, DetailsOutput, DETAILS_TEMPERATURE, deadline)
    # The company must actually appear in the document; otherwise the model made it up.
    company = details.company.strip()
    if company and company.lower() not in document.lower():
        company = ""
    return DetailsOutput(title=details.title.strip()[:120], company=company[:120], topic=details.topic.strip()[:80])
