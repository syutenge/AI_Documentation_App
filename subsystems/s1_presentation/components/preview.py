"""Read-only document preview shared by the admin library and "My documents"."""

from nicegui import ui

# Document styling for the read-only preview (matches the workspace editor).
PREVIEW_CSS = """
    .doc-preview h1 { font-size: 1.6rem; font-weight: 700; margin: 8px 0; line-height: 1.3; }
    .doc-preview h2 { font-size: 1.2rem; font-weight: 600; margin: 12px 0 4px; }
    .doc-preview h3 { font-size: 1.05rem; font-weight: 600; margin: 10px 0 4px; }
    .doc-preview p { margin: 6px 0; }
    .doc-preview ul, .doc-preview ol { margin: 6px 0 6px 24px; }
    .doc-preview ul { list-style: disc; } .doc-preview ol { list-style: decimal; }
    .doc-preview table { border-collapse: collapse; margin: 8px 0; }
    .doc-preview th, .doc-preview td { border: 1px solid #ccc; padding: 4px 8px; }
"""


def show_preview(heading: str, html: str) -> None:
    """Open a dialog showing already-sanitised document HTML, read only."""
    with ui.dialog() as dialog, ui.card().classes("w-[800px] max-w-full"):
        ui.label(heading).classes("text-sm text-gray-500")
        with ui.scroll_area().classes("h-[60vh] w-full border rounded p-4 bg-white"):
            ui.html(html, sanitize=False).classes("doc-preview")  # Already sanitised by the converter.
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.open()
