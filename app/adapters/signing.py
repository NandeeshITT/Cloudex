"""HMAC signatures for payment callbacks.

The gateway signs the exact bytes it sends with a secret we share. We sign the
bytes we received the same way; if the results match, the message is genuine
and unchanged. Changing even one character gives a different signature.
"""

import hashlib
import hmac

SIGNATURE_PREFIX = "sha256="


def create_signature(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return SIGNATURE_PREFIX + digest


def is_valid_signature(body: bytes, signature: str | None, secret: str) -> bool:
    if not signature:
        return False
    # compare_digest takes the same time whatever the input, so an attacker
    # can't guess the signature one character at a time by measuring replies.
    return hmac.compare_digest(create_signature(body, secret), signature)
