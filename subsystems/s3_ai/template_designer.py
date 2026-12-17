"""Turn a sample document into a proposed template (name, sections, writing instructions), for an admin to check.

The AI describes structure; code then removes anything that looks like a fact copied from the sample (dates,
NRICs, emails, phone numbers, amounts), keeps every field within its limits, and makes sure the instructions
contain the two house rules: missing facts become [TO BE CONFIRMED], and the writer never calculates.
"""

import re
import time

from pydantic import BaseModel

from subsystems.s3_ai.dates import find_dates
from subsystems.s3_ai.loop import ask_structured
from subsystems.s3_ai.prompts import TEMPLATE_FROM_SAMPLE_PROMPT
from subsystems.s3_ai.provider import LLMProvider, Message

DESIGN_TEMPERATURE = 0.2
DESIGN_TIME_LIMIT_SECONDS = 120
SAMPLE_CHARS_FOR_AI = 8000  # The model's memory also needs room for the answer.
MAX_HEADINGS = 10
# Facts that must never end up in a template, whatever the model writes.
FACT_PATTERNS = [
    re.compile(r"\b[STFGM]\s?\d{7}\s?[A-Z]\b", re.IGNORECASE),  # NRIC / FIN
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"),  # email
    re.compile(r"(?<!\d)(?:\+65\s?)?[689]\d{3}\s?\d{4}(?!\d)"),  # Singapore phone number
    re.compile(r"(?:S\$|SGD|\$|RM|USD)\s?\d[\d,]*(?:\.\d+)?", re.IGNORECASE),  # amount of money
]
MAX_READY_FACTS = 2  # More than this and Grimoire would question users before every draft.
PLACEHOLDER_RULE = "- Write any fact that is not given as [TO BE CONFIRMED: ...]; never guess names, dates or amounts."
CALCULATION_RULE = "- Do not add up, total or calculate anything; write [TO BE CONFIRMED: total] if a total is not given."


class TemplateProposal(BaseModel):
    """The template the AI proposes from a sample."""

    name: str
    category: str
    description: str
    headings: list[str]
    instructions: str
    ready_when: str = ""
    name_chinese: str = ""
    name_malay: str = ""


def _has_fact(line: str) -> bool:
    """True if a line contains a date, ID, email, phone number or amount (copied from the sample)."""
    return bool(find_dates(line, include_short_numeric=False)) or any(p.search(line) for p in FACT_PATTERNS)


def _shorten_ready_when(text: str) -> str:
    """Keep at most two facts in 'needs before drafting', e.g. 'the project, date, attendees and ...' -> 'the project and date.'."""
    parts = [p.strip(" .") for p in re.split(r",|\band\b|;", text) if p.strip(" .")]
    if len(parts) <= MAX_READY_FACTS:
        return text.strip()
    return " and ".join(parts[:MAX_READY_FACTS]) + "."


def clean_proposal(proposal: TemplateProposal) -> TemplateProposal:
    """Remove copied facts, tidy headings, and make sure the house rules are in the instructions."""
    headings: list[str] = []
    for heading in proposal.headings:
        heading = re.sub(r"^[\s#*\d.)-]+", "", re.sub(r"[#*`|<>\[\]]", "", heading)).strip()[:60]
        if heading and not _has_fact(heading) and heading.lower() not in {h.lower() for h in headings}:
            headings.append(heading)
    lines = [line.rstrip() for line in proposal.instructions.splitlines() if line.strip() and not _has_fact(line)]
    lines = [line if line.lstrip().startswith("-") else f"- {line.strip()}" for line in lines]
    text = "\n".join(lines)
    if "to be confirmed" not in text.lower():
        lines.append(PLACEHOLDER_RULE)
    # Only an explicit prohibition counts: "list each item with its total amount" is not one.
    if not re.search(r"\b(?:do not|don't|never)\b[^.\n]{0,20}\b(?:add|total|calculat|sum|work out)", text, re.IGNORECASE):
        lines.append(CALCULATION_RULE)
    name = proposal.name.strip()
    return TemplateProposal(
        name=("Custom Document" if _has_fact(name) or not name else name)[:60],
        category=proposal.category.strip()[:40] or "General office",
        description=("" if _has_fact(proposal.description) else proposal.description.strip())[:300],
        headings=headings[:MAX_HEADINGS],
        instructions="\n".join(lines)[:3000],
        ready_when=("" if _has_fact(proposal.ready_when) else _shorten_ready_when(proposal.ready_when))[:200],
        name_chinese=proposal.name_chinese.strip()[:60],
        name_malay=proposal.name_malay.strip()[:60],
    )


async def propose_template(provider: LLMProvider, sample_text: str, kind: str, organisation: str,
                           categories: list[str]) -> TemplateProposal:
    """Ask the AI to describe a sample document as a template, then clean what it returns."""
    messages: list[Message] = [
        {"role": "system", "content": TEMPLATE_FROM_SAMPLE_PROMPT.format(
            organisation=organisation, kind=kind, categories=", ".join(categories))},
        {"role": "user", "content": f"Sample document:\n---\n{sample_text[:SAMPLE_CHARS_FOR_AI]}\n---"},
    ]
    deadline = time.monotonic() + DESIGN_TIME_LIMIT_SECONDS
    proposal = clean_proposal(await ask_structured(provider, messages, TemplateProposal, DESIGN_TEMPERATURE, deadline))
    # "General Office" should join the existing "General office" category, not start a new one.
    same = next((c for c in categories if c.lower() == proposal.category.lower()), None)
    return proposal.model_copy(update={"category": same}) if same else proposal
