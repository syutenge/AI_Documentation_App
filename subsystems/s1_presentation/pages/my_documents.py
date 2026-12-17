"""'My documents' page: a user's own finalized documents, to find, read, download, export or continue."""

from fastapi.responses import RedirectResponse
from nicegui import run, ui

from core.errors import GrimoireError
from subsystems.s1_presentation.components.preview import PREVIEW_CSS, show_preview
from subsystems.s1_presentation.session import current_user, log_out, seconds_left, touch
from subsystems.s2_gateway import records
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s2_gateway.library import LibraryRow, VersionInfo, group_by_month

TIMEOUT_CHECK_SECONDS = 30
ANY = ""  # Value of the "any type" choice.


class MyDocumentsPage:
    """Builds the page and handles its actions for one browser tab."""

    def __init__(self, user: CurrentUser):
        """Remember the logged-in user."""
        self.user = user

    def build(self) -> None:
        """Create the header, the filters and the list."""
        ui.add_css(PREVIEW_CSS)
        with ui.header().classes("items-center bg-slate-800"):
            ui.label("Grimoire").classes("text-xl font-bold")
            ui.space()
            ui.button("Workspace", icon="edit_note", on_click=lambda: ui.navigate.to("/")).props("flat color=white dense")
            if self.user.is_admin:
                ui.button("Admin", icon="admin_panel_settings", on_click=lambda: ui.navigate.to("/admin")).props("flat color=white dense")
            ui.label(self.user.username).classes("text-sm")
            ui.button("Log out", on_click=self.logout).props("flat color=white dense")

        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-2"):
            ui.label("My documents").classes("text-2xl font-semibold")
            ui.label("Everything you have finalized. These are permanent records: they cannot be changed or deleted. "
                     "To change one, choose \"New version\" - the old version stays as it was.").classes("text-sm text-gray-500")
            options = records.my_filters(self.user)
            with ui.row().classes("w-full items-end gap-2"):
                self.f_search = ui.input("Search title, company or topic").props("outlined dense clearable").classes("w-64")
                self.f_type = ui.select({ANY: "Any type", **options.templates}, value=ANY, label="Type").props("outlined dense").classes("w-48")
                self.f_from = ui.input("From").props("outlined dense type=date stack-label").classes("w-40")
                self.f_to = ui.input("To").props("outlined dense type=date stack-label").classes("w-40")
                ui.button("Clear", on_click=self.clear_filters).props("flat dense")
                ui.space()
                ui.button("Export to Excel", icon="table_view", on_click=self.export).props("outline dense")\
                    .tooltip("Download this list (with the current filters) as an Excel file")
            for control in (self.f_type, self.f_from, self.f_to):
                control.on_value_change(self.refresh)
            self.f_search.on("keydown.enter", self.refresh)
            self.f_search.on("blur", self.refresh)
            self.f_search.on("clear", self.refresh)
            self.result_label = ui.label("").classes("text-sm text-gray-600 mt-2")
            self.box = ui.column().classes("w-full gap-1")
        self.refresh()
        ui.timer(TIMEOUT_CHECK_SECONDS, self.check_timeout)

    def _filters(self) -> dict:
        """The current filter values, as the service expects them."""
        return {"search": self.f_search.value or "", "template_id": self.f_type.value or "",
                "date_from": self.f_from.value or None, "date_to": self.f_to.value or None}

    def clear_filters(self) -> None:
        """Reset every filter and show all documents."""
        for control, value in ((self.f_search, ""), (self.f_type, ANY), (self.f_from, ""), (self.f_to, "")):
            control.set_value(value)
        self.refresh()

    def refresh(self) -> None:
        """Run the query with the current filters and redraw the list."""
        touch()
        try:
            items = records.my_documents(self.user, **self._filters())
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        self.result_label.set_text(f"{len(items)} document(s)")
        self.box.clear()
        with self.box:
            if not items:
                ui.label("Nothing here yet. Documents appear here after you Finalize them in the workspace."
                         if not any(self._filters().values()) else "No documents match these filters.").classes("text-gray-500")
            for month, rows in group_by_month(items).items():
                ui.label(f"{month} ({len(rows)})").classes("text-md font-semibold mt-3 text-slate-700")
                for row in rows:
                    self._document_row(row)

    def _document_row(self, row: LibraryRow) -> None:
        """One document: a summary line that expands to its versions."""
        caption = " · ".join(part for part in (
            row.template_name, row.company, row.topic, row.language, row.created, f"{row.version_count} version(s)",
        ) if part)
        with ui.expansion(row.title, caption=caption, icon="description").classes("w-full border rounded") as panel:
            body = ui.column().classes("w-full")
        panel.on_value_change(lambda e, b=body, doc_id=row.id: self._show_versions(b, doc_id) if e.value else None)

    def _show_versions(self, box, document_id: int) -> None:
        """Fill an expanded document with its versions and actions."""
        box.clear()
        try:
            versions = records.my_versions(self.user, document_id)
        except GrimoireError as error:
            with box:
                ui.label(error.user_message).classes("text-red-600")
            return
        with box:
            ui.button("New version", icon="edit_document", on_click=lambda: self.new_version(document_id))\
                .props("unelevated dense").tooltip("Open the latest version in the workspace to make changes")
            for version in versions:
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label(f"Version {version.version_no}").classes("font-medium w-24")
                    ui.label(version.created).classes("text-sm text-gray-600 grow")
                    ui.button("View", icon="visibility", on_click=lambda v=version: self.preview(v)).props("flat dense")
                    for file in version.files:
                        ui.button(file.format.upper(), icon="download",
                                  on_click=lambda f=file: self.download(f.id)).props("outline dense")

    def preview(self, version: VersionInfo) -> None:
        """Show a finalized version in a read-only dialog."""
        touch()
        try:
            html = records.my_preview(self.user, version.id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative")
            return
        show_preview(f"Version {version.version_no} (read only)", html)

    async def download(self, file_id: int) -> None:
        """Check the file's fingerprint, then send it to the browser."""
        touch()
        try:
            path, name = await run.io_bound(records.my_file, self.user, file_id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative", multi_line=True, timeout=8000)
            return
        ui.download(path, name)

    async def export(self) -> None:
        """Download the filtered list as an Excel file."""
        touch()
        try:
            data, name = await run.io_bound(records.my_documents_xlsx, self.user, **self._filters())
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        ui.download(data, name)

    def new_version(self, document_id: int) -> None:
        """Open a new chat holding the latest version, so the user can change it and finalize the next version."""
        touch()
        try:
            chat_id = records.start_new_version(self.user, document_id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative")
            return
        ui.navigate.to(f"/?chat={chat_id}")

    def check_timeout(self) -> None:
        """Log out after inactivity, like the workspace."""
        if seconds_left() <= 0 or current_user() is None:
            log_out()
            ui.navigate.to("/login?expired=1")

    def logout(self) -> None:
        """Log out and return to the login page."""
        log_out()
        ui.navigate.to("/login")


def register() -> None:
    """Register the page at /documents."""

    @ui.page("/documents", title="Grimoire - My documents")
    def my_documents_page() -> RedirectResponse | None:
        """Show the page to logged-in users; others go to the login page."""
        user = current_user()
        if user is None:
            return RedirectResponse("/login")
        if user.must_change_password:
            return RedirectResponse("/password")
        touch()  # Opening the page counts as activity.
        MyDocumentsPage(user).build()
        return None
