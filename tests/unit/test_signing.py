import pytest

from app.adapters.signing import is_valid_signature, create_signature

SECRET = "unit-test-webhook-secret-long-enough"
BODY = b'{"event_id":"evt_1","payment_reference":"pay_1","status":"SUCCEEDED"}'


def test_signature_made_with_the_secret_is_valid() -> None:
    assert create_signature(BODY, SECRET).startswith("sha256=")
    assert is_valid_signature(BODY, create_signature(BODY, SECRET), SECRET)


@pytest.mark.parametrize(
    ("body", "signature"),
    [
        (BODY.replace(b"SUCCEEDED", b"FAILED"), create_signature(BODY, SECRET)),  # message changed
        (BODY, create_signature(BODY, "someone-elses-secret-long-enough-1")),  # wrong secret
        (BODY, None),  # no signature
        (BODY, ""),
        (BODY, create_signature(BODY, SECRET)[:-1] + "0"),  # one character off
    ],
    ids=["changed message", "wrong secret", "missing", "empty", "one character off"],
)
def test_anything_else_is_refused(body: bytes, signature: str | None) -> None:
    assert not is_valid_signature(body, signature, SECRET)
