import pytest

from app.adapters.signing import is_valid, sign

SECRET = "unit-test-webhook-secret-long-enough"
BODY = b'{"event_id":"evt_1","payment_reference":"pay_1","status":"SUCCEEDED"}'


def test_signature_made_with_the_secret_is_valid() -> None:
    assert sign(BODY, SECRET).startswith("sha256=")
    assert is_valid(BODY, sign(BODY, SECRET), SECRET)


@pytest.mark.parametrize(
    ("body", "signature"),
    [
        (BODY.replace(b"SUCCEEDED", b"FAILED"), sign(BODY, SECRET)),  # message changed
        (BODY, sign(BODY, "someone-elses-secret-long-enough-1")),  # wrong secret
        (BODY, None),  # no signature
        (BODY, ""),
        (BODY, sign(BODY, SECRET)[:-1] + "0"),  # one character off
    ],
    ids=["changed message", "wrong secret", "missing", "empty", "one character off"],
)
def test_anything_else_is_refused(body: bytes, signature: str | None) -> None:
    assert not is_valid(body, signature, SECRET)
