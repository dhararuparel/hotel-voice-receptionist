"""Webhook/WebSocket authentication and abuse-protection helpers for telephony."""

from collections import deque
import hashlib
import hmac
from threading import Lock
import time


def verify_webhook_token(provided_token: str | None, expected_secret: str) -> bool:
    """Verify a shared webhook/WebSocket secret in constant time (fail-closed)."""
    expected = expected_secret.strip()
    if not expected:
        return False
    if not provided_token or not provided_token.strip():
        return False
    return hmac.compare_digest(provided_token.strip(), expected)


def verify_hmac_signature(
    payload: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Validate an Exotel-style `sha256=<hex>` HMAC signature header."""
    expected_secret = secret.strip()
    if not expected_secret or not signature_header:
        return False
    cleaned = signature_header.strip()
    if cleaned.lower().startswith("sha256="):
        provided_hex = cleaned[7:].strip().lower()
    else:
        provided_hex = cleaned.lower()
    computed = hmac.new(
        expected_secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided_hex, computed)


class SimpleRateLimiter:
    """Bounded per-key sliding-window rate limiter for webhooks and WS handshakes."""

    def __init__(self, max_requests: int = 60, window_seconds: float = 60.0) -> None:
        self._max_requests = max_requests
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        """Return True if request is within limit, False otherwise."""
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                return False
            bucket.append(now)
            # Opportunistic cleanup of stale keys.
            if len(self._hits) > 1000:
                stale = [k for k, v in self._hits.items() if not v or v[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            return True
