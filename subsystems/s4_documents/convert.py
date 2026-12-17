"""Converts documents between Markdown (what the AI writes) and HTML (what the editor shows)."""

import re

import markdown as markdown_lib
import nh3
import pypandoc

from core.errors import ExportError

# HTML tags and attributes allowed in the editor; anything else (scripts, event handlers) is removed.
ALLOWED_TAGS = {
    "h1", "h2", "h3", "h4", "p", "br", "hr", "strong", "b", "em", "i", "u", "s", "blockquote",
    "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "a", "img", "span", "div", "code", "pre",
}
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}, "img": {"src", "alt", "width", "height"}, "td": {"align"}, "th": {"align"}}

MARKDOWN_EXTENSIONS = ["tables", "sane_lists"]

# Pandoc escapes square brackets; placeholders must stay as [TO BE CONFIRMED: ...] for the AI and the checks.
ESCAPED_BRACKET_PATTERN = re.compile(r"\\([\[\]])")

# Pandoc writes line breaks as "\" + newline; the Markdown renderer only understands two trailing spaces.
BACKSLASH_BREAK_PATTERN = re.compile(r"\\\n")

# A table needs a blank line before it in Markdown; small models sometimes leave it out.
TABLE_WITHOUT_GAP_PATTERN = re.compile(r"([^\n|])\n(\|[^\n]*\|\n\|[\s:|-]+\|)")


def sanitize_html(html: str) -> str:
    """Remove anything unsafe (scripts, event handlers, unknown tags) from HTML."""
    return nh3.clean(html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRIBUTES)


def markdown_to_html(markdown_text: str) -> str:
    """Convert AI-written Markdown into safe HTML for the editor."""
    fixed = TABLE_WITHOUT_GAP_PATTERN.sub(r"\1\n\n\2", markdown_text)
    return sanitize_html(markdown_lib.markdown(fixed, extensions=MARKDOWN_EXTENSIONS))


def html_to_markdown(html: str) -> str:
    """Convert the editor's HTML (including the user's edits) back into Markdown for the AI and export."""
    if not html.strip():
        return ""
    try:
        text = pypandoc.convert_text(sanitize_html(html), "gfm-raw_html", format="html", extra_args=["--wrap=none", "--sandbox"])
    except (OSError, RuntimeError) as error:
        raise ExportError("Could not read the document from the editor.", detail=str(error)) from error
    text = text.replace("\r\n", "\n")  # Pandoc on Windows uses CRLF line endings.
    text = BACKSLASH_BREAK_PATTERN.sub("  \n", text)
    return ESCAPED_BRACKET_PATTERN.sub(r"\1", text).strip()
