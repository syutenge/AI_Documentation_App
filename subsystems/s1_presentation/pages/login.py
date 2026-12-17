"""Login page."""

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import run, ui

from core.errors import AuthError
from subsystems.s1_presentation.session import current_user, log_in
from subsystems.s2_gateway.auth import authenticate


def register() -> None:
    """Register the login page at /login."""

    @ui.page("/login", title="Grimoire - Log in")
    def login_page(request: Request, expired: str = "") -> RedirectResponse | None:
        """Show the login form, or go straight to the workspace if already logged in."""
        if current_user() is not None:
            return RedirectResponse("/")
        # The computer's address, used so failed logins only lock out the computer they came from.
        ip = request.client.host if request.client else "unknown"

        async def try_login() -> None:
            """Check the credentials without blocking the page, then open the workspace."""
            error_label.set_text("")
            button.props("loading")
            try:
                user = await run.io_bound(authenticate, username.value, password.value, ip)
            except AuthError as error:
                error_label.set_text(error.user_message)
                password.set_value("")
                return
            except Exception:  # Database problem etc.: never show a stack trace.
                error_label.set_text("Login is unavailable right now. Please try again.")
                return
            finally:
                button.props(remove="loading")
            log_in(user)
            ui.navigate.to("/")

        with ui.column().classes("absolute-center items-center gap-4"):
            ui.label("Grimoire").classes("text-4xl font-bold")
            ui.label("AI document assistant for the office").classes("text-gray-500")
            with ui.card().classes("w-80 gap-3"):
                if expired:
                    ui.label("You were logged out after a period of inactivity.").classes("text-amber-700 text-sm")
                username = ui.input("Username").props("autofocus outlined dense").classes("w-full")
                password = ui.input("Password", password=True, password_toggle_button=True).props("outlined dense").classes("w-full")
                password.on("keydown.enter", try_login)
                username.on("keydown.enter", try_login)
                error_label = ui.label("").classes("text-red-600 text-sm")
                button = ui.button("Log in", on_click=try_login).classes("w-full")
            ui.label("Accounts are created by your administrator.").classes("text-xs text-gray-400")
