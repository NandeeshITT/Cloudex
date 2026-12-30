"""Settings: defaults that must stay safe when a deploy forgets to set them."""

import pytest

from app.config import Settings


@pytest.fixture
def required_settings(monkeypatch) -> None:
    """Only the settings that have no default, whatever this computer has set."""
    monkeypatch.delenv("FAKE_GATEWAY_ENABLED", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused")
    monkeypatch.setenv("JWT_SECRET", "x" * 32)
    monkeypatch.setenv("PAYMENT_WEBHOOK_SECRET", "x" * 32)


def test_fake_gateway_is_off_when_not_set(required_settings) -> None:
    assert Settings(_env_file=None).fake_gateway_enabled is False


def test_fake_gateway_can_be_switched_on(required_settings, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_GATEWAY_ENABLED", "true")

    assert Settings(_env_file=None).fake_gateway_enabled is True
