"""Tests for the deterministic output checks and NRIC masking (no AI needed)."""

from subsystems.s3_ai.validators import DocumentRules, check_document, clean_output, find_placeholders
from subsystems.s5_records.privacy import mask_nric

GOOD_MINUTES = """# Minutes of the Project Meeting

## Meeting Details
Date: 5 March 2026

## Attendees
Tan Wei Ming, Priya

## Discussion
1. Budget was approved.

## Action Items
| No. | Action | Owner | Deadline |
|---|---|---|---|
| 1 | Send quotation | Priya | [TO BE CONFIRMED: deadline] |

## Next Meeting
[TO BE CONFIRMED: date and time]
"""

MINUTES_RULES = DocumentRules(
    required_headings=["Meeting Details", "Attendees", "Discussion", "Action Items", "Next Meeting"]
)


def test_good_document_passes():
    """A well-formed document produces no problems."""
    assert check_document(GOOD_MINUTES, MINUTES_RULES) == []


def test_missing_heading_is_reported():
    """Removing a required section is caught."""
    broken = GOOD_MINUTES.replace("## Action Items", "## Tasks")
    assert any("Action Items" in p for p in check_document(broken, MINUTES_RULES))


def test_chatty_opener_and_banned_phrase_are_reported():
    """Talking to the user and banned phrases are caught."""
    chatty = "Here is your document.\n" + GOOD_MINUTES + "\nI hope this helps!"
    problems = check_document(chatty, MINUTES_RULES)
    assert any("introductory" in p for p in problems)
    assert any("i hope this helps" in p for p in problems)
    assert any("exclamation" in p for p in problems)


def test_markdown_image_is_not_an_exclamation():
    """'![logo](...)' must not count as an exclamation mark."""
    with_image = GOOD_MINUTES + "\n![Grimoire logo](logo.png)\n"
    assert check_document(with_image, MINUTES_RULES) == []


def test_empty_document_is_reported():
    """An empty answer fails immediately."""
    assert check_document("  ", MINUTES_RULES) == ["The document is empty or far too short."]


def test_letter_patterns_only_checked_in_english():
    """'Dear'/'Yours sincerely' checks apply to English letters only."""
    rules_en = DocumentRules(required_patterns=[r"(?m)^\**Dear "], language="English")
    rules_zh = DocumentRules(required_patterns=[r"(?m)^\**Dear "], language="Chinese (Simplified)")
    letter = "# 信函\n\n尊敬的先生：\n\n这是一封正式信函，内容足够长以通过长度检查。"
    assert check_document(letter, rules_en)
    assert check_document(letter, rules_zh) == []


def test_clean_output_removes_think_and_fences():
    """Thinking tags and a wrapping code fence are stripped."""
    raw = "<think>planning...</think>\n```markdown\n# Title\nBody\n```"
    assert clean_output(raw) == "# Title\nBody"


def test_find_placeholders_lists_unique_gaps():
    """Placeholders are listed once each, in order."""
    assert find_placeholders(GOOD_MINUTES) == ["deadline", "date and time"]


def test_mask_nric():
    """NRIC/FIN numbers keep only the last 3 digits and the letter."""
    assert mask_nric("NRIC S1234567D and fin g7654321k.") == "NRIC S****567D and fin G****321K."


def test_mask_nric_ignores_other_codes():
    """Similar-looking codes that are not NRICs are left alone."""
    assert mask_nric("Invoice INV12345678 and postal code 123456") == "Invoice INV12345678 and postal code 123456"


# --- Grounding checks (dates and invented details) ---------------------------
from datetime import date as _date

from subsystems.s3_ai.validators import grounding_problems, invented_values, ungrounded_dates

TODAY = _date(2026, 12, 16)  # A Wednesday.


def test_dates_from_relative_words_are_grounded():
    """'today', 'fri' and 'next week' resolve to real dates, so they are not flagged."""
    doc = "Date: 16 December 2026. Chase vendor by 18 December 2026. Next meeting 23 December 2026."
    assert ungrounded_dates(doc, ["mtg today, chase vendor by fri, next mtg same time next week"], TODAY) == []


def test_invented_date_is_flagged():
    """A date the user never gave (the model guessing a delivery date) is flagged."""
    doc = "The order arrived on 30 December 2026."
    assert ungrounded_dates(doc, ["our chairs arrived 2 weeks late"], TODAY) == ["30 December 2026"]


def test_explicit_dates_are_grounded():
    """Dates the user wrote in short forms ('31 Dec', '5/1') are accepted."""
    doc = "Draft brochure by 31 December 2026. Leave on 5 January 2027."
    assert ungrounded_dates(doc, ["brochure by 31 Dec", "leave on 5/1"], TODAY) == []


def test_dummy_address_is_flagged_unless_user_wrote_it():
    """Placeholder-looking addresses are flagged, but not when the user typed them."""
    doc = "Grimoire Pte Ltd\n123 Business Street\nSingapore 123456"
    assert invented_values(doc, ["write a letter"]) == ["123 Business Street", "Singapore 123456"]
    assert invented_values(doc, ["our address is 123 Business Street, Singapore 123456"]) == []


def test_grounding_problems_are_actionable():
    """Problems tell the fix step what to replace."""
    problems = grounding_problems("Delivered 30 December 2026 to 1 Main Street.", ["letter"], TODAY)
    assert len(problems) == 3 and "TO BE CONFIRMED" in problems[0]  # The date, the street number and the address.
