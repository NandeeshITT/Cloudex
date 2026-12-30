"""Fixtures for tests that use the real test database (cloudex_test)."""

import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser, TokenService
from app.db.models import User
from app.domain.enums import Role
from app.api.dependencies import get_token_service
from app.api.payments import is_simulated_gateway_enabled, get_webhook_secret
from app.config import get_settings
from app.db.session import get_session
from app.main import create_app


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    url = get_settings().test_database_url
    if url is None:
        pytest.fail("TEST_DATABASE_URL is not set in .env")
    # Safety net: tests must never run against the development database.
    if not (make_url(url).database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must point to a database ending in _test")

    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose changes, even committed ones, are undone after the test."""
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


@pytest.fixture
def tokens() -> TokenService:
    return TokenService("integration-test-secret-long-enough", expiry_minutes=5)


@pytest.fixture
def make_user(session: Session) -> Callable[[Role], User]:
    """Create a real user, so audit entries and other links to users are valid."""

    def make(role: Role) -> User:
        user = User(
            email=f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.com",
            password_hash="not-used-in-these-tests",
            full_name=f"Test {role.title()}",
            role=role,
        )
        session.add(user)
        session.flush()
        return user

    return make


@pytest.fixture
def headers_for(tokens: TokenService) -> Callable[[User], dict[str, str]]:
    def build_headers(user: User) -> dict[str, str]:
        token = tokens.create_token(CurrentUser(id=user.id, role=Role(user.role)))
        return {"Authorization": f"Bearer {token}"}

    return build_headers


@pytest.fixture
def as_role(make_user, headers_for) -> Callable[[Role], dict[str, str]]:
    """Headers for a new user with the given role."""
    return lambda role: headers_for(make_user(role))


@pytest.fixture
def admin_user(make_user) -> User:
    return make_user(Role.ADMIN)


@pytest.fixture
def admin(admin_user: User, headers_for) -> dict[str, str]:
    return headers_for(admin_user)


@pytest.fixture
def login(client: TestClient) -> Callable[[str], dict[str, str]]:
    """Log in through the API with the test password; returns auth headers."""

    def get_headers(email: str) -> dict[str, str]:
        response = client.post("/api/auth/login", json={"email": email, "password": "Password123"})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    return get_headers


@pytest.fixture
def new_partner(client: TestClient, admin: dict[str, str], login) -> Callable[..., tuple[dict, dict[str, str]]]:
    """Create a partner through the API and log in as them: (partner, headers)."""

    def make(**changes: object) -> tuple[dict, dict[str, str]]:
        body = {
            "email": f"partner-{uuid.uuid4().hex[:8]}@example.com",
            "full_name": "Test Partner",
            "password": "Password123",
            "commission_bps": 1000,
            "address": "1 Partner Street",
        } | changes
        response = client.post("/api/partners", json=body, headers=admin)
        assert response.status_code == 201, response.text
        return response.json(), login(body["email"])

    return make


@pytest.fixture
def new_customer(client: TestClient, admin: dict[str, str], login) -> Callable[..., tuple[dict, dict[str, str]]]:
    """Create a customer through the API (optionally under a partner): (customer, headers)."""

    def make(**changes: object) -> tuple[dict, dict[str, str]]:
        body = {
            "email": f"customer-{uuid.uuid4().hex[:8]}@example.com",
            "full_name": "Test Customer",
            "password": "Password123",
            "billing_address": "1 Customer Street",
        } | changes
        response = client.post("/api/customers", json=body, headers=admin)
        assert response.status_code == 201, response.text
        return response.json(), login(body["email"])

    return make


@pytest.fixture
def new_product(client: TestClient, admin: dict[str, str]) -> Callable[..., dict]:
    def make(**changes: object) -> dict:
        body = {
            "name": f"Product {uuid.uuid4().hex[:6]}",
            "price_paise": 499_900,
            "payment_modes": ["ONLINE", "OFFLINE"],
        } | changes
        response = client.post("/api/products", json=body, headers=admin)
        assert response.status_code == 201, response.text
        return response.json()

    return make


WEBHOOK_SECRET = "integration-test-webhook-secret-long-enough"


@pytest.fixture
def client(session: Session, tokens: TokenService) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_token_service] = lambda: tokens
    # Tests don't depend on the payment settings in your .env.
    app.dependency_overrides[get_webhook_secret] = lambda: WEBHOOK_SECRET
    app.dependency_overrides[is_simulated_gateway_enabled] = lambda: True
    return TestClient(app)
