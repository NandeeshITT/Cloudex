import uuid

import jwt
import pytest

from app.adapters.security import (
    CurrentUser,
    TokenService,
    hash_password,
    verify_password,
)
from app.domain.enums import Role
from app.domain.errors import AuthenticationError

SECRET = "unit-test-secret-that-is-long-enough"


def make_user() -> CurrentUser:
    return CurrentUser(id=uuid.uuid4(), role=Role.PARTNER)


def test_password_is_hashed_and_verified() -> None:
    password_hash = hash_password("Password123")

    assert "Password123" not in password_hash
    assert verify_password("Password123", password_hash)
    assert not verify_password("password123", password_hash)


def test_same_password_gives_different_hashes() -> None:
    assert hash_password("Password123") != hash_password("Password123")


def test_token_returns_the_same_user() -> None:
    tokens = TokenService(SECRET, expiry_minutes=5)
    user = make_user()

    assert tokens.verify_token(tokens.create_token(user)) == user


def test_expired_token_is_rejected() -> None:
    tokens = TokenService(SECRET, expiry_minutes=-1)

    with pytest.raises(AuthenticationError):
        tokens.verify_token(tokens.create_token(make_user()))


def test_token_signed_with_another_secret_is_rejected() -> None:
    forged = TokenService("some-other-secret-that-is-long-enough", 5).create_token(
        make_user()
    )

    with pytest.raises(AuthenticationError):
        TokenService(SECRET, 5).verify_token(forged)


def test_unsigned_token_is_rejected() -> None:
    claims = {"sub": str(uuid.uuid4()), "role": "ADMIN", "exp": 9999999999}
    unsigned = jwt.encode(claims, key=None, algorithm="none")

    with pytest.raises(AuthenticationError):
        TokenService(SECRET, 5).verify_token(unsigned)


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "not-a-uuid", "role": "ADMIN", "exp": 9999999999},
        {"sub": str(uuid.uuid4()), "role": "BOSS", "exp": 9999999999},
        {"sub": str(uuid.uuid4()), "role": "ADMIN"},
    ],
    ids=["bad id", "unknown role", "no expiry"],
)
def test_token_with_bad_claims_is_rejected(claims: dict[str, object]) -> None:
    token = jwt.encode(claims, SECRET, algorithm="HS256")

    with pytest.raises(AuthenticationError):
        TokenService(SECRET, 5).verify_token(token)
