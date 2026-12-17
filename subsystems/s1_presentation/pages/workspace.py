"""The main workspace: chat list on the left, chat in the middle, the document page on the right."""

import asyncio
import json
import time

from fastapi.responses import RedirectResponse
from nicegui import background_tasks, run, ui

from core.errors import GrimoireError
from subsystems.s1_presentation.components.history import EditHistory
from subsystems.s1_presentation.session import current_user, log_out, seconds_left, touch
from subsystems.s2_gateway import app_settings, chats, documents, editor as doc_editor
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s2_gateway.orchestrator import (
    ErrorEvent,
    ResultEvent,
    ReviewReport,
    StepEvent,
    TokenEvent,
    generate,
    review,
    system_status,
)

# How often the page is redrawn while the AI is streaming (seconds).
STREAM_RENDER_INTERVAL = 0.15
# How often an edited page is saved to the browser's local storage (seconds).
DRAFT_SAVE_INTERVAL = 2.0
# Show a warning this many seconds before the inactivity logout.
TIMEOUT_WARNING_SECONDS = 120

STEP_LABELS = {"plan": "Planning", "draft": "Drafting", "check": "Checking", "fix": "Fixing", "review": "Reviewing"}
STEP_STYLE = {
    "waiting": ("hourglass_top", "purple"),
    "running": ("autorenew", "blue"),
    "done": ("check_circle", "green"),
    "warning": ("warning", "orange"),
    "idle": ("radio_button_unchecked", "grey"),
}
EDITOR_TOOLBAR = [
    ["bold", "italic", "underline", "strike"],
    ["unordered", "ordered", "quote", "hr"],
    ["left", "center", "right"],
    ["removeFormat"],
]
BLANK_PAGE_HINT = "Your document will appear here. Describe what you need in the chat, or paste rough notes."


def draft_key(user_id: int, chat_id: int) -> str:
    """Local-storage key for a chat's unsaved draft, tied to this database so a reset never brings old drafts back."""
    return f"grimoire:draft:{app_settings.database_id()}:{user_id}:{chat_id}"


