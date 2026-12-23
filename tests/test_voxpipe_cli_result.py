from __future__ import annotations

import unittest
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

from scripts.voxpipe_cli import APIError, get_result, create_extraction, get_extraction
from scripts.dev_quickstart import ensure_environment_file


SESSION = "11111111-1111-4111-8111-111111111111"
TRANSCRIPT = "22222222-2222-4222-8222-222222222222"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.paths = []

    def request(self, method, path, **kwargs):
        self.paths.append((method, path, kwargs))
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class TranscriptResultCLITests(unittest.TestCase):
    def test_completed_result_returns_transcript(self):
        payload = {"session_id": SESSION, "state": "completed", "result": {"text": "hello", "segments": []}}
        client = FakeClient([payload])
        self.assertEqual(get_result(client, SESSION), payload)
        self.assertEqual(client.paths, [("GET", f"/v1/ingestions/{SESSION}/result?limit=100&offset=0", {})])

    def test_wait_polls_pending_until_transcript_is_ready(self):
        pending = {"session_id": SESSION, "state": "pending", "error_code": "TRANSCRIPT_NOT_READY"}
        complete = {"session_id": SESSION, "state": "completed", "result": {"text": "hello"}}
        client = FakeClient([pending, complete])
        with patch("scripts.voxpipe_cli.time.sleep"):
            result = get_result(client, SESSION, wait=True, poll_interval=0.01, timeout=1)
        self.assertEqual(result, complete)
        self.assertEqual(len(client.paths), 2)

    def test_nonblocking_result_returns_pending_without_retry(self):
        client = FakeClient([{"session_id": SESSION, "state": "not_ready"}])
        result = get_result(client, SESSION)
        self.assertEqual(result["state"], "not_ready")
        self.assertEqual(len(client.paths), 1)

    def test_terminal_workflow_failure_is_reported(self):
        client = FakeClient([{"session_id": SESSION, "state": "failed", "error_code": "STT_MODEL_UNAVAILABLE"}])
        with self.assertRaises(APIError) as raised:
            get_result(client, SESSION, wait=True)
        self.assertEqual(raised.exception.code, "STT_MODEL_UNAVAILABLE")

    def test_wait_timeout_does_not_cancel_or_hide_pending_work(self):
        client = FakeClient([{"session_id": SESSION, "state": "pending"}])
        with patch("scripts.voxpipe_cli.time.monotonic", side_effect=[10.0, 12.0]):
            with self.assertRaises(APIError) as raised:
                get_result(client, SESSION, wait=True, poll_interval=0.01, timeout=1)
        self.assertEqual(raised.exception.code, "RESULT_WAIT_TIMEOUT")
        self.assertEqual(len(client.paths), 1)

    def test_pagination_can_pin_an_immutable_transcript_revision(self):
        client = FakeClient([{"session_id": SESSION, "state": "completed", "result": {"text": "page"}}])
        get_result(client, SESSION, limit=25, offset=50, transcript_id=TRANSCRIPT, revision=3)
        self.assertEqual(client.paths[0][1], (
            f"/v1/ingestions/{SESSION}/result?limit=25&offset=50&transcript_id={TRANSCRIPT}&revision=3"
        ))

    def test_transcript_selector_requires_both_id_and_revision(self):
        client = FakeClient([])
        with self.assertRaises(ValueError):
            get_result(client, SESSION, transcript_id=TRANSCRIPT)
        self.assertEqual(client.paths, [])

    def test_invalid_identifiers_and_bounds_are_rejected_before_network(self):
        client = FakeClient([])
        for kwargs in ({"limit": 0}, {"offset": 10001}, {"revision": 0, "transcript_id": TRANSCRIPT}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                get_result(client, SESSION, **kwargs)
        with self.assertRaises(ValueError):
            get_result(client, "not-a-uuid")
        self.assertEqual(client.paths, [])

    def test_quickstart_token_includes_only_required_transcript_result_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            values = ensure_environment_file(Path(directory) / ".env")
        scopes = values["API_TOKEN_HASHES"].split(":", 2)[2].split(",")
        self.assertEqual(scopes, ["ingestion:read", "ingestion:write", "transcript:read", "transcript:result:read", "transcript:extract", "structured:read", "evidence:excerpt:read"])
        self.assertEqual(values["API_TOKEN_HASHES"].split(":", 1)[0], hashlib.sha256(values["VOXPIPE_API_TOKEN"].encode()).hexdigest())

    def test_existing_quickstart_environment_is_upgraded_without_resetting_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            original = ensure_environment_file(path)
            old_token = original["VOXPIPE_API_TOKEN"]
            original["API_TOKEN_HASHES"] = (
                original["API_TOKEN_HASHES"].split(":", 2)[0] + ":" +
                original["TENANT_ID"] + ":ingestion:read,ingestion:write,transcript:read"
            )
            path.write_text("\n".join(f"{key}={value}" for key, value in original.items()) + "\n")
            path.chmod(0o600)
            upgraded = ensure_environment_file(path)
        self.assertEqual(upgraded["POSTGRES_PASSWORD"], original["POSTGRES_PASSWORD"])
        self.assertEqual(upgraded["APP_DB_PASSWORD"], original["APP_DB_PASSWORD"])
        self.assertEqual(upgraded["TENANT_ID"], original["TENANT_ID"])
        self.assertNotEqual(upgraded["VOXPIPE_API_TOKEN"], old_token)
        self.assertIn("transcript:result:read", upgraded["API_TOKEN_HASHES"])
        self.assertEqual(upgraded["API_TOKEN_HASHES"].split(":", 1)[0],
                         hashlib.sha256(upgraded["VOXPIPE_API_TOKEN"].encode()).hexdigest())

    def test_create_extraction_posts_immutable_revision(self):
        client = FakeClient([{"extraction_id": SESSION, "state": "pending"}])
        result = create_extraction(client, TRANSCRIPT, 2)
        self.assertEqual(result["state"], "pending")
        self.assertEqual(client.paths, [("POST", f"/v1/transcripts/{TRANSCRIPT}/extractions", {"payload": {"revision": 2}})])

    def test_create_extraction_rejects_invalid_source_before_network(self):
        client = FakeClient([])
        with self.assertRaises(ValueError):
            create_extraction(client, "invalid", 1)
        with self.assertRaises(ValueError):
            create_extraction(client, TRANSCRIPT, 0)
        self.assertEqual(client.paths, [])

    def test_get_extraction_waits_until_completed(self):
        pending = {"extraction_id": SESSION, "state": "running"}
        complete = {"extraction_id": SESSION, "state": "completed", "result": {"entities": []}}
        client = FakeClient([pending, complete])
        with patch("scripts.voxpipe_cli.time.sleep"):
            result = get_extraction(client, SESSION, wait=True, poll_interval=0.01, timeout=1)
        self.assertEqual(result, complete)
        self.assertEqual(len(client.paths), 2)

    def test_get_extraction_reports_failure_and_timeout(self):
        failed = FakeClient([{"extraction_id": SESSION, "state": "failed", "error_code": "STRUCTURED_PROVIDER_FAILED"}])
        with self.assertRaises(APIError) as raised:
            get_extraction(failed, SESSION, wait=True)
        self.assertEqual(raised.exception.code, "STRUCTURED_PROVIDER_FAILED")
        pending = FakeClient([{"extraction_id": SESSION, "state": "pending"}])
        with patch("scripts.voxpipe_cli.time.monotonic", side_effect=[10.0, 12.0]):
            with self.assertRaises(APIError) as raised:
                get_extraction(pending, SESSION, wait=True, poll_interval=0.01, timeout=1)
        self.assertEqual(raised.exception.code, "EXTRACTION_WAIT_TIMEOUT")

    def test_completed_response_must_include_result_object(self):
        client = FakeClient([{"session_id": SESSION, "state": "completed"}])
        with self.assertRaises(APIError) as raised:
            get_result(client, SESSION)
        self.assertEqual(raised.exception.code, "INVALID_API_RESPONSE")


if __name__ == "__main__":
    unittest.main()
