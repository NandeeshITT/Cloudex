"""Errors that business code raises. The API layer turns them into HTTP responses."""


class AppError(Exception):
    """Base for expected errors, with a stable code for clients to check."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AuthenticationError(AppError):
    """We don't know who the caller is."""


class PermissionDeniedError(AppError):
    """We know who the caller is, but their role may not do this."""
