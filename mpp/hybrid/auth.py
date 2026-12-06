from __future__ import annotations

import hashlib
import hmac
import time


def canonical_request(method: str, path: str, timestamp: str, body: bytes) -> str:
    """Exactly the string the Worker re-builds before verifying."""
    digest = hashlib.sha256(body or b"").hexdigest()
    return f"{method.upper()}\n{path}\n{timestamp}\n{digest}"


def signature(secret: str, canonical: str) -> str:
    return hmac.new(
        (secret or "").encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def sign_headers(
    secret: str,
    engine_id: str,
    method: str,
    path: str,
    body: bytes,
    *,
    timestamp: int | None = None,
) -> dict[str, str]:
    """Headers for one engine call. The body is hashed, never the token."""
    stamp = str(int(timestamp if timestamp is not None else time.time()))
    return {
        "content-type": "application/json",
        "x-mpp-engine": engine_id,
        "x-mpp-timestamp": stamp,
        "x-mpp-signature": signature(
            secret, canonical_request(method, path, stamp, body)
        ),
    }


def verify_headers(
    secret: str,
    headers: dict[str, str],
    method: str,
    path: str,
    body: bytes,
    *,
    now: int | None = None,
    max_skew: int = 300,
) -> bool:
    """Local mirror of the Worker check (used by tests and diagnostics)."""
    lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    stamp = lowered.get("x-mpp-timestamp", "")
    received = lowered.get("x-mpp-signature", "")
    if not stamp or not received:
        return False
    current = int(now if now is not None else time.time())
    try:
        if abs(current - int(stamp)) > max(1, int(max_skew)):
            return False
    except (TypeError, ValueError):
        return False
    expected = signature(secret, canonical_request(method, path, stamp, body))
    return hmac.compare_digest(expected, received)
