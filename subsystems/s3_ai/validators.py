"""Deterministic checks on AI output. Code, not the AI, decides whether a draft is acceptable."""

import re
from dataclasses import dataclass, field
from datetime import date

from subsystems.s3_ai.dates import DateMention, find_dates, nearest_year, relative_dates

# Phrases that signal chatty or low-quality AI writing. Matched case-insensitively.
BANNED_PHRASES = [
    "i hope this helps",
    "as an ai",
    "as a language model",
    "delve",
    "feel free to",
    "certainly!",
]

# Openers that mean the model talked to the user instead of writing only the document.
CHATTY_OPENERS = ("here is", "here's", "sure", "certainly", "below is", "of course")

PLACEHOLDER_PATTERN = re.compile(r"\[TO BE CONFIRMED:?\s*([^\]]*)\]", re.IGNORECASE)
THINK_PATTERN = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
FENCE_PATTERN = re.compile(r"^```[a-zA-Z]*\s*\n(.*?)\n```\s*$", re.DOTALL)
EMOJI_PATTERN = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
# An exclamation mark that is not part of a Markdown image (![...]) or an HTML comment (<!--).
EXCLAMATION_PATTERN = re.compile(r"(?<!<)!(?!\[|--)")

# Kept low because Chinese text needs far fewer characters than English for the same content.
MIN_DOCUMENT_LENGTH = 20


@dataclass(frozen=True)
class DocumentRules:
    """What a draft must contain: taken from the chosen template."""

    required_headings: list[str] = field(default_factory=list)
    required_patterns: list[str] = field(default_factory=list)
    language: str = "English"


# The markers that wrap the user's request in prompts; a small model occasionally copies them into its answer.
REQUEST_MARKER_PATTERN = re.compile(r"^\s*(?:<<<REQUEST|REQUEST>>>)\s*$", re.MULTILINE)


def clean_output(text: str) -> str:
    """Remove thinking tags, copied prompt markers and a wrapping code fence that small models sometimes add."""
    text = REQUEST_MARKER_PATTERN.sub("", THINK_PATTERN.sub("", text)).strip()
    fenced = FENCE_PATTERN.match(text)
    if fenced:
        text = fenced.group(1).strip()
    return text


def find_placeholders(document: str) -> list[str]:
    """List the [TO BE CONFIRMED: ...] gaps in a document, without duplicates."""
    seen: list[str] = []
    for match in PLACEHOLDER_PATTERN.finditer(document):
        item = match.group(1).strip() or "unspecified detail"
        if item not in seen:
            seen.append(item)
    return seen


def _headings(document: str) -> list[str]:
    """Return the text of every Markdown heading, lower-cased and without numbering."""
    found = []
    for line in document.splitlines():
        match = re.match(r"^#{1,6}\s+(.*)$", line.strip())
        if match:
            heading = re.sub(r"^[\d.\s]+", "", match.group(1)).strip(" *").lower()
            found.append(heading)
    return found


def check_document(document: str, rules: DocumentRules) -> list[str]:
    """Return a list of problems found in a draft; an empty list means it passed."""
    problems: list[str] = []
    stripped = document.strip()
    if len(stripped) < MIN_DOCUMENT_LENGTH:
        return ["The document is empty or far too short."]

    if stripped.lower().startswith(CHATTY_OPENERS):
        problems.append("Remove the introductory sentence; output only the document itself.")

    if not stripped.startswith("# "):
        problems.append("Start the document with its title as a '# ' heading.")

    headings = _headings(stripped)
    for required in rules.required_headings:
        if not any(required.lower() in heading for heading in headings):
            problems.append(f"Add the missing section heading: '## {required}'.")

    lower = stripped.lower()
    for phrase in BANNED_PHRASES:
        if phrase in lower:
            problems.append(f"Remove the phrase '{phrase}'.")

    if EXCLAMATION_PATTERN.search(stripped):
        problems.append("Remove exclamation marks; the tone must be formal.")

    if EMOJI_PATTERN.search(stripped):
        problems.append("Remove emojis.")

    # Pattern checks (e.g. "Dear ...", "Yours sincerely") only make sense in English.
    if rules.language == "English":
        for pattern in rules.required_patterns:
            if not re.search(pattern, stripped):
                problems.append(f"The document is missing a required element (expected to match: {pattern}).")

    return problems


# ---------------------------------------------------------------------------
# Grounding checks: catch details the model made up rather than took from the user.
# ---------------------------------------------------------------------------
# Values small models invent when they lack real details. Flagged unless the user wrote them.
FAKE_VALUE_PATTERNS = [
    re.compile(r"\b\d{1,4}\s+(?:\w+\s+){0,2}(?:Business|Main|Example|Sample)\s+(?:Street|Road|Avenue)\b", re.IGNORECASE),
    re.compile(r"\bSingapore\s+(?:123456|000000|111111|654321)\b", re.IGNORECASE),
    re.compile(r"\b(?:John|Jane)\s+(?:Doe|Smith)\b"),
    re.compile(r"\b[\w.-]+@example\.(?:com|org|net)\b", re.IGNORECASE),
    re.compile(r"\+65\s*1234\s*5678|\b1234\s*5678\b"),
    re.compile(r"\bXXX+\b"),
]


def _grounded(mention: DateMention, facts: list[DateMention], relative: set[date], today: date) -> bool:
    """True if a document date matches today, a relative word, or a date the user wrote (same day, month and year)."""
    for fact in facts:
        if (fact.day, fact.month) != (mention.day, mention.month):
            continue
        if mention.year is None:
            return True
        expected = fact.year or nearest_year(fact.day, fact.month, today)
        if mention.year == expected:
            return True
    value = mention.as_date(mention.year or today.year)
    return value is not None and (value == today or value in relative)


def ungrounded_dates(document: str, sources: list[str], today: date) -> list[str]:
    """List dates in the document that the user never gave (directly, in any common format, or as 'today', 'fri', 'next week').

    The year is checked too: '5 Jan' asked for in December means next January, so '5 January' of the
    current year is flagged. Only text the user wrote should be passed as sources, never earlier AI drafts.
    """
    source = " ".join(sources)
    facts = find_dates(source)
    relative = relative_dates(source, today)
    flagged: list[str] = []
    for mention in find_dates(document, include_short_numeric=False):
        impossible = mention.as_date(mention.year or 2000) is None  # 2000 is a leap year, so 29 Feb is allowed.
        if (impossible or not _grounded(mention, facts, relative, today)) and mention.text not in flagged:
            flagged.append(mention.text)
    return flagged


def invented_values(document: str, sources: list[str]) -> list[str]:
    """List typical made-up values (dummy addresses, names, emails, phone numbers) the user did not write."""
    source = " ".join(sources).lower()
    found: list[str] = []
    for pattern in FAKE_VALUE_PATTERNS:
        for match in pattern.finditer(document):
            value = match.group(0)
            if value.lower() not in source and value not in found:
                found.append(value)
    return found


def grounding_problems(document: str, sources: list[str], today: date) -> list[str]:
    """Turn ungrounded dates and invented values into problems the fix step can act on."""
    problems = []
    dates = ungrounded_dates(document, sources, today)
    if dates:
        problems.append(
            "These dates are not in the user's request: " + ", ".join(dates)
            + ". Use only dates the user gave (or today's date for a letter date); otherwise write [TO BE CONFIRMED: date]."
        )
    values = invented_values(document, sources)
    if values:
        problems.append(
            "These details look invented: " + ", ".join(values)
            + ". Replace each with [TO BE CONFIRMED: <what it is>]."
        )
    return problems
