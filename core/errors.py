"""Error types shared across subsystems, each carrying a message that is safe to show users."""


class GrimoireError(Exception):
    """Base error whose message can be shown directly in the interface."""

    def __init__(self, user_message: str, *, detail: str = ""):
        """Store a friendly message for the user and an optional technical detail for logs."""
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail


class AIUnavailableError(GrimoireError):
    """The AI server cannot be reached or the model is not installed."""


class AIResponseError(GrimoireError):
    """The AI answered, but the answer was empty, invalid or timed out."""

    def __init__(self, user_message: str, *, detail: str = "", retryable: bool = False):
        """Store the messages; retryable=True means trying the same request again is likely to work."""
        super().__init__(user_message, detail=detail)
        self.retryable = retryable


class ExportError(GrimoireError):
    """A document could not be converted to DOCX, PDF or XLSX."""


class AuthError(GrimoireError):
    """Login failed, input was refused, or the user lacks permission for an action."""


class PermissionDeniedError(AuthError):
    """The user is logged in but not allowed to do this (for example, not an admin)."""


class NotFoundError(AuthError):
    """The record does not exist, or belongs to someone else (the two are not told apart, on purpose)."""
