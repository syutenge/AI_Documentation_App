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