class Workspace:
    """Builds the workspace page and handles everything that happens on it for one browser tab."""

    def __init__(self, user: CurrentUser):
        """Set up empty state for the logged-in user."""
        self.user = user
        self.chat_id: int | None = None
        self.template_id: str | None = None
        self.language = "English"
        self.history = EditHistory()
        self.task: asyncio.Task | None = None
        self.last_request: tuple[str, str] | None = None  # (message, page before the AI changed it)
        self.setting_page = False  # True while code (not the user) changes the editor.
        self.draft_dirty = False
        self.timeout_warned = False
        self.steps: dict[str, ui.chip] = {}

    # ------------------------------------------------------------------ layout
    def build(self) -> None:
        """Create the page layout."""
        ui.add_css("""
            .q-editor__content table { border-collapse: collapse; margin: 8px 0; }
            .q-editor__content th, .q-editor__content td { border: 1px solid #ccc; padding: 4px 8px; }
            .q-editor__content h1 { font-size: 1.6rem; font-weight: 700; margin: 8px 0; }
            .q-editor__content h2 { font-size: 1.2rem; font-weight: 600; margin: 12px 0 4px; }
        """)
        with ui.header().classes("items-center bg-slate-800"):
            ui.label("Grimoire").classes("text-xl font-bold")
            self.status_label = ui.label("").classes("text-sm text-red-200")
            ui.space()
            ui.button("My documents", icon="folder_open", on_click=lambda: ui.navigate.to("/documents")).props("flat color=white dense")
            if self.user.is_admin:
                ui.button("Admin", icon="admin_panel_settings", on_click=lambda: ui.navigate.to("/admin")).props("flat color=white dense")
            ui.button(icon="key", on_click=lambda: ui.navigate.to("/password")).props("flat color=white dense").tooltip("Change password")
            ui.label(f"{self.user.username}{' (admin)' if self.user.is_admin else ''}").classes("text-sm")
            ui.button("Log out", on_click=self.logout).props("flat color=white dense")

        with ui.left_drawer(value=True).classes("bg-slate-50 p-3").props("width=260 bordered"):
            ui.button("New document", icon="add", on_click=self.new_chat).classes("w-full")
            ui.button("Templates", icon="library_books", on_click=self.show_templates).props("outline").classes("w-full mt-1")
            ui.label("Your documents").classes("text-xs text-gray-500 mt-3")
            self.chat_list = ui.column().classes("w-full gap-1")

        with ui.splitter(value=38, limits=(25, 60)).classes("w-full h-[calc(100vh-72px)]") as splitter:
            with splitter.before:
                self._build_chat_panel()
            with splitter.after:
                self._build_editor_panel()

        ui.timer(DRAFT_SAVE_INTERVAL, self.save_draft_if_dirty)
        ui.timer(30, self.check_timeout)

    def _build_chat_panel(self) -> None:
        """Create the chat panel: title, messages, step list and the input box."""
        with ui.column().classes("w-full h-full p-3 gap-2 no-wrap"):
            with ui.row().classes("w-full items-center no-wrap"):
                self.title_label = ui.label("New document").classes("text-lg font-semibold truncate")
                ui.space()
                self.language_select = ui.select(doc_editor.languages(), value="English", on_change=self.change_language).props("dense outlined").classes("w-44")
            self.scroll = ui.scroll_area().classes("w-full grow border rounded bg-white")
            with self.scroll:
                self.messages = ui.column().classes("w-full gap-2 p-2")
            with ui.row().classes("w-full gap-1"):
                for key, label in STEP_LABELS.items():
                    self.steps[key] = ui.chip(label, icon=STEP_STYLE["idle"][0], color="grey-3").props("dense square")
            with ui.row().classes("w-full items-end no-wrap gap-2"):
                self.input = ui.textarea(placeholder="Describe the document you need, or paste notes...").props("outlined autogrow dense").classes("grow")
                self.input.on("keydown.enter.exact.prevent", self.send)
                self.send_button = ui.button(icon="send", on_click=self.send).props("round")
                self.stop_button = ui.button(icon="stop", on_click=self.stop).props("round color=red")
                self.stop_button.set_visibility(False)
            ui.label("Enter to send, Shift+Enter for a new line").classes("text-xs text-gray-400")

    def _build_editor_panel(self) -> None:
        """Create the document panel: toolbar with undo/redo/regenerate and the editor."""
        with ui.column().classes("w-full h-full p-3 gap-2 no-wrap"):
            with ui.row().classes("w-full items-center gap-1"):
                self.type_label = ui.label("Blank page").classes("text-sm text-gray-500")
                ui.space()
                self.undo_button = ui.button(icon="undo", on_click=self.undo).props("flat dense").tooltip("Undo")
                self.redo_button = ui.button(icon="redo", on_click=self.redo).props("flat dense").tooltip("Redo")
                self.regen_button = ui.button("Regenerate", icon="refresh", on_click=self.regenerate).props("flat dense")
                self.review_button = ui.button("Review", icon="fact_check", on_click=self.review_page).props("flat dense")
                self.review_button.tooltip("Check the page as it is now, including your own edits")
                self.finalize_button = ui.button("Finalize", icon="download", on_click=self.open_finalize).props("unelevated dense color=primary")
                self.finalize_button.tooltip("Save the final copy permanently and download it as Word / PDF")
            self.editor = ui.editor(placeholder=BLANK_PAGE_HINT, on_change=self.on_editor_change).classes("w-full grow")
            self.editor.props["toolbar"] = EDITOR_TOOLBAR
            self.editor.props("content-class=bg-white min-h-full")
        self._refresh_buttons()

    # ------------------------------------------------------------------ startup
    async def start(self, chat_id: int | None = None) -> None:
        """After the browser connects: show AI status, then open the requested chat, the latest one, or a new one."""
        status = await run.io_bound(system_status)
        if not status.ai_ok:
            self.status_label.set_text(status.ai_message)
        my_chats = chats.list_my_chats(self.user)
        if chat_id is not None and any(c.id == chat_id for c in my_chats):
            await self.open_chat(chat_id)
        elif my_chats:
            await self.open_chat(my_chats[0].id)
        else:
            await self.new_chat()

    # ------------------------------------------------------------------ chat list
    def refresh_chat_list(self) -> None:
        """Redraw the sidebar list of chats."""
        self.chat_list.clear()
        with self.chat_list:
            for chat in chats.list_my_chats(self.user):
                selected = chat.id == self.chat_id
                with ui.row().classes(
                    "w-full items-center no-wrap rounded px-2 py-1 cursor-pointer "
                    + ("bg-blue-100" if selected else "hover:bg-slate-200")
                ).on("click", lambda _, cid=chat.id: self.open_chat(cid)):
                    with ui.column().classes("grow gap-0 min-w-0"):
                        ui.label(chat.title).classes("text-sm truncate w-full")
                        ui.label(f"{doc_editor.template_name(chat.template_id) or 'Blank'} - {chat.updated_at}").classes("text-xs text-gray-500")
                    ui.button(icon="delete", on_click=lambda cid=chat.id: self.confirm_delete(cid)).props("flat dense round size=sm").on("click.stop", lambda: None)

    async def new_chat(self) -> None:
        """Start a new chat with a blank page."""
        touch()
        if self._busy():
            return
        chat = chats.start_chat(self.user, self.language)
        await self.open_chat(chat.id)

    async def open_chat(self, chat_id: int) -> None:
        """Show a chat's messages and restore its draft (from this browser, or the AI's last version)."""
        touch()
        if self._busy():
            return
        try:
            chat, messages = chats.open_chat(self.user, chat_id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative")
            return
        self.chat_id, self.template_id, self.language = chat.id, chat.template_id, chat.language
        self.last_request = None
        self.title_label.set_text(chat.title)
        self.type_label.set_text(doc_editor.template_name(chat.template_id) or "Blank page")
        self.language_select.set_value(chat.language)
        self.messages.clear()
        for message in messages:
            if message.role == "user":
                self._show_user_message(message.content)
            else:
                self._show_assistant_text(message.content)
        for chip in self.steps.values():
            self._style_chip(chip, "idle")

        draft = await self._load_local_draft()
        if draft is None:
            latest = chats.latest_document(self.user, chat_id)
            draft = doc_editor.markdown_to_html(latest) if latest else ""
        self._set_page(draft)
        self.history.reset(draft)
        self.refresh_chat_list()
        self._refresh_buttons()
        self._scroll_down()

    def confirm_delete(self, chat_id: int) -> None:
        """Ask before deleting a chat, explaining what is kept and what is lost."""
        if self._busy():
            return
        kept = chats.finalized_count(self.user, chat_id)
        with ui.dialog() as dialog, ui.card():
            ui.label("Delete this chat?").classes("text-lg font-semibold")
            ui.label("The chat history and any unsaved draft will be permanently removed.")
            if kept:
                ui.label(f"{kept} finalized document(s) from this chat are kept in the records.").classes("text-green-700")
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Delete", color="red", on_click=lambda: self.delete_chat(chat_id, dialog))
        dialog.open()

    async def delete_chat(self, chat_id: int, dialog) -> None:
        """Delete the chat and its local draft, then move to another chat."""
        touch()
        dialog.close()
        chats.delete_my_chat(self.user, chat_id)
        ui.run_javascript(f"localStorage.removeItem({json.dumps(draft_key(self.user.id, chat_id))})")
        ui.notify("Chat deleted.")
        remaining = chats.list_my_chats(self.user)
        if chat_id == self.chat_id or not remaining:
            self.chat_id = None
            if remaining:
                await self.open_chat(remaining[0].id)
            else:
                await self.new_chat()
        else:
            self.refresh_chat_list()

    def change_language(self, event) -> None:
        """Save the chosen document language for this chat."""
        touch()
        if self.chat_id is None or event.value == self.language:
            return
        self.language = event.value
        chats.set_chat_language(self.user, self.chat_id, event.value)

    # ------------------------------------------------------------------ messages
    def _scroll_down(self) -> None:
        """Keep the newest message in view."""
        self.scroll.scroll_to(percent=1.0)

    def _show_user_message(self, text: str) -> None:
        """Add the user's message to the chat."""
        with self.messages:
            ui.chat_message(text, name=self.user.username, sent=True).classes("w-full")
        self._scroll_down()

    def _show_assistant_text(self, text: str) -> None:
        """Add a plain assistant message to the chat."""
        with self.messages:
            ui.chat_message(text, name="Grimoire").classes("w-full")
        self._scroll_down()

    def _show_result(self, result: ResultEvent) -> None:
        """Show the assistant's reply with questions, open gaps, check results and review findings."""
        with self.messages:
            with ui.chat_message(name="Grimoire").classes("w-full"):
                ui.label(result.reply)
                if result.questions:
                    with ui.column().classes("gap-0 mt-1"):
                        for question in result.questions:
                            ui.label(f"- {question}")
                if result.placeholders:
                    ui.label("Still to confirm: " + "; ".join(result.placeholders)).classes("text-sm text-amber-800 mt-1")
                if result.unresolved_problems:
                    ui.label("Automatic checks could not fix: " + "; ".join(result.unresolved_problems)).classes("text-sm text-orange-700 mt-1")
                if result.review_issues:
                    ui.label("Review found:").classes("text-sm font-semibold mt-1")
                    for issue in result.review_issues:
                        ui.label(f"[{issue.severity}] {issue.problem} Suggestion: {issue.suggestion}").classes("text-sm")
                elif result.review_summary and not result.needs_input:
                    ui.label(f"Review: {result.review_summary}").classes("text-sm text-green-700 mt-1")
                for warning in result.warnings:
                    ui.label(warning).classes("text-sm text-orange-700 mt-1")
        self._scroll_down()

    def _show_error(self, message: str) -> None:
        """Show an error in the chat instead of crashing."""
        with self.messages:
            with ui.chat_message(name="Grimoire").classes("w-full"):
                ui.label(message).classes("text-red-600")
        self._scroll_down()

    # ------------------------------------------------------------------ generation
    async def send(self) -> None:
        """Send the typed message to the AI."""
        text = (self.input.value or "").strip()
        if not text or self._busy() or self.chat_id is None:
            return
        touch()
        self.input.set_value("")
        self._show_user_message(text)
        self._start_generation(text, regenerate=False)

    async def regenerate(self) -> None:
        """Run the last request again from the page as it was before the AI changed it."""
        touch()
        if self.last_request is None or self._busy():
            return
        text, page_before = self.last_request
        self._set_page(page_before)
        self.history.record(page_before)
        self._show_assistant_text("Regenerating...")
        self._start_generation(text, regenerate=True)

    async def review_page(self) -> None:
        """Run the code checks and the AI reviewer on the page as it is now, and show the findings."""
        touch()
        if self._busy() or self.chat_id is None:
            return
        page = self.editor.value or ""
        self._set_busy(True)
        self._style_chip(self.steps["review"], "running")
        try:
            document_md = await run.io_bound(doc_editor.html_to_markdown, page) if page.strip() else ""
            history = chats.history_for_ai(self.user, self.chat_id)
            self.task = background_tasks.create(review(document_md, history, self.template_id, self.language), name="grimoire-review")
            outcome = await self.task
        except asyncio.CancelledError:
            outcome = ErrorEvent("Review stopped.")
        except GrimoireError as error:
            outcome = ErrorEvent(error.user_message)
        if isinstance(outcome, ErrorEvent):
            self._style_chip(self.steps["review"], "idle")
            self._show_error(outcome.message)
        else:
            flagged = bool(outcome.problems or outcome.issues)
            self._style_chip(self.steps["review"], "warning" if flagged else "done")
            self._show_review(outcome)
        self._set_busy(False)

    def _show_review(self, report: ReviewReport) -> None:
        """Show an on-demand review report in the chat."""
        with self.messages:
            with ui.chat_message(name="Grimoire").classes("w-full"):
                ui.label("Review of the current page").classes("font-semibold")
                for problem in report.problems:
                    ui.label(f"Check: {problem}").classes("text-sm text-orange-700")
                for issue in report.issues:
                    ui.label(f"[{issue.severity}] {issue.problem} Suggestion: {issue.suggestion}").classes("text-sm")
                if report.placeholders:
                    ui.label("Still to confirm: " + "; ".join(report.placeholders)).classes("text-sm text-amber-800")
                if not (report.problems or report.issues):
                    ui.label(report.summary or "No issues found.").classes("text-sm text-green-700")
        self._scroll_down()

    # ------------------------------------------------------------------ finalize
    async def open_finalize(self) -> None:
        """Ask the user to confirm the filing details, then save permanently and download."""
        touch()
        if self._busy() or self.chat_id is None:
            return
        page = self.editor.value or ""
        if not page.strip():
            ui.notify("The page is empty. Ask for a document first.", type="warning")
            return
        self._set_busy(True, can_stop=False)  # Saving is quick and must not be interrupted halfway.
        with ui.dialog().props("persistent") as dialog, ui.card().classes("w-[560px] max-w-full"):
            ui.label("Finalize document").classes("text-lg font-semibold")
            body = ui.column().classes("w-full gap-2")
            with body:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner(size="sm")
                    ui.label("Preparing the document details...")
        dialog.open()
        try:
            document_md = await run.io_bound(doc_editor.html_to_markdown, page)
            draft = await documents.prepare_finalize(self.user, self.chat_id, document_md, self.template_id, self.language)
        except GrimoireError as error:
            dialog.close()
            self._show_error(error.user_message)
            self._set_busy(False)
            return
        body.clear()
        with body:
            self._build_finalize_form(dialog, draft, document_md)

    def _build_finalize_form(self, dialog, draft: "documents.FinalizeDraft", document_md: str) -> None:
        """Fill the Finalize dialog: details to confirm, warnings, and the final-copy confirmation."""
        is_new_version = draft.existing_document_id is not None
        if is_new_version:
            ui.label(f"This document was finalized before. This copy will be saved as version {draft.next_version} of "
                     f"\"{draft.title}\"; earlier versions are kept unchanged.").classes("text-sm text-blue-800")
        elif draft.suggestion_note:
            ui.label(draft.suggestion_note).classes("text-sm text-amber-800")
        else:
            ui.label("Details suggested by the AI. Check and correct them before saving.").classes("text-sm text-gray-500")
        title = ui.input("Title", value=draft.title).props("outlined dense").classes("w-full")
        company = ui.input("Company / organisation involved", value=draft.company).props("outlined dense").classes("w-full")
        topic = ui.input("Topic", value=draft.topic).props("outlined dense").classes("w-full")
        for field in (title, company, topic):
            field.set_enabled(not is_new_version)
        ui.label(f"Type: {draft.template_name}   |   Language: {draft.language}   |   Version: {draft.next_version}").classes("text-sm")

        placeholders_ok = None
        if draft.placeholders:
            with ui.card().classes("w-full bg-amber-50 shadow-none"):
                ui.label("These details are still marked [TO BE CONFIRMED]:").classes("text-sm font-semibold text-amber-900")
                ui.label("; ".join(draft.placeholders)).classes("text-sm text-amber-900")
                placeholders_ok = ui.checkbox("Save anyway: they will be filled in by hand")
        want_pdf = ui.checkbox("Also create a PDF", value=True)
        confirm = ui.checkbox("This is the final copy. Save it permanently (it cannot be changed or deleted later).")
        status = ui.label("").classes("text-sm text-red-600")

        async def save() -> None:
            """Validate the form, export the files, save them and start the downloads."""
            if not (title.value or "").strip():
                status.set_text("Please give the document a title.")
                return
            if placeholders_ok is not None and not placeholders_ok.value:
                status.set_text("Fill in the [TO BE CONFIRMED] details first, or tick 'Save anyway'.")
                return
            if not confirm.value:
                status.set_text("Please confirm that this is the final copy.")
                return
            save_button.disable()
            cancel_button.disable()
            status.classes(replace="text-sm text-gray-600")
            status.set_text("Creating the files... (the PDF takes about 10 seconds)")
            try:
                result = await run.io_bound(
                    documents.finalize, self.user, self.chat_id, document_md, draft,
                    title.value, company.value, topic.value, want_pdf.value,
                )
            except GrimoireError as error:
                status.classes(replace="text-sm text-red-600")
                status.set_text(error.user_message)
                save_button.enable()
                cancel_button.enable()
                return
            dialog.close()
            self._set_busy(False)
            self._show_finalized(result)
            try:  # Keep a note in the chat history, so the user can see later that it was finalized.
                chats.save_turn(self.user, self.chat_id, None,
                                f"Saved \"{result.title}\" as version {result.version_no} in the records.", note=True)
            except GrimoireError:
                pass  # The document itself is already saved; a missing chat note is harmless.
            for file in result.files:
                ui.download(file.path, file.download_name)

        def cancel() -> None:
            """Close without saving anything."""
            dialog.close()
            self._set_busy(False)

        with ui.row().classes("w-full justify-end"):
            cancel_button = ui.button("Cancel", on_click=cancel).props("flat")
            save_button = ui.button("Finalize & download", icon="download", on_click=save).props("unelevated color=primary")

    def _show_finalized(self, result: "documents.FinalizeResult") -> None:
        """Confirm the save in the chat, with buttons to download the files again."""
        with self.messages:
            with ui.chat_message(name="Grimoire").classes("w-full"):
                ui.label(f"Saved \"{result.title}\" as version {result.version_no}. It is now in the records.").classes("font-semibold")
                for warning in result.warnings:
                    ui.label(warning).classes("text-sm text-amber-800")
                with ui.row().classes("gap-2 mt-1"):
                    for file in result.files:
                        ui.button(file.format.upper(), icon="download",
                                  on_click=lambda f=file: ui.download(f.path, f.download_name)).props("dense outline")
        self._scroll_down()

    def show_templates(self) -> None:
        """Show the available document types; picking one starts the request in the input box."""
        touch()
        with ui.dialog() as dialog, ui.card().classes("w-[640px] max-w-full"):
            ui.label("Document templates").classes("text-lg font-semibold")
            ui.label("Pick one to start, or just describe what you need in the chat.").classes("text-sm text-gray-500")
            with ui.scroll_area().classes("h-96"):
                for category, items in doc_editor.template_menu().items():
                    ui.label(category).classes("text-xs uppercase text-gray-500 mt-2")
                    for name, description in items:
                        with ui.row().classes("w-full items-center no-wrap cursor-pointer rounded hover:bg-slate-100 px-2 py-1").on(
                            "click", lambda _, n=name: self._use_template(n, dialog)
                        ):
                            with ui.column().classes("gap-0"):
                                ui.label(name).classes("font-medium")
                                ui.label(description).classes("text-xs text-gray-600")
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.open()

    def _use_template(self, name: str, dialog) -> None:
        """Put a starter request for the chosen template in the input box."""
        dialog.close()
        self.input.set_value(f"{name}: ")
        self.input.run_method("focus")

    def stop(self) -> None:
        """Stop the AI; whatever it has written so far stays on the page."""
        if self.task and not self.task.done():
            self.task.cancel()

    def _start_generation(self, text: str, regenerate: bool) -> None:
        """Lock the page and run the AI in the background so Stop stays clickable."""
        self._set_busy(True)
        for chip in self.steps.values():
            self._style_chip(chip, "idle")
        self.task = background_tasks.create(self._run_generation(text, regenerate), name="grimoire-generate")

    async def _run_generation(self, text: str, regenerate: bool) -> None:
        """Stream events from the AI loop into the chat, the step list and the page."""
        page_before = self.editor.value or ""
        buffer, last_render = "", 0.0
        result: ResultEvent | None = None
        failed = False
        try:
            current_md = await run.io_bound(doc_editor.html_to_markdown, page_before)
            history = self._history_for(text, regenerate)
            ai_document = chats.latest_ai_draft(self.user, self.chat_id) or ""
            approved = chats.approved_document(self.user, self.chat_id) or ""
            async for event in generate(text, history, current_md, self.template_id, self.language, ai_document,
                                        approved, user=self.user):
                if isinstance(event, StepEvent):
                    self._style_chip(self.steps[event.step], event.state, event.detail)
                elif isinstance(event, TokenEvent):
                    buffer = event.text if event.reset else buffer + event.text
                    if time.monotonic() - last_render > STREAM_RENDER_INTERVAL:
                        self._set_page(doc_editor.markdown_to_html(buffer))
                        last_render = time.monotonic()
                elif isinstance(event, ResultEvent):
                    result = event
                elif isinstance(event, ErrorEvent):
                    self._set_page(page_before)  # Nothing usable was written: restore the page.
                    self._show_error(event.message)
                    failed = True
        except asyncio.CancelledError:
            for chip in self.steps.values():
                if chip.props.get("icon") == STEP_STYLE["running"][0]:
                    self._style_chip(chip, "idle", "Stopped")
            stopped_reply = "Stopped. The text written so far is on the page; Undo removes it."
            if buffer:
                self._set_page(doc_editor.markdown_to_html(buffer))
                self.history.record(self.editor.value)
                self.draft_dirty = True  # Keep the partial text in this browser's draft.
            self._show_assistant_text(stopped_reply)
            try:
                chats.save_turn(self.user, self.chat_id, None if regenerate else text, stopped_reply, note=True)
            except GrimoireError as error:
                self._show_error(error.user_message)
            self._set_busy(False)
            return
        except GrimoireError as error:
            self._set_page(page_before)
            self._show_error(error.user_message)
            failed = True
        except Exception:
            self._set_page(page_before)
            self._show_error("Something unexpected went wrong. Please try again.")
            failed = True
        if result is not None:
            self._apply_result(text, regenerate, result, page_before)
        elif failed and not regenerate:
            # Keep the request in the chat history even though it failed, so it is not lost on reload.
            try:
                chats.save_turn(self.user, self.chat_id, text, "")
            except GrimoireError as error:
                self._show_error(error.user_message)
        self._set_busy(False)

    def _history_for(self, text: str, regenerate: bool) -> list[dict]:
        """Earlier messages for the AI; when regenerating, leave out the turn being redone."""
        history = chats.history_for_ai(self.user, self.chat_id)
        if regenerate:
            while history and history[-1]["role"] == "assistant":
                history.pop()
            if history and history[-1]["role"] == "user" and history[-1]["content"].strip() == text.strip():
                history.pop()
        return history

    def _apply_result(self, text: str, regenerate: bool, result: ResultEvent, page_before: str) -> None:
        """Put the final document on the page, show the reply and save the turn."""
        document_md = None
        if not result.needs_input and result.document.strip():
            final_html = doc_editor.markdown_to_html(result.document)
            self._set_page(final_html)
            self.history.record(final_html)
            self.draft_dirty = True
            document_md = result.document
            self.last_request = (text, page_before)
            self.template_id = result.template_id
            self.type_label.set_text(doc_editor.template_name(result.template_id))
        self._show_result(result)
        title = result.title if (result.title and not result.needs_input) else None
        try:
            chats.save_turn(self.user, self.chat_id, None if regenerate else text, result.reply,
                            document_md=document_md, title=title,
                            template_id=result.template_id if document_md else None)
        except GrimoireError as error:
            self._show_error(error.user_message)
        if title:
            self.title_label.set_text(title)
        self.refresh_chat_list()

    # ------------------------------------------------------------------ page and undo
    def _set_page(self, html: str) -> None:
        """Change the editor content from code without it counting as a user edit."""
        self.setting_page = True
        self.editor.set_value(html)
        self.setting_page = False

    def on_editor_change(self, event) -> None:
        """Record the user's typing for undo and mark the draft for saving."""
        if self.setting_page:
            return
        touch()
        self.history.record(event.value or "", typing=True)
        self.draft_dirty = True
        self._refresh_buttons()

    def undo(self) -> None:
        """Go back one step (an AI change or a group of typing)."""
        touch()
        page = self.history.undo()
        if page is not None:
            self._set_page(page)
            self.draft_dirty = True
        self._refresh_buttons()

    def redo(self) -> None:
        """Re-apply the step that was undone."""
        touch()
        page = self.history.redo()
        if page is not None:
            self._set_page(page)
            self.draft_dirty = True
        self._refresh_buttons()

    # ------------------------------------------------------------------ local draft
    async def _load_local_draft(self) -> str | None:
        """Read this chat's unsaved draft from the browser's local storage."""
        try:
            value = await ui.run_javascript(f"localStorage.getItem({json.dumps(draft_key(self.user.id, self.chat_id))})", timeout=3)
        except TimeoutError:
            return None
        return doc_editor.sanitize_html(value) if value else None

    def save_draft_if_dirty(self) -> None:
        """Save the page to the browser's local storage (only on this computer, not the database)."""
        if not self.draft_dirty or self.chat_id is None:
            return
        self.draft_dirty = False
        key = json.dumps(draft_key(self.user.id, self.chat_id))
        ui.run_javascript(f"localStorage.setItem({key}, {json.dumps(self.editor.value or '')})")

    # ------------------------------------------------------------------ session
    def check_timeout(self) -> None:
        """Warn before the inactivity logout, then log out."""
        left = seconds_left()
        if left <= 0 or current_user() is None:
            self.save_draft_if_dirty()
            log_out()
            ui.navigate.to("/login?expired=1")
        elif left < TIMEOUT_WARNING_SECONDS and not self.timeout_warned:
            self.timeout_warned = True
            ui.notify("You will be logged out in 2 minutes due to inactivity.", type="warning", timeout=10000)
        elif left >= TIMEOUT_WARNING_SECONDS:
            self.timeout_warned = False

    def logout(self) -> None:
        """Save the draft locally, log out and return to the login page."""
        self.stop()
        self.save_draft_if_dirty()
        log_out()
        ui.navigate.to("/login")

    # ------------------------------------------------------------------ helpers
    def _busy(self) -> bool:
        """True (with a notice) while the AI is working."""
        if self.task and not self.task.done():
            ui.notify("Please wait for the document to finish, or press Stop.", type="warning")
            return True
        return False

    def _set_busy(self, busy: bool, can_stop: bool = True) -> None:
        """Lock or unlock the page and input while the AI is working (can_stop=False hides the Stop button)."""
        if busy:
            self.editor.props("readonly")
            self.input.props("disable")
        else:
            self.editor.props(remove="readonly")
            self.input.props(remove="disable")
        self.send_button.set_visibility(not busy)
        self.stop_button.set_visibility(busy and can_stop)
        self._refresh_buttons(busy)

    def _refresh_buttons(self, busy: bool = False) -> None:
        """Enable undo/redo/regenerate only when they can do something."""
        self.undo_button.set_enabled(not busy and self.history.can_undo())
        self.redo_button.set_enabled(not busy and self.history.can_redo())
        self.regen_button.set_enabled(not busy and self.last_request is not None)
        self.review_button.set_enabled(not busy)
        self.finalize_button.set_enabled(not busy)

    def _style_chip(self, chip: ui.chip, state: str, detail: str = "") -> None:
        """Show a step as idle, running, done or warning."""
        icon, colour = STEP_STYLE.get(state, STEP_STYLE["idle"])
        label = next((STEP_LABELS[key] for key, item in self.steps.items() if item is chip), "")
        chip.set_text(f"{detail}..." if state == "waiting" else label)  # Say plainly why nothing is happening yet.
        chip.props["icon"] = icon
        chip.props["color"] = colour if state != "idle" else "grey-3"
        chip.props["text-color"] = "white" if state != "idle" else "grey-8"
        chip.props["title"] = detail  # Native hover text; avoids adding a tooltip element per update.


def register() -> None:
    """Register the workspace page at the site root."""

    @ui.page("/", title="Grimoire")
    async def workspace_page(chat: int | None = None) -> RedirectResponse | None:
        """Show the workspace to logged-in users (?chat=ID opens that chat); send everyone else to the login page."""
        user = current_user()
        if user is None:
            return RedirectResponse("/login")
        if user.must_change_password:
            return RedirectResponse("/password")
        touch()  # Opening the page counts as activity.
        workspace = Workspace(user)
        workspace.build()
        await ui.context.client.connected()
        await workspace.start(chat)
