"""HMAC-SHA256 request signing between the backend and n8n.

Both directions use the shared ``PACKINTEL_WORKFLOW_SECRET`` with a direction prefix (domain
separation), a UNIX timestamp (replay window) and a SHA-256 of the exact body bytes:

    message   = "<purpose>.v1.<timestamp>.<sha256_hex(body)>"
    signature = hex(HMAC_SHA256(secret, message))

Headers: ``X-PackIntel-Timestamp: <ts>`` and ``X-PackIntel-Signature: v1=<signature>``.

* backend -> n8n (purpose ``trigger``): verified by the workflow's first Code node.
* n8n -> backend (purpose ``callback``): verified by ``verify_signature`` before any parsing.
* n8n error workflow -> backend (purpose ``error``): crash notifications.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Literal

TIMESTAMP_HEADER = "X-PackIntel-Timestamp"
SIGNATURE_HEADER = "X-PackIntel-Signature"

Purpose = Literal["trigger", "callback", "error"]


class SignatureError(Exception):
    """Signature missing, malformed, expired or not matching."""


def canonical_json(payload: Any) -> bytes:
    """Compact JSON identical to JavaScript's ``JSON.stringify`` for our payload shapes."""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_signature(secret: str, purpose: Purpose, timestamp: int, body: bytes) -> str:
    message = f"{purpose}.v1.{timestamp}.{hashlib.sha256(body).hexdigest()}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def sign(secret: str, purpose: Purpose, body: bytes, *, now: int | None = None) -> dict[str, str]:
    timestamp = int(now if now is not None else time.time())
    return {
        TIMESTAMP_HEADER: str(timestamp),
        SIGNATURE_HEADER: f"v1={compute_signature(secret, purpose, timestamp, body)}",
    }


def verify_signature(
    secret: str,
    purpose: Purpose,
    body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
    *,
    tolerance_seconds: int,
    now: int | None = None,
) -> None:
    if not timestamp_header or not signature_header:
        raise SignatureError("missing signature headers")
    try:
        timestamp = int(timestamp_header)
    except ValueError as exc:
        raise SignatureError("malformed timestamp") from exc
    current = int(now if now is not None else time.time())
    if abs(current - timestamp) > tolerance_seconds:
        raise SignatureError("timestamp outside tolerance window")

    scheme, _, provided = signature_header.partition("=")
    if scheme != "v1" or not provided:
        raise SignatureError("unsupported signature scheme")
    expected = compute_signature(secret, purpose, timestamp, body)
    if not hmac.compare_digest(expected, provided.strip().lower()):
        raise SignatureError("signature mismatch")
