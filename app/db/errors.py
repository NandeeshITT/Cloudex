"""Helpers for reading database errors."""

from sqlalchemy.exc import IntegrityError


def broken_constraint(error: IntegrityError) -> str | None:
    """Name of the database rule that failed, as PostgreSQL reports it."""
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "constraint_name", None)
