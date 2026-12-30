"""Password hashing (Argon2) and login tokens (JWT)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.domain.enums import Role
from app.domain.errors import AuthenticationError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


@dataclass(frozen=True)
class CurrentUser:
    """Who is calling, taken from a verified token."""

    id: uuid.UUID
    role: Role


class TokenService:
    """Creates and verifies signed login tokens."""

    _ALGORITHM = "HS256"

    def __init__(self, secret: str, expiry_minutes: int) -> None:
        self._secret = secret
        self._lifetime = timedelta(minutes=expiry_minutes)

    def create_token(self, user: CurrentUser) -> str:
        claims = {
            "sub": str(user.id),
            "role": user.role.value,
            "exp": datetime.now(UTC) + self._lifetime,
        }
        return jwt.encode(claims, self._secret, algorithm=self._ALGORITHM)

    def verify_token(self, token: str) -> CurrentUser:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[self._ALGORITHM],
                options={"require": ["sub", "role", "exp"]},
            )
            return CurrentUser(id=uuid.UUID(claims["sub"]), role=Role(claims["role"]))
        except (jwt.InvalidTokenError, ValueError) as error:
            raise AuthenticationError(
                "NOT_AUTHENTICATED", "Please log in again"
            ) from error
