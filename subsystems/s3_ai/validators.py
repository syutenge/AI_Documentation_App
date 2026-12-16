"""Deterministic checks on AI output. Code, not the AI, decides whether a draft is acceptable."""

import re
from dataclasses import dataclass, field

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


def clean_output(text: str) -> str:
    """Remove thinking tags and a wrapping code fence that small models sometimes add."""
    text = THINK_PATTERN.sub("", text).strip()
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
