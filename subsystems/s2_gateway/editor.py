"""Editor helpers for the interface: Markdown/HTML conversion and the list of templates and languages."""

from subsystems.s2_gateway.orchestrator import SUPPORTED_LANGUAGES
from subsystems.s2_gateway import templates
from subsystems.s4_documents.convert import html_to_markdown, markdown_to_html, sanitize_html

__all__ = ["html_to_markdown", "markdown_to_html", "sanitize_html", "languages", "template_name", "template_names", "template_menu"]


def languages() -> list[str]:
    """Return the document languages the user can choose from."""
    return list(SUPPORTED_LANGUAGES)


def template_name(template_id: str | None) -> str:
    """Return the display name of a document type, or an empty string for a blank page."""
    return templates.get(template_id).name if template_id else ""


def template_names() -> dict[str, str]:
    """Return every template id with its display name."""
    return {t.id: t.name for t in templates.active_templates()}


def template_menu() -> dict[str, list[tuple[str, str]]]:
    """Return templates grouped by category as (name, description) pairs, for the template picker."""
    menu: dict[str, list[tuple[str, str]]] = {}
    for t in templates.active_templates():
        if t.id != "general":
            menu.setdefault(t.category, []).append((t.name, t.description))
    return menu
