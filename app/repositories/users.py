"""User queries."""

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import User


class UserRepository(Protocol):
    def get_user_by_email(self, email: str) -> User | None: ...

    def add_user(self, user: User) -> None: ...


class SqlUserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_user_by_email(self, email: str) -> User | None:
        return self._session.scalar(select(User).where(User.email == email))

    def add_user(self, user: User) -> None:
        self._session.add(user)
