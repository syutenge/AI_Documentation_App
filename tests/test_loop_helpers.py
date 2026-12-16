"""Tests for the loop's code-side helpers: calendar and review filtering (no AI needed)."""

from datetime import date

from subsystems.s3_ai.loop import ReviewIssue, filter_review_issues, format_calendar, format_today


def test_format_today_has_no_leading_zero():
    """Dates read '5 March 2026', not '05 March 2026'."""
    assert format_today(date(2026, 3, 5)) == "5 March 2026"


def test_calendar_gives_correct_weekdays():
    """16 December 2026 is a Wednesday, so that Friday is 18 December."""
    calendar = format_calendar(date(2026, 12, 16), days=7)
    assert "- Wednesday 16 December 2026 (today)" in calendar
    assert "- Thursday 17 December 2026 (tomorrow)" in calendar
    assert "- Friday 18 December 2026" in calendar
    assert "- Wednesday 23 December 2026 (one week from today, same weekday)" in calendar


def test_review_filter_drops_known_gap_findings():
    """Findings about [TO BE CONFIRMED] placeholders are removed; real ones are kept."""
    issues = [
        ReviewIssue("low", "The deadline is marked as [TO BE CONFIRMED].", "Fill it in."),
        ReviewIssue("high", "The venue 'Room B' is not in the notes.", "Remove the venue."),
    ]
    assert [i.problem for i in filter_review_issues(issues)] == ["The venue 'Room B' is not in the notes."]


def test_review_filter_drops_non_issues():
    """A 'finding' whose suggestion says nothing is wrong is dropped; real ones are kept."""
    from subsystems.s3_ai.loop import ReviewIssue, filter_review_issues

    issues = [
        ReviewIssue("medium", "The weekday was not in the request.", "No issue, as the date is correct."),
        ReviewIssue("low", "Tone is slightly informal.", "Replace 'pls' with 'please'."),
    ]
    assert [i.problem for i in filter_review_issues(issues)] == ["Tone is slightly informal."]
