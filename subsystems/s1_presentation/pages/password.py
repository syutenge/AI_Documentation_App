"""Change-password page: required after an admin creates or resets an account, and available any time."""

from fastapi.responses import RedirectResponse
from nicegui import run, ui

from core.errors import GrimoireError
from subsystems.s1_presentation.session import current_user, log_in, touch
from subsystems.s2_gateway.auth import change_own_password


def register() -> None:
    """Register the page at /password."""

    @ui.page("/password", title="Grimoire - Change password")
    def password_page() -> RedirectResponse | None:
        """Show the form to logged-in users; everyone else goes to the login page."""
        user = current_user()
        if user is None:
            return RedirectResponse("/login")
        touch()

        async def save() -> None:
            """Check the current password, set the new one, and keep this browser logged in."""
            touch()
            error.set_text("")
            if new.value != confirm.value:
                error.set_text("The two new passwords do not match.")
                return
            try:
                refreshed = await run.io_bound(change_own_password, user, current.value or "", new.value or "")
            except GrimoireError as problem:
                error.set_text(problem.user_message)
                return
            log_in(refreshed)  # Other sessions were logged out; this one continues with the new version.
            ui.notify("Password changed.", type="positive")
            ui.navigate.to("/")

        with ui.column().classes("absolute-center items-center gap-4"):
            ui.label("Change password").classes("text-2xl font-bold")
            with ui.card().classes("w-96 gap-3"):
                if user.must_change_password:
                    ui.label("Your administrator set a temporary password. Please choose your own before continuing.")\
                        .classes("text-amber-700 text-sm")
                current = ui.input("Current password", password=True, password_toggle_button=True).props("outlined dense autofocus").classes("w-full")
                new = ui.input("New password", password=True, password_toggle_button=True).props("outlined dense").classes("w-full")
                confirm = ui.input("New password again", password=True, password_toggle_button=True).props("outlined dense").classes("w-full")
                confirm.on("keydown.enter", save)
                ui.label("At least 8 characters, and not the same as your username. "
                         "Changing it logs you out on other computers.").classes("text-xs text-gray-500")
                error = ui.label("").classes("text-red-600 text-sm")
                with ui.row().classes("w-full justify-between"):
                    if not user.must_change_password:
                        ui.button("Cancel", on_click=lambda: ui.navigate.to("/")).props("flat")
                    else:
                        ui.space()
                    ui.button("Change password", on_click=save).props("unelevated")
        return None
