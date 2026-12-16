"""Undo/redo history for the document page. Each AI change is one step; typing is grouped into steps."""

import time

# Edits made within this many seconds of each other count as one undo step.
TYPING_GROUP_SECONDS = 2.0
MAX_STEPS = 100


class EditHistory:
    """A list of page snapshots with a pointer to the current one."""

    def __init__(self, initial: str = ""):
        """Start a history containing just the initial page."""
        self._snapshots = [initial]
        self._index = 0
        self._last_typing = 0.0

    @property
    def current(self) -> str:
        """The snapshot the page is showing now."""
        return self._snapshots[self._index]

    def reset(self, content: str) -> None:
        """Forget all history (used when a different chat is opened)."""
        self.__init__(content)

    def record(self, content: str, *, typing: bool = False) -> None:
        """Add a snapshot. Typing within a short time replaces the last typing snapshot instead of adding one."""
        if content == self.current:
            return
        now = time.monotonic()
        grouped = typing and now - self._last_typing < TYPING_GROUP_SECONDS and self._index > 0
        del self._snapshots[self._index + 1:]  # A new change discards the redo steps.
        if grouped:
            self._snapshots[self._index] = content
        else:
            self._snapshots.append(content)
            self._index += 1
        self._last_typing = now if typing else 0.0
        if len(self._snapshots) > MAX_STEPS:
            self._snapshots.pop(0)
            self._index -= 1

    def can_undo(self) -> bool:
        """True if there is an earlier snapshot."""
        return self._index > 0

    def can_redo(self) -> bool:
        """True if an undone snapshot can be restored."""
        return self._index < len(self._snapshots) - 1

    def undo(self) -> str | None:
        """Step back one snapshot and return it, or None if there is nothing to undo."""
        if not self.can_undo():
            return None
        self._index -= 1
        self._last_typing = 0.0
        return self.current

    def redo(self) -> str | None:
        """Step forward one snapshot and return it, or None if there is nothing to redo."""
        if not self.can_redo():
            return None
        self._index += 1
        self._last_typing = 0.0
        return self.current
