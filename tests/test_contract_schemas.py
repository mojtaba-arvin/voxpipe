"""Schema and fixture tests for public/internal VoxPipe contracts."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from voxpipe.streaming.protocol import ChunkEnvelope, StreamingSession


ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "contracts" / "schemas"
EXAMPLES = ROOT / "contracts" / "examples"


class ContractSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.asset_schema = json.loads(
            (SCHEMAS / "audio-asset.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.session_schema = json.loads(
            (SCHEMAS / "ingestion-session.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.transcript_schema = json.loads(
            (SCHEMAS / "transcript.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.structured_schema = json.loads(
            (SCHEMAS / "structured-intelligence.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.evidence_reference_schema = json.loads(
            (SCHEMAS / "evidence-reference.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.evidence_resolution_schema = json.loads(
            (SCHEMAS / "evidence-resolution.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.conversation_timeline_schema = json.loads(
            (SCHEMAS / "conversation-timeline.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.webhook_event_v1_schema = json.loads(
            (SCHEMAS / "webhook-event.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.webhook_event_v1_1_schema = json.loads(
            (SCHEMAS / "webhook-event.v1_1.schema.json").read_text(encoding="utf-8")
        )
        cls.streaming_session_schema = json.loads(
            (SCHEMAS / "streaming-session.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.streaming_chunk_schema = json.loads(
            (SCHEMAS / "streaming-chunk.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.streaming_event_schema = json.loads(
            (SCHEMAS / "streaming-event.v1.schema.json").read_text(encoding="utf-8")
        )
        cls.schema_registry = Registry().with_resource(
            cls.evidence_reference_schema["$id"],
            Resource.from_contents(cls.evidence_reference_schema),
        )
        Draft202012Validator.check_schema(cls.asset_schema)
        Draft202012Validator.check_schema(cls.session_schema)
        Draft202012Validator.check_schema(cls.transcript_schema)
        Draft202012Validator.check_schema(cls.structured_schema)
        Draft202012Validator.check_schema(cls.evidence_reference_schema)
        Draft202012Validator.check_schema(cls.evidence_resolution_schema)
        Draft202012Validator.check_schema(cls.conversation_timeline_schema)
        Draft202012Validator.check_schema(cls.webhook_event_v1_schema)
        Draft202012Validator.check_schema(cls.webhook_event_v1_1_schema)
        Draft202012Validator.check_schema(cls.streaming_session_schema)
        Draft202012Validator.check_schema(cls.streaming_chunk_schema)
        Draft202012Validator.check_schema(cls.streaming_event_schema)
        cls.asset_validator = Draft202012Validator(
            cls.asset_schema, format_checker=FormatChecker()
        )
        cls.session_validator = Draft202012Validator(
            cls.session_schema, format_checker=FormatChecker()
        )
        cls.transcript_validator = Draft202012Validator(
            cls.transcript_schema, format_checker=FormatChecker()
        )
        cls.structured_validator = Draft202012Validator(
            cls.structured_schema, registry=cls.schema_registry, format_checker=FormatChecker()
        )
        cls.evidence_reference_validator = Draft202012Validator(
            cls.evidence_reference_schema, format_checker=FormatChecker()
        )
        cls.evidence_resolution_validator = Draft202012Validator(
            cls.evidence_resolution_schema, registry=cls.schema_registry, format_checker=FormatChecker()
        )
        cls.conversation_timeline_validator = Draft202012Validator(
            cls.conversation_timeline_schema, format_checker=FormatChecker()
        )
        cls.webhook_event_v1_validator = Draft202012Validator(
            cls.webhook_event_v1_schema, format_checker=FormatChecker()
        )
        cls.webhook_event_v1_1_validator = Draft202012Validator(
            cls.webhook_event_v1_1_schema, format_checker=FormatChecker()
        )
        cls.streaming_session_validator = Draft202012Validator(
            cls.streaming_session_schema, format_checker=FormatChecker()
        )
        cls.streaming_chunk_validator = Draft202012Validator(
            cls.streaming_chunk_schema, format_checker=FormatChecker()
        )
        cls.streaming_event_validator = Draft202012Validator(
            cls.streaming_event_schema, format_checker=FormatChecker()
        )
        cls.asset_example = json.loads(
            (EXAMPLES / "audio-asset.valid.json").read_text(encoding="utf-8")
        )
        cls.session_example = json.loads(
            (EXAMPLES / "ingestion-session.valid.json").read_text(encoding="utf-8")
        )
        cls.transcript_example = json.loads(
            (EXAMPLES / "transcript.valid.json").read_text(encoding="utf-8")
        )
        cls.webhook_event_v1_example = json.loads(
            (EXAMPLES / "webhook-event.valid.json").read_text(encoding="utf-8")
        )
        cls.webhook_event_v1_1_example = json.loads(
            (EXAMPLES / "webhook-event.v1_1.valid.json").read_text(encoding="utf-8")
        )
        cls.streaming_session_example = json.loads(
            (EXAMPLES / "streaming-session.valid.json").read_text(encoding="utf-8")
        )
        cls.streaming_chunk_example = json.loads(
            (EXAMPLES / "streaming-chunk.valid.json").read_text(encoding="utf-8")
        )

    def test_schemas_are_valid_draft_2020_12(self) -> None:
        Draft202012Validator.check_schema(self.asset_schema)
        Draft202012Validator.check_schema(self.session_schema)
        Draft202012Validator.check_schema(self.transcript_schema)
        Draft202012Validator.check_schema(self.structured_schema)
        Draft202012Validator.check_schema(self.evidence_reference_schema)
        Draft202012Validator.check_schema(self.evidence_resolution_schema)
        Draft202012Validator.check_schema(self.conversation_timeline_schema)
        Draft202012Validator.check_schema(self.streaming_session_schema)
        Draft202012Validator.check_schema(self.streaming_chunk_schema)
        Draft202012Validator.check_schema(self.streaming_event_schema)

    def test_valid_examples_pass(self) -> None:
        self.asset_validator.validate(self.asset_example)
        self.session_validator.validate(self.session_example)
        self.transcript_validator.validate(self.transcript_example)
        self.webhook_event_v1_validator.validate(self.webhook_event_v1_example)
        self.webhook_event_v1_1_validator.validate(self.webhook_event_v1_1_example)
        self.streaming_session_validator.validate(self.streaming_session_example)
        self.streaming_chunk_validator.validate(self.streaming_chunk_example)
        structured = {
            "schema_version": "1.0.0",
            "document_id": "c0f7d9b8-0f7b-4b16-a2b2-2c0d9c8a0101",
            "asset_id": "9d6eaa44-70c4-4d42-91d8-47d4d4c6f002",
            "transcript_id": "8e45d7a1-9b7b-4c43-a2b4-4d88efc4c101",
            "transcript_revision": 1,
            "provenance": {"provider": "local", "model": "fixture", "model_version": "1", "prompt_version": "prompt-v1", "schema_version": "1.0.0", "extracted_at": "2026-11-20T12:00:00Z"},
            "entities": [], "events": [], "topics": [], "relations": [], "action_items": []
        }
        self.structured_validator.validate(structured)
        structured["events"] = [{"claim_id": "b0f7d9b8-0f7b-4b16-a2b2-2c0d9c8a0101", "value": {"name": "سلام", "event_type": "meeting"}, "confidence": 0.9, "evidence": [{"segment_id": "a0f7d9b8-0f7b-4b16-a2b2-2c0d9c8a0101", "start_char": 0, "end_char": 5, "quote": "سلام", "evidence_reference": {"schema_version": "1.0.0", "transcript_id": "8e45d7a1-9b7b-4c43-a2b4-4d88efc4c101", "transcript_revision": 1, "segment_id": "a0f7d9b8-0f7b-4b16-a2b2-2c0d9c8a0101", "start_char": 0, "end_char": 4, "quote": "سلام"}}]}]
        self.structured_validator.validate(structured)

    def test_evidence_reference_and_resolution_contracts_are_versioned_and_bounded(self) -> None:
        reference = {
            "schema_version": "1.0.0",
            "transcript_id": "8e45d7a1-9b7b-4c43-a2b4-4d88efc4c101",
            "transcript_revision": 1,
            "segment_id": "a0f7d9b8-0f7b-4b16-a2b2-2c0d9c8a0101",
            "start_char": 0,
            "end_char": 5,
            "quote": "سلام",
        }
        self.evidence_reference_validator.validate(reference)
        resolution = {
            "schema_version": "1.0.0",
            "reference": reference,
            "source": {
                "asset_id": "9d6eaa44-70c4-4d42-91d8-47d4d4c6f002",
                "audio_sha256": "a" * 64,
                "transcript_id": reference["transcript_id"],
                "transcript_revision": 1,
                "language": "fa-IR",
                "provider": "local",
                "model": "fixture",
                "generated_at": "2026-11-20T12:00:00Z",
            },
            "time_range": {"start_ms": 0, "end_ms": 500, "interval": "half_open", "timebase": "milliseconds"},
        }
        self.evidence_resolution_validator.validate(resolution)
        resolution["time_range"]["end_ms"] = 0
        self.assertFalse(self.evidence_resolution_validator.is_valid(resolution))

    def test_stream_session_contract_is_valid(self) -> None:
        session = dict(self.session_example)
        session["mode"] = "stream"
        session["state"] = "receiving"
        session.pop("asset_id")
        self.session_validator.validate(session)

    def test_v1_schema_identity_and_required_fields_are_stable(self) -> None:
        self.assertEqual(self.asset_schema["$id"], "urn:voxpipe:schema:audio-asset:1.0.0")
        self.assertEqual(self.session_schema["$id"], "urn:voxpipe:schema:ingestion-session:1.0.0")
        self.assertEqual(self.transcript_schema["$id"], "urn:voxpipe:schema:transcript:1.0.0")
        self.assertEqual(self.structured_schema["$id"], "urn:voxpipe:schema:structured-intelligence:1.0.0")
        self.assertEqual(self.evidence_reference_schema["$id"], "urn:voxpipe:schema:evidence-reference:1.0.0")
        self.assertEqual(self.evidence_resolution_schema["$id"], "urn:voxpipe:schema:evidence-resolution:1.0.0")
        self.assertTrue({"transcript_id", "asset_id", "language", "segments", "speakers", "provenance"} <= set(self.transcript_schema["required"]))
        self.assertTrue({"asset_id", "tenant_id", "media", "integrity", "storage"} <= set(self.asset_schema["required"]))
        self.assertTrue({"session_id", "tenant_id", "mode", "state", "idempotency_key"} <= set(self.session_schema["required"]))


    def test_conversation_timeline_schema_is_versioned_and_overlap_aware(self) -> None:
        self.assertEqual(self.conversation_timeline_schema["$id"], "urn:voxpipe:schema:conversation-timeline:1.0.0")
        self.assertEqual(self.webhook_event_v1_schema["$id"], "urn:voxpipe:webhook-event:1.0.0")
        self.assertEqual(self.webhook_event_v1_1_schema["$id"], "urn:voxpipe:webhook-event:1.1.0")
        timeline = {
            "schema_version": "1.0.0",
            "conversation_id": "00000000-0000-4000-8000-000000000003",
            "asset_id": "00000000-0000-4000-8000-000000000001",
            "transcript_id": "00000000-0000-4000-8000-000000000002",
            "transcript_revision": 3,
            "duration_ms": 5000,
            "turns": [
                {"turn_id": "00000000-0000-4000-8000-000000000006", "start_ms": 0, "end_ms": 2500, "speaker_id": "00000000-0000-4000-8000-000000000004", "speaker_state": "assigned", "confidence": 0.9, "source_segment_ids": ["00000000-0000-4000-8000-000000000008"], "overlap_group_id": "00000000-0000-4000-8000-000000000010"},
                {"turn_id": "00000000-0000-4000-8000-000000000007", "start_ms": 1500, "end_ms": 3500, "speaker_id": "00000000-0000-4000-8000-000000000005", "speaker_state": "assigned", "confidence": 0.8, "source_segment_ids": ["00000000-0000-4000-8000-000000000009"], "overlap_group_id": "00000000-0000-4000-8000-000000000010"},
            ],
            "provenance": {"algorithm": "synthetic-fixture", "algorithm_version": "1", "source_audio_sha256": "a" * 64, "source_transcript_revision": 3},
            "created_at": "2026-12-25T12:00:00Z",
        }
        self.conversation_timeline_validator.validate(timeline)
        timeline["turns"][1]["speaker_state"] = "unknown"
        self.assertFalse(self.conversation_timeline_validator.is_valid(timeline))


    def test_streaming_models_serialize_to_their_public_contracts(self) -> None:
        stream_session = StreamingSession(
            session_id="00000000-0000-4000-8000-000000000001",
            created_at_ms=1000,
            expires_at_ms=10000,
        )
        self.streaming_session_validator.validate(stream_session.to_dict())
        envelope = ChunkEnvelope(
            session_id=stream_session.session_id,
            chunk_id="00000000-0000-4000-8000-000000000002",
            sequence=0,
            start_ms=0,
            duration_ms=100,
            byte_length=3200,
            payload_sha256="a" * 64,
        )
        self.streaming_chunk_validator.validate(envelope.to_dict())
        stream_session.accept_chunk(envelope, now_ms=1001)
        partial = stream_session.partial_hypothesis(text="hello", source_sequence=0, now_ms=1002)
        terminal = stream_session.cancel(now_ms=1003)
        self.streaming_event_validator.validate(partial.to_dict())
        self.streaming_event_validator.validate(terminal.to_dict())

    def test_streaming_contracts_are_versioned_and_enforce_bounds(self) -> None:
        self.assertEqual(self.streaming_session_schema["$id"], "urn:voxpipe:schema:streaming-session:1.0.0")
        self.assertEqual(self.streaming_chunk_schema["$id"], "urn:voxpipe:schema:streaming-chunk:1.0.0")
        self.assertEqual(self.streaming_session_schema["properties"]["protocol_version"]["const"], "1.0.0")
        self.assertEqual(self.streaming_chunk_schema["properties"]["protocol_version"]["const"], "1.0.0")
        invalid_chunk = dict(self.streaming_chunk_example)
        invalid_chunk["duration_ms"] = 1001
        self.assertFalse(self.streaming_chunk_validator.is_valid(invalid_chunk))
        invalid_chunk = dict(self.streaming_chunk_example)
        invalid_chunk["byte_length"] = 1_048_577
        self.assertFalse(self.streaming_chunk_validator.is_valid(invalid_chunk))
        invalid_session = dict(self.streaming_session_example)
        invalid_session["limits"] = dict(invalid_session["limits"])
        invalid_session["limits"]["max_concurrent_sessions"] = 101
        self.assertFalse(self.streaming_session_validator.is_valid(invalid_session))
        invalid_session = dict(self.streaming_session_example)
        invalid_session["limits"] = dict(invalid_session["limits"])
        invalid_session["limits"]["max_chunks_per_session"] = 36001
        self.assertFalse(self.streaming_session_validator.is_valid(invalid_session))
        invalid_session = dict(self.streaming_session_example)
        invalid_session["limits"] = dict(invalid_session["limits"])
        invalid_session["limits"]["max_events_per_session"] = 100001
        self.assertFalse(self.streaming_session_validator.is_valid(invalid_session))
        legacy_session = dict(self.streaming_session_example)
        legacy_session["limits"] = dict(legacy_session["limits"])
        legacy_session["limits"].pop("max_concurrent_sessions")
        legacy_session["limits"].pop("max_chunks_per_session")
        legacy_session["limits"].pop("max_events_per_session")
        self.assertTrue(self.streaming_session_validator.is_valid(legacy_session))
        invalid_session = dict(self.streaming_session_example)
        invalid_session["tenant_id"] = "00000000-0000-4000-8000-000000000099"
        self.assertFalse(self.streaming_session_validator.is_valid(invalid_session))

    def test_webhook_delivery_event_is_versioned_without_mutating_v1(self) -> None:
        self.assertNotIn("delivery_id", self.webhook_event_v1_schema["properties"])
        self.assertIn("delivery_id", self.webhook_event_v1_1_schema["required"])
        self.assertFalse(self.webhook_event_v1_validator.is_valid(self.webhook_event_v1_1_example))
        invalid_v1_1 = dict(self.webhook_event_v1_1_example)
        invalid_v1_1.pop("delivery_id")
        self.assertFalse(self.webhook_event_v1_1_validator.is_valid(invalid_v1_1))

    def test_transcript_rejects_unknown_fields_and_invalid_confidence(self) -> None:
        transcript = dict(self.transcript_example)
        transcript["provider_raw_response"] = {"secret": "must-not-be-public"}
        self.assertFalse(self.transcript_validator.is_valid(transcript))
        transcript = dict(self.transcript_example)
        transcript["segments"] = [dict(self.transcript_example["segments"][0], confidence=1.5)]
        self.assertFalse(self.transcript_validator.is_valid(transcript))

    def test_asset_rejects_invalid_checksum(self) -> None:
        asset = dict(self.asset_example)
        asset["integrity"] = {"algorithm": "sha256", "digest": "not-a-sha256"}
        self.assertFalse(self.asset_validator.is_valid(asset))

    def test_asset_rejects_unknown_fields(self) -> None:
        asset = dict(self.asset_example)
        asset["public_download_url"] = "https://example.invalid/audio.wav"
        self.assertFalse(self.asset_validator.is_valid(asset))

    def test_asset_requires_tenant_scope(self) -> None:
        asset = dict(self.asset_example)
        asset.pop("tenant_id")
        self.assertFalse(self.asset_validator.is_valid(asset))

    def test_session_completed_requires_asset_reference(self) -> None:
        session = dict(self.session_example)
        session.pop("asset_id")
        self.assertFalse(self.session_validator.is_valid(session))

    def test_failed_session_requires_failure_details(self) -> None:
        session = dict(self.session_example)
        session["state"] = "failed"
        session.pop("failure", None)
        self.assertFalse(self.session_validator.is_valid(session))

    def test_rejects_invalid_uuid_and_datetime(self) -> None:
        asset = dict(self.asset_example)
        asset["asset_id"] = "not-a-uuid"
        asset["created_at"] = "yesterday"
        self.assertFalse(self.asset_validator.is_valid(asset))


if __name__ == "__main__":
    unittest.main()
