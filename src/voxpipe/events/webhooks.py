"""Secure primitives for tenant-scoped webhook destinations and signatures."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import time
from urllib.parse import urlsplit


class WebhookDestinationError(ValueError):
    """A webhook destination violates the outbound network policy."""


class WebhookSignatureError(ValueError):
    """A webhook signature is invalid, stale, or malformed."""


def new_webhook_secret() -> str:
    """Create a high-entropy secret; callers must return it only once."""
    return secrets.token_urlsafe(32)


def canonical_event_bytes(event: dict) -> bytes:
    if not isinstance(event, dict):
        raise ValueError("event must be a JSON object")
    try:
        return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError("event must contain finite JSON values") from None


def sign_webhook_event(event: dict, *, secret: str, timestamp: int | None = None) -> tuple[int, str]:
    if not isinstance(secret, str) or len(secret) < 32:
        raise ValueError("webhook secret must contain at least 32 characters")
    issued_at = int(time.time()) if timestamp is None else timestamp
    if isinstance(issued_at, bool) or not isinstance(issued_at, int) or issued_at < 0:
        raise ValueError("timestamp must be a non-negative integer")
    payload = canonical_event_bytes(event)
    signed = str(issued_at).encode("ascii") + b"." + payload
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return issued_at, "v1=" + digest


def verify_webhook_signature(
    event: dict,
    *,
    secret: str,
    timestamp: int,
    signature: str,
    now: int | None = None,
    tolerance_seconds: int = 300,
) -> None:
    if isinstance(tolerance_seconds, bool) or not isinstance(tolerance_seconds, int) or tolerance_seconds < 1:
        raise ValueError("tolerance_seconds must be a positive integer")
    current = int(time.time()) if now is None else now
    if isinstance(timestamp, bool) or not isinstance(timestamp, int) or abs(current - timestamp) > tolerance_seconds:
        raise WebhookSignatureError("webhook timestamp is outside the replay window")
    if not isinstance(signature, str) or not signature.startswith("v1="):
        raise WebhookSignatureError("webhook signature format is unsupported")
    _, expected = sign_webhook_event(event, secret=secret, timestamp=timestamp)
    if not hmac.compare_digest(expected, signature):
        raise WebhookSignatureError("webhook signature does not match the canonical event")


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_global and not (
        address.is_private or address.is_loopback or address.is_link_local
        or address.is_multicast or address.is_reserved or address.is_unspecified
    )


def validate_webhook_destination(url: str, *, resolver=None) -> tuple[str, ...]:
    """Validate HTTPS destination and resolve only globally routable addresses.

    Call at subscription creation and again immediately before every delivery.
    The delivery client must pin one of the returned addresses, preserve TLS
    hostname verification, and refuse redirects to avoid DNS rebinding/redirect
    bypasses between validation and connection.
    """
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise WebhookDestinationError("destination URL is empty or too long")
    parsed = urlsplit(url)
    if (
        parsed.scheme.lower() != "https" or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or parsed.fragment or parsed.port not in (None, 443)
    ):
        raise WebhookDestinationError("destination must be an HTTPS URL on port 443 without userinfo or fragment")
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise WebhookDestinationError("destination hostname is not publicly routable")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = (str(literal),)
    else:
        lookup = resolver or socket.getaddrinfo
        try:
            records = lookup(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            raise WebhookDestinationError("destination hostname could not be resolved") from None
        addresses = tuple(sorted({record[4][0].split("%", 1)[0] for record in records}))
    if not addresses or any(not _is_public_address(address) for address in addresses):
        raise WebhookDestinationError("all resolved destination addresses must be globally routable")
    return addresses
