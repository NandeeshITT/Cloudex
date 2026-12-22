"""Fixtures for tests that use the real test database (cloudex_test)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session

from app.adapters.security import TokenService
from app.api.dependencies import get_token_service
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
def client(session: Session, tokens: TokenService) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_token_service] = lambda: tokens
    return TestClient(app)
