"""Template catalog: the document types Grimoire can write, with their structure and writing instructions."""

from dataclasses import dataclass, field

# Fictional organisation used in all templates and examples.
ORGANISATION_NAME = "Grimoire Pte Ltd"


@dataclass(frozen=True)
class Template:
    """One document type: what it is for, its required headings and extra writing instructions."""

    id: str
    name: str
    category: str
    description: str
    instructions: str
    required_headings: list[str] = field(default_factory=list)
    # Regular expressions the English version must contain (e.g. a salutation in a letter).
    required_patterns: list[str] = field(default_factory=list)


TEMPLATES: list[Template] = [
    Template(
        id="leave_request",
        name="Leave Request",
        category="HR",
        description="An employee's request for annual, medical, compassionate or other leave.",
        instructions=(
            "Write a leave request form addressed to the employee's manager.\n"
            "- Include a table in 'Leave Details' with: leave type, start date, end date, number of working days, and whether it is a half day.\n"
            "- Do not count working days yourself. If the number of days is not given, write [TO BE CONFIRMED: number of working days].\n"
            "- 'Work Coverage' states who covers urgent work and how to reach the employee, if given.\n"
            "- End with an 'Approval' section containing blank lines for the manager's decision, name, signature and date."
        ),
        required_headings=["Employee Details", "Leave Details", "Reason", "Work Coverage", "Approval"],
    ),
    Template(
        id="formal_letter",
        name="Formal Letter",
        category="General office",
        description="A formal business letter to an external party (client, supplier, authority).",
        instructions=(
            "Write a formal business letter from Grimoire Pte Ltd.\n"
            "- Do not write Grimoire's own address: the company letterhead provides it.\n"
            "- After the title, give today's date exactly as stated at the top of these instructions.\n"
            "- Then the recipient's name, title, organisation and address. Use [TO BE CONFIRMED: ...] for any part the user did not give.\n"
            "- Mention only dates the user gave (for example a delivery date); never guess one.\n"
            "- Add a bold subject line beginning 'Re:'.\n"
            "- Use 'Dear <name>,' with 'Yours sincerely,' or 'Dear Sir/Madam,' with 'Yours faithfully,'.\n"
            "- Keep it to three to five short paragraphs, then the sender's name and job title."
        ),
        required_patterns=[r"(?m)^\**Dear ", r"Yours (sincerely|faithfully)"],
    ),
    Template(
        id="meeting_minutes",
        name="Meeting Minutes",
        category="General office",
        description="Formal minutes of a meeting, often written from rough notes or a transcript.",
        instructions=(
            "Turn the user's notes into formal minutes, even if the notes are messy or incomplete.\n"
            "- 'Meeting Details': date, time, venue and chairperson. Write [TO BE CONFIRMED: venue] (etc.) for any not stated.\n"
            "- 'Attendees': list who was present and who was absent, exactly as stated. Do not add reasons for absence.\n"
            "- 'Discussion': one short numbered item per topic with the key points and decisions.\n"
            "- 'Action Items': a table with columns No., Action, Owner, Deadline. "
            "Only give a deadline that the notes state; otherwise write [TO BE CONFIRMED: deadline].\n"
            "- 'Next Meeting': date and time if mentioned, taken from the calendar."
        ),
        required_headings=["Meeting Details", "Attendees", "Discussion", "Action Items", "Next Meeting"],
    ),
    Template(
        id="general",
        name="General Document",
        category="General",
        description="Any other office document that does not match a specific template.",
        instructions="Choose a sensible professional structure for this kind of document, with clear section headings.",
    ),
]

TEMPLATES_BY_ID: dict[str, Template] = {t.id: t for t in TEMPLATES}


def get_template(template_id: str) -> Template:
    """Return the template with this id, or the general template if the id is unknown."""
    return TEMPLATES_BY_ID.get(template_id, TEMPLATES_BY_ID["general"])
