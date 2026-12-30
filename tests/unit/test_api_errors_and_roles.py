"""Role checks and the error shape, over HTTP but without a database."""

import uuid

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.adapters.security import CurrentUser, TokenService
from app.api.dependencies import get_token_service, require_role
from app.db.session import get_session
from app.domain.enums import Role
from app.main import create_app

TOKENS = TokenService("unit-test-secret-that-is-long-enough", expiry_minutes=5)


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_token_service] = lambda: TOKENS
    app.dependency_overrides[get_session] = lambda: None

    @app.get("/admin-only", dependencies=[Depends(require_role(Role.ADMIN))])
    def reach_admin_page() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail")

    return TestClient(app, raise_server_exceptions=False)


def build_auth_header(role: Role) -> dict[str, str]:
    token = TOKENS.create_token(CurrentUser(id=uuid.uuid4(), role=role))
    return {"Authorization": f"Bearer {token}"}


def test_allowed_role_gets_through(client: TestClient) -> None:
    response = client.get("/admin-only", headers=build_auth_header(Role.ADMIN))

    assert response.status_code == 200


@pytest.mark.parametrize("role", [Role.PARTNER, Role.CUSTOMER])
def test_other_roles_are_forbidden(client: TestClient, role: Role) -> None:
    response = client.get("/admin-only", headers=build_auth_header(role))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nonsense"}])
def test_missing_or_bad_token_is_unauthenticated(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.get("/admin-only", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_invalid_body_names_the_field_but_not_the_value(client: TestClient) -> None:
    password = "x" * 129
    response = client.post(
        "/api/auth/login", json={"email": "a@example.com", "password": password}
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert "password" in error["message"]
    assert password not in response.text


def test_unknown_url_uses_the_error_shape(client: TestClient) -> None:
    response = client.get("/nope")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_unexpected_error_hides_details(client: TestClient) -> None:
    response = client.get("/crash")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret internal detail" not in response.text


def test_unexpected_error_is_logged_for_investigation(client: TestClient, caplog) -> None:
    with caplog.at_level("ERROR", logger="cloudex"):
        client.get("/crash")

    [record] = [record for record in caplog.records if record.name == "cloudex"]
    assert "GET /crash" in record.getMessage()
    assert record.exc_info is not None  # the full traceback is in the log
    assert "secret internal detail" in str(record.exc_info[1])


def test_database_down_is_a_temporary_503(caplog) -> None:
    from sqlalchemy.exc import OperationalError

    def raise_connection_error():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        yield  # makes this a generator, like the real session dependency

    app = create_app()
    app.dependency_overrides[get_token_service] = lambda: TOKENS
    app.dependency_overrides[get_session] = raise_connection_error
    with caplog.at_level("ERROR", logger="cloudex"):
        response = TestClient(app, raise_server_exceptions=False).get(
            "/api/products", headers=build_auth_header(Role.ADMIN)
        )

    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "SERVICE_UNAVAILABLE",
        "message": "The database is not reachable. Please try again shortly.",
    }
    assert any(record.name == "cloudex" and record.exc_info for record in caplog.records)


def test_broken_json_gets_a_plain_message(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", content=b'{"email": ', headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "request body: the JSON is not valid",
    }
