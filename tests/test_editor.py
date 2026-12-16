"""Tests for undo history and Markdown/HTML conversion (no AI or browser needed)."""

from subsystems.s1_presentation.components.history import EditHistory
from subsystems.s4_documents.convert import html_to_markdown, markdown_to_html


def test_undo_redo_steps_through_ai_changes():
    """Each recorded change is one undo step; redo restores it."""
    history = EditHistory("")
    history.record("<p>AI draft 1</p>")
    history.record("<p>AI draft 2</p>")
    assert history.undo() == "<p>AI draft 1</p>"
    assert history.undo() == ""
    assert history.undo() is None
    assert history.redo() == "<p>AI draft 1</p>"


def test_typing_is_grouped_into_one_step():
    """Fast typing becomes a single undo step."""
    history = EditHistory("<p>A</p>")
    history.record("<p>AB</p>", typing=True)
    history.record("<p>ABC</p>", typing=True)
    assert history.undo() == "<p>A</p>"


def test_new_change_clears_redo():
    """After undoing, a new change discards the redo steps."""
    history = EditHistory("")
    history.record("one")
    history.undo()
    history.record("two")
    assert not history.can_redo()


def test_markdown_to_html_handles_tables_and_strips_scripts():
    """Tables render (even without a blank line before them) and scripts are removed."""
    html = markdown_to_html("# Title\nIntro\n| A | B |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>")
    assert "<table>" in html and "<h1>" in html
    assert "<script" not in html


def test_round_trip_keeps_line_breaks():
    """Lines like 'Date: ...' / 'Time: ...' stay on separate lines after a round trip (no stray backslashes)."""
    original = "## Meeting Details\n\nDate: 16 December 2026  \nTime: 3:00 pm  \nVenue: Room 2"
    markdown = html_to_markdown(markdown_to_html(original))
    assert "\\" not in markdown
    html = markdown_to_html(markdown)
    assert html.count("<br") == 2


def test_round_trip_keeps_placeholders():
    """Placeholders survive editor HTML -> Markdown so the AI and checks still see them."""
    markdown = html_to_markdown(markdown_to_html("## Details\n\nDeadline: [TO BE CONFIRMED: deadline]"))
    assert "[TO BE CONFIRMED: deadline]" in markdown
    assert markdown.startswith("## Details")
