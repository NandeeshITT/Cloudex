import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.adapters.security import TokenService, hash_password
from app.db.models import User
from app.domain.enums import Role


@pytest.fixture
def user(session: Session) -> User:
    user = User(
        email="login-test@example.com",
        password_hash=hash_password("Password123"),
        full_name="Login Test",
        role=Role.CUSTOMER,
    )
    session.add(user)
    session.commit()
    return user


def test_login_with_correct_password(
    client: TestClient, tokens: TokenService, user: User
) -> None:
    response = client.post(
        "/api/auth/login",
        json={"email": "Login-Test@example.com", "password": "Password123"},
    )

    assert response.status_code == 200
    assert response.json()["role"] == "CUSTOMER"
    assert tokens.verify_token(response.json()["token"]).id == user.id


def test_login_with_wrong_password(client: TestClient, user: User) -> None:
    response = client.post(
        "/api/auth/login", json={"email": user.email, "password": "wrong"}
    )

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "INVALID_CREDENTIALS",
            "message": "Email or password is incorrect",
        }
    }


def test_unknown_email_gets_the_same_answer_as_a_wrong_password(
    client: TestClient, user: User
) -> None:
    """Otherwise anyone could find out which emails have an account."""
    wrong_password_response = client.post(
        "/api/auth/login", json={"email": user.email, "password": "wrong"}
    )
    unknown_email_response = client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "Password123"}
    )

    assert unknown_email_response.status_code == wrong_password_response.status_code == 401
    assert unknown_email_response.json() == wrong_password_response.json()
