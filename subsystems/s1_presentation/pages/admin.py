"""Admin page: dashboard, finalized-document library, user accounts, activity log and backups (admins only)."""

from fastapi.responses import RedirectResponse
from nicegui import run, ui

from core.errors import GrimoireError
from subsystems.s1_presentation.components.preview import PREVIEW_CSS, show_preview
from subsystems.s1_presentation.session import current_user, log_out, seconds_left, touch
from subsystems.s2_gateway import admin as admin_service
from subsystems.s2_gateway.auth import (
    ROLE_ADMIN,
    ROLE_USER,
    CurrentUser,
    create_account,
    list_accounts,
    reset_password,
    set_account_active,
)

TIMEOUT_CHECK_SECONDS = 30
# Dashboard chart colours: one series per chart, so one hue (no legend needed); recessive grid and axes.
CHART_BAR = "#2370cd"
CHART_GRID = "#e7e7e7"
CHART_AXIS = "#c2c2c2"
CHART_INK = "#666666"
ANY = ""  # Value of the "any" choice in the filter drop-downs.


class AdminPage:
    """Builds the admin page and handles its actions for one browser tab."""

    def __init__(self, admin: CurrentUser):
        """Remember the logged-in admin."""
        self.admin = admin

    # ------------------------------------------------------------------ layout
    def build(self) -> None:
        """Create the header and the five tabs."""
        ui.add_css(PREVIEW_CSS)
        with ui.header().classes("items-center bg-slate-800"):
            ui.label("Grimoire").classes("text-xl font-bold")
            ui.badge("Admin", color="amber").props("text-color=black")
            ui.space()
            ui.button("Workspace", icon="edit_note", on_click=lambda: ui.navigate.to("/")).props("flat color=white dense")
            ui.label(self.admin.username).classes("text-sm")
            ui.button(icon="key", on_click=lambda: ui.navigate.to("/password")).props("flat color=white dense").tooltip("Change password")
            ui.button("Log out", on_click=self.logout).props("flat color=white dense")

        with ui.tabs().classes("w-full") as tabs:
            dashboard_tab = ui.tab("Dashboard", icon="insights")
            documents_tab = ui.tab("Documents", icon="folder")
            users_tab = ui.tab("Users", icon="group")
            activity_tab = ui.tab("Activity", icon="history")
            backups_tab = ui.tab("Backups", icon="backup")
        with ui.tab_panels(tabs, value=dashboard_tab).classes("w-full"):
            with ui.tab_panel(dashboard_tab):
                self.dashboard_box = ui.column().classes("w-full gap-4")
            with ui.tab_panel(documents_tab):
                self._build_documents()
            with ui.tab_panel(users_tab):
                self._build_users()
            with ui.tab_panel(activity_tab):
                self.activity_box = ui.column().classes("w-full")
                with ui.row().classes("gap-2"):
                    ui.button("Refresh", icon="refresh", on_click=self.refresh_activity).props("flat dense")
                    ui.button("Export to Excel", icon="table_view", on_click=self.export_activity).props("outline dense")
            with ui.tab_panel(backups_tab):
                self._build_backups()
        tabs.on_value_change(self._tab_changed)
        self.refresh_dashboard()
        ui.timer(TIMEOUT_CHECK_SECONDS, self.check_timeout)

    # ------------------------------------------------------------------ documents
    def _build_documents(self) -> None:
        """Filters on top, then the documents grouped by month."""
        options = admin_service.filter_options(self.admin)
        ui.label("Finalized documents").classes("text-lg font-semibold")
        ui.label("Every document finalized by any user. Records cannot be changed or deleted. "
                 "Chats are private and are not shown here.").classes("text-sm text-gray-500")
        with ui.row().classes("w-full items-end gap-2"):
            self.f_search = ui.input("Search title, company or topic").props("outlined dense clearable").classes("w-64")
            self.f_type = ui.select({ANY: "Any type", **options.templates}, value=ANY, label="Type").props("outlined dense").classes("w-48")
            self.f_company = ui.select({ANY: "Any company", **{c: c for c in options.companies}}, value=ANY, label="Company").props("outlined dense").classes("w-48")
            self.f_author = ui.select({ANY: "Anyone", **{str(k): v for k, v in options.authors.items()}}, value=ANY, label="Author").props("outlined dense").classes("w-36")
            self.f_language = ui.select({ANY: "Any language", **{lang: lang for lang in options.languages}}, value=ANY, label="Language").props("outlined dense").classes("w-44")
            self.f_from = ui.input("From").props("outlined dense type=date stack-label").classes("w-40")
            self.f_to = ui.input("To").props("outlined dense type=date stack-label").classes("w-40")
            ui.button("Clear", on_click=self.clear_filters).props("flat dense")
            ui.space()
            ui.button("Export to Excel", icon="table_view", on_click=self.export_documents).props("outline dense")\
                .tooltip("Download this list (with the current filters) as an Excel file")
        for control in (self.f_type, self.f_company, self.f_author, self.f_language, self.f_from, self.f_to):
            control.on_value_change(self.refresh_documents)
        self.f_search.on("keydown.enter", self.refresh_documents)
        self.f_search.on("blur", self.refresh_documents)
        self.f_search.on("clear", self.refresh_documents)
        self.result_label = ui.label("").classes("text-sm text-gray-600 mt-2")
        self.documents_box = ui.column().classes("w-full gap-1")
        self.refresh_documents()

    def clear_filters(self) -> None:
        """Reset every filter and show all documents."""
        for control, value in ((self.f_search, ""), (self.f_type, ANY), (self.f_company, ANY), (self.f_author, ANY),
                               (self.f_language, ANY), (self.f_from, ""), (self.f_to, "")):
            control.set_value(value)
        self.refresh_documents()

    def _filters(self) -> dict:
        """The current filter values, as the service expects them."""
        return {
            "search": self.f_search.value or "", "template_id": self.f_type.value or "",
            "company": self.f_company.value or "", "author_id": int(self.f_author.value) if self.f_author.value else None,
            "language": self.f_language.value or "", "date_from": self.f_from.value or None,
            "date_to": self.f_to.value or None,
        }

    async def export_documents(self) -> None:
        """Download the filtered library as an Excel file."""
        touch()
        try:
            data, name = await run.io_bound(admin_service.library_xlsx, self.admin, **self._filters())
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        ui.download(data, name)

    def refresh_documents(self) -> None:
        """Run the library query with the current filters and redraw the list."""
        touch()
        try:
            rows = admin_service.library(self.admin, **self._filters())
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        self.result_label.set_text(f"{len(rows)} document(s)")
        self.documents_box.clear()
        with self.documents_box:
            if not rows:
                ui.label("No finalized documents match these filters.").classes("text-gray-500")
            for month, items in admin_service.group_by_month(rows).items():
                ui.label(f"{month} ({len(items)})").classes("text-md font-semibold mt-3 text-slate-700")
                for row in items:
                    self._document_row(row)

    def _document_row(self, row: admin_service.LibraryRow) -> None:
        """One document: a summary line that expands to show its versions and files."""
        caption = " · ".join(part for part in (
            row.template_name, row.company, row.topic, row.language, f"by {row.author}", row.created,
            f"{row.version_count} version(s)",
        ) if part)
        with ui.expansion(row.title, caption=caption, icon="description").classes("w-full border rounded") as panel:
            body = ui.column().classes("w-full")
        panel.on_value_change(lambda e, b=body, doc_id=row.id: self._show_versions(b, doc_id) if e.value else None)

    def _show_versions(self, box, document_id: int) -> None:
        """Fill an expanded document with its versions, a preview button and download buttons."""
        box.clear()
        try:
            items = admin_service.versions(self.admin, document_id)
        except GrimoireError as error:
            with box:
                ui.label(error.user_message).classes("text-red-600")
            return
        with box:
            for version in items:
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label(f"Version {version.version_no}").classes("font-medium w-24")
                    ui.label(f"{version.created} by {version.author}").classes("text-sm text-gray-600 grow")
                    ui.button("View", icon="visibility", on_click=lambda v=version: self.preview(v)).props("flat dense")
                    for file in version.files:
                        ui.button(file.format.upper(), icon="download",
                                  on_click=lambda f=file: self.download(f.id)).props("outline dense")

    def preview(self, version: admin_service.VersionInfo) -> None:
        """Show a finalized version in a read-only dialog."""
        try:
            html = admin_service.version_preview(self.admin, version.id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative")
            return
        show_preview(f"Version {version.version_no} (read only)", html)

    async def download(self, file_id: int) -> None:
        """Check the file's fingerprint, then send it to the browser."""
        touch()
        try:
            path, name = await run.io_bound(admin_service.file_for_download, self.admin, file_id)
        except GrimoireError as error:
            ui.notify(error.user_message, type="negative", multi_line=True, timeout=8000)
            return
        ui.download(path, name)

    # ------------------------------------------------------------------ users
    def _build_users(self) -> None:
        """Account list with actions, and a form to create accounts."""
        ui.label("User accounts").classes("text-lg font-semibold")
        ui.label("Accounts are deactivated rather than deleted, so documents keep their author.").classes("text-sm text-gray-500")
        self.users_box = ui.column().classes("w-full gap-1")
        self.refresh_users()

        ui.separator().classes("my-4")
        ui.label("Create an account").classes("text-md font-semibold")
        with ui.row().classes("items-end gap-2"):
            username = ui.input("Username").props("outlined dense").classes("w-48")
            password = ui.input("Temporary password", password=True, password_toggle_button=True).props("outlined dense").classes("w-56")
            role = ui.select({ROLE_USER: "User", ROLE_ADMIN: "Admin"}, value=ROLE_USER, label="Role").props("outlined dense").classes("w-32")

            def create() -> None:
                """Create the account and clear the form."""
                touch()
                try:
                    created = create_account(self.admin, username.value or "", password.value or "", role.value)
                except GrimoireError as error:
                    ui.notify(error.user_message, type="warning")
                    return
                ui.notify(f"Account '{created.username}' created. Give them the temporary password in person; they must change it when they first log in.", type="positive")
                username.set_value("")
                password.set_value("")
                self.refresh_users()

            ui.button("Create", icon="person_add", on_click=create).props("unelevated")
        ui.label("Passwords need at least 8 characters and cannot contain the username.").classes("text-xs text-gray-500")

    def refresh_users(self) -> None:
        """Redraw the account list."""
        self.users_box.clear()
        with self.users_box:
            for account in list_accounts(self.admin):
                with ui.row().classes("w-full items-center gap-3 border rounded px-3 py-2"):
                    ui.icon("admin_panel_settings" if account.role == ROLE_ADMIN else "person").classes("text-slate-600")
                    with ui.column().classes("gap-0 grow"):
                        ui.label(account.username + (" (you)" if account.id == self.admin.id else "")).classes("font-medium")
                        ui.label(f"{account.role} · created {account.created_at} · last login {account.last_login_at}").classes("text-xs text-gray-500")
                    if account.is_active:
                        ui.badge("Active", color="green")
                    else:
                        ui.badge("Deactivated", color="grey")
                    ui.button("Reset password", on_click=lambda a=account: self.reset_dialog(a)).props("flat dense")
                    label = "Deactivate" if account.is_active else "Reactivate"
                    ui.button(label, on_click=lambda a=account: self.toggle_active(a)).props(
                        f"flat dense color={'red' if account.is_active else 'green'}")

    def toggle_active(self, account) -> None:
        """Deactivate or reactivate an account (the rules are enforced by the gateway)."""
        touch()
        try:
            set_account_active(self.admin, account.id, not account.is_active)
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        ui.notify(f"'{account.username}' {'reactivated' if not account.is_active else 'deactivated'}.")
        self.refresh_users()

    def reset_dialog(self, account) -> None:
        """Ask for a new temporary password for an account."""
        with ui.dialog() as dialog, ui.card():
            ui.label(f"Reset password for {account.username}").classes("font-semibold")
            new_password = ui.input("New temporary password", password=True, password_toggle_button=True).props("outlined dense")

            def save() -> None:
                """Set the new password."""
                touch()
                try:
                    reset_password(self.admin, account.id, new_password.value or "")
                except GrimoireError as error:
                    ui.notify(error.user_message, type="warning")
                    return
                dialog.close()
                ui.notify(f"Password for '{account.username}' was reset.", type="positive")

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", on_click=save).props("unelevated")
        dialog.open()

    # ------------------------------------------------------------------ dashboard
    def _tab_changed(self, event) -> None:
        """Load a tab's data when it is opened, so it is always current."""
        if event.value == "Activity":
            self.refresh_activity()
        elif event.value == "Dashboard":
            self.refresh_dashboard()

    def refresh_dashboard(self) -> None:
        """Show totals, documents per month, and the most used types, authors and languages."""
        touch()
        data = admin_service.dashboard(self.admin)
        self.dashboard_box.clear()
        with self.dashboard_box:
            ui.label("Dashboard").classes("text-lg font-semibold")
            ui.label("Counts of finalized documents. Chats are private and are not counted.").classes("text-sm text-gray-500")
            with ui.row().classes("w-full gap-3"):
                for label, value in (("Documents", data.total_documents), ("Versions", data.total_versions),
                                     ("Finalized this month", data.this_month), ("Active users", data.active_users)):
                    with ui.card().classes("min-w-40 gap-0").props("flat bordered"):
                        ui.label(label).classes("text-sm text-gray-500")
                        ui.label(f"{value:,}").classes("text-3xl font-semibold")
            if not data.total_documents:
                ui.label("No documents have been finalized yet. Charts appear here once there are some.").classes("text-gray-500")
                return
            with ui.card().classes("w-full").props("flat bordered"):
                ui.label("Documents finalized per month (last 12 months)").classes("font-medium")
                self._bar_chart(data.per_month, vertical=True)
            with ui.row().classes("w-full gap-3 no-wrap"):
                for title, items in (("By type", data.by_type), ("By author", data.by_author), ("By language", data.by_language)):
                    with ui.card().classes("grow basis-0 min-w-0").props("flat bordered"):
                        ui.label(title).classes("font-medium")
                        self._bar_chart(items, vertical=False)

    @staticmethod
    def _bar_chart(items: list[tuple[str, int]], vertical: bool) -> None:
        """Draw one single-colour bar chart with a hover tooltip; horizontal bars also show their value."""
        labels, values = [name for name, _ in items], [count for _, count in items]
        category = {"type": "category", "data": labels, "axisTick": {"show": False},
                    "axisLine": {"lineStyle": {"color": CHART_AXIS}}, "axisLabel": {"color": CHART_INK}}
        value = {"type": "value", "minInterval": 1, "splitLine": {"lineStyle": {"color": CHART_GRID}},
                 "axisLabel": {"color": CHART_INK}}
        if vertical:  # Every month labelled, as "Dec" over "2026", so none are skipped.
            category["axisLabel"] = {"color": CHART_INK, "interval": 0, ":formatter": "v => v.replace(' ', '\\n')"}
        else:
            category = {**category, "inverse": True}  # Most used at the top.
            value = {**value, "splitLine": {"show": False}, "axisLabel": {"show": False}}
        series = {
            "type": "bar", "data": values, "barMaxWidth": 28,
            "itemStyle": {"color": CHART_BAR, "borderRadius": [4, 4, 0, 0] if vertical else [0, 4, 4, 0]},
            "emphasis": {"itemStyle": {"color": "#1757ac"}},
        }
        if not vertical:
            series["label"] = {"show": True, "position": "right", "color": CHART_INK}
        height = 256 if vertical else max(120, 34 * len(items) + 30)  # Room for every horizontal bar.
        ui.echart({
            "grid": {"left": 8, "right": 36, "top": 16, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
            "xAxis": category if vertical else value,
            "yAxis": value if vertical else category,
            "series": [series],
        }).classes("w-full").style(f"height: {height}px")

    # ------------------------------------------------------------------ activity and backups
    async def export_activity(self) -> None:
        """Download the activity log as an Excel file."""
        touch()
        try:
            data, name = await run.io_bound(admin_service.activity_xlsx, self.admin)
        except GrimoireError as error:
            ui.notify(error.user_message, type="warning")
            return
        ui.download(data, name)

    def refresh_activity(self) -> None:
        """Show the most recent audit log entries."""
        touch()
        rows = admin_service.activity(self.admin)
        self.activity_box.clear()
        with self.activity_box:
            ui.label("Recent activity").classes("text-lg font-semibold")
            ui.table(
                columns=[
                    {"name": "when", "label": "When", "field": "when", "align": "left"},
                    {"name": "user", "label": "User", "field": "user", "align": "left"},
                    {"name": "action", "label": "Action", "field": "action", "align": "left"},
                    {"name": "detail", "label": "Detail", "field": "detail", "align": "left"},
                ],
                rows=[r.__dict__ for r in rows],
                pagination=20,
            ).classes("w-full").props("dense flat bordered")

    def _build_backups(self) -> None:
        """A button to back up now and the list of existing backups."""
        ui.label("Backups").classes("text-lg font-semibold")
        ui.label("A backup copies the database and every exported file into data/backups/. "
                 "It is safe while people are using the app. The newest 10 backups are kept. "
                 "For daily backups, schedule 'python -m scripts.backup' with Windows Task Scheduler.").classes("text-sm text-gray-500")
        self.backup_status = ui.label("").classes("text-sm")
        ui.button("Back up now", icon="backup", on_click=self.backup).props("unelevated")
        self.backups_box = ui.column().classes("w-full gap-0 mt-2")
        self.refresh_backups()

    async def backup(self) -> None:
        """Create a backup and show the result."""
        touch()
        self.backup_status.set_text("Creating backup...")
        try:
            message = await run.io_bound(admin_service.backup_now, self.admin)
        except GrimoireError as error:
            self.backup_status.set_text(error.user_message)
            return
        self.backup_status.set_text(message)
        self.refresh_backups()

    def refresh_backups(self) -> None:
        """List existing backups."""
        self.backups_box.clear()
        with self.backups_box:
            names = admin_service.recent_backups(self.admin)
            if not names:
                ui.label("No backups yet.").classes("text-sm text-gray-500")
            for name in names:
                ui.label(name).classes("text-sm font-mono")

    # ------------------------------------------------------------------ session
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
    """Register the admin page at /admin."""

    @ui.page("/admin", title="Grimoire - Admin")
    def admin_page() -> RedirectResponse | None:
        """Show the admin page to admins; others go to the workspace or the login page."""
        user = current_user()
        if user is None:
            return RedirectResponse("/login")
        if user.must_change_password:
            return RedirectResponse("/password")
        if not user.is_admin:
            return RedirectResponse("/")
        touch()  # Opening the page counts as activity.
        AdminPage(user).build()
        return None
