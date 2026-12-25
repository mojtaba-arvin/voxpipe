"""Security and deterministic contract tests for webhook primitives."""
from __future__ import annotations

import socket
import unittest

from voxpipe.events.webhooks import (
    WebhookDestinationError, WebhookSignatureError, sign_webhook_event,
    validate_webhook_destination, verify_webhook_signature,
)

SECRET = "s" * 48
EVENT = {"id": "evt-1", "type": "ingestion.completed", "data": {"asset_id": "asset-1"}}


def resolver_for(*addresses):
    return lambda host, port, type: [
        (socket.AF_INET if ":" not in address else socket.AF_INET6, socket.SOCK_STREAM,
         6, "", (address, port))
        for address in addresses
    ]


class WebhookSecurityTests(unittest.TestCase):
    def test_signature_is_stable_and_verifies(self):
        timestamp, signature = sign_webhook_event(EVENT, secret=SECRET, timestamp=1000)
        verify_webhook_signature(EVENT, secret=SECRET, timestamp=timestamp,
                                 signature=signature, now=1100)
        self.assertEqual(sign_webhook_event(EVENT, secret=SECRET, timestamp=1000), (timestamp, signature))

    def test_signature_rejects_modified_payload_and_stale_timestamp(self):
        timestamp, signature = sign_webhook_event(EVENT, secret=SECRET, timestamp=1000)
        with self.assertRaises(WebhookSignatureError):
            verify_webhook_signature({**EVENT, "type": "other"}, secret=SECRET,
                                     timestamp=timestamp, signature=signature, now=1000)
        with self.assertRaises(WebhookSignatureError):
            verify_webhook_signature(EVENT, secret=SECRET, timestamp=timestamp,
                                     signature=signature, now=1400)

    def test_signature_requires_versioned_header_and_strong_secret(self):
        with self.assertRaises(WebhookSignatureError):
            verify_webhook_signature(EVENT, secret=SECRET, timestamp=1000,
                                     signature="sha1=bad", now=1000)
        with self.assertRaises(ValueError):
            sign_webhook_event(EVENT, secret="short", timestamp=1000)

    def test_destination_requires_https_and_public_dns(self):
        self.assertEqual(validate_webhook_destination(
            "https://hooks.example.com/events", resolver=resolver_for("93.184.216.34")
        ), ("93.184.216.34",))
        with self.assertRaises(WebhookDestinationError):
            validate_webhook_destination("http://hooks.example.com", resolver=resolver_for("93.184.216.34"))
        with self.assertRaises(WebhookDestinationError):
            validate_webhook_destination("https://hooks.example.com", resolver=resolver_for("10.0.0.5"))

    def test_destination_rejects_mixed_public_and_private_dns_answers(self):
        with self.assertRaises(WebhookDestinationError):
            validate_webhook_destination(
                "https://hooks.example.com",
                resolver=resolver_for("93.184.216.34", "192.168.1.10"),
            )

    def test_destination_rejects_literal_private_ip_and_metadata_names(self):
        for url in ("https://127.0.0.1/events", "https://169.254.169.254/latest",
                    "https://metadata.google.internal/"):
            with self.subTest(url=url), self.assertRaises(WebhookDestinationError):
                validate_webhook_destination(url)

    def test_destination_rejects_userinfo_redirect_prone_port_and_fragments(self):
        for url in ("https://user:pass@hooks.example.com", "https://hooks.example.com:8443",
                    "https://hooks.example.com/events#fragment"):
            with self.subTest(url=url), self.assertRaises(WebhookDestinationError):
                validate_webhook_destination(url, resolver=resolver_for("93.184.216.34"))


if __name__ == "__main__":
    unittest.main()
