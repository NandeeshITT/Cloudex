"""Helpers for reading database errors."""

from sqlalchemy.exc import IntegrityError


def get_broken_constraint_name(error: IntegrityError) -> str | None:
    """Name of the database rule that failed, as PostgreSQL reports it."""
    diagnostics = getattr(error.orig, "diag", None)
    return getattr(diagnostics, "constraint_name", None)
