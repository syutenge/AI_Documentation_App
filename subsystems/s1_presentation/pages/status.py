"""Setup check page at /status: shows whether Ollama and .env are set up correctly (no login needed)."""

from nicegui import run, ui

from subsystems.s2_gateway.orchestrator import system_status


def register() -> None:
    """Register the status page at /status."""

    @ui.page("/status", title="Grimoire - Status")
    async def status_page() -> None:
        """Show the AI and configuration status, with a button to re-check."""
        ui.label("Grimoire").classes("text-3xl font-bold")
        ui.label("AI document assistant for the office").classes("text-gray-500")
        panel = ui.column().classes("mt-4 gap-2")

        async def refresh() -> None:
            """Re-run the status check without blocking the interface."""
            panel.clear()
            status = await run.io_bound(system_status)
            with panel:
                icon = "check_circle" if status.ai_ok else "error"
                colour = "text-green-600" if status.ai_ok else "text-red-600"
                with ui.row().classes("items-center"):
                    ui.icon(icon).classes(colour)
                    ui.label(status.ai_message)
                for problem in status.config_problems:
                    with ui.row().classes("items-center"):
                        ui.icon("warning").classes("text-amber-600")
                        ui.label(problem)

        ui.button("Check again", on_click=refresh).props("outline")
        await refresh()
