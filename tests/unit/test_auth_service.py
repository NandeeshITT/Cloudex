import uuid

import pytest

from app.adapters.security import CurrentUser, TokenService, hash_password
from app.db.models import User
from app.domain.enums import Role
from app.domain.errors import AuthenticationError
from app.services.auth import AuthService

TOKENS = TokenService("unit-test-secret-that-is-long-enough", expiry_minutes=5)
USER = User(
    id=uuid.uuid4(),
    email="partner@example.com",
    password_hash=hash_password("Password123"),
    full_name="Test Partner",
    role=Role.PARTNER,
)


class FakeUserRepository:
    def get_user_by_email(self, email: str) -> User | None:
        return USER if email == USER.email else None


@pytest.fixture
def service() -> AuthService:
    return AuthService(FakeUserRepository(), TOKENS)


def test_login_returns_token_for_the_user(service: AuthService) -> None:
    result = service.login("partner@example.com", "Password123")

    assert result.role is Role.PARTNER
    assert TOKENS.verify_token(result.token) == CurrentUser(id=USER.id, role=Role.PARTNER)


def test_email_ignores_case_and_spaces(service: AuthService) -> None:
    assert service.login("  Partner@Example.COM ", "Password123").token


def test_wrong_password_and_unknown_email_give_the_same_error(
    service: AuthService,
) -> None:
    with pytest.raises(AuthenticationError) as wrong_password:
        service.login("partner@example.com", "wrong")
    with pytest.raises(AuthenticationError) as unknown_email:
        service.login("nobody@example.com", "Password123")

    assert wrong_password.value.code == "INVALID_CREDENTIALS"
    assert wrong_password.value.code == unknown_email.value.code
    assert wrong_password.value.message == unknown_email.value.message
