"""Login."""

from dataclasses import dataclass

from app.adapters.security import (
    CurrentUser,
    TokenService,
    hash_password,
    verify_password,
)
from app.domain.enums import Role
from app.domain.errors import AuthenticationError
from app.repositories.users import UserRepository

# Checked when the email is unknown, so both failures take about the same time.
_DUMMY_HASH = hash_password("no-such-user")


@dataclass(frozen=True)
class LoginResult:
    token: str
    role: Role


class AuthService:
    def __init__(self, users: UserRepository, tokens: TokenService) -> None:
        self._users = users
        self._tokens = tokens

    def login(self, email: str, password: str) -> LoginResult:
        user = self._users.get_user_by_email(email.strip().lower())
        password_hash = user.password_hash if user else _DUMMY_HASH
        password_matches = verify_password(password, password_hash)

        if user is None or not password_matches:
            raise AuthenticationError(
                "INVALID_CREDENTIALS", "Email or password is incorrect"
            )

        role = Role(user.role)
        token = self._tokens.create_token(CurrentUser(id=user.id, role=role))
        return LoginResult(token=token, role=role)
