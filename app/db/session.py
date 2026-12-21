"""Database engine and session setup."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Create the engine (a pool of connections) once, on first use."""
    return create_engine(get_settings().database_url)


def get_session() -> Iterator[Session]:
    """Give each request its own session.

    Services call commit(). Closing the session rolls back uncommitted work.
    """
    with Session(get_engine()) as session:
        yield session
