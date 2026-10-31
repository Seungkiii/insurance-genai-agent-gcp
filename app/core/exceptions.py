"""Custom exception definitions."""


class AppError(Exception):
    """Base application exception."""


class NotImplementedPlaceholder(AppError):
    """Raised when a placeholder feature is not implemented."""


class ToolExecutionError(AppError):
    """Raised by tools with a message that is safe to show to API callers."""
