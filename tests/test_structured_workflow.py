from __future__ import annotations

import unittest
from unittest.mock import Mock

from voxpipe.workflows.runner import WorkflowHandlerError, WorkflowStepContext
from voxpipe.workflows.structured import StructuredExtractionWorkflowHandler

TENANT = "11111111-1111-4111-8111-111111111111"
ASSET = "22222222-2222-4222-8222-222222222222"
TRANSCRIPT = "33333333-3333-4333-8333-333333333333"
WORKFLOW = "d37ba0dd-97ab-5c2a-b89e-a20c81132f0e"
STEP = "55555555-5555-4555-8555-555555555555"
KEY = "structured-extraction:" + TRANSCRIPT + ":1"


class StructuredWorkflowTests(unittest.TestCase):
    def _context(self, refs=None):
        return WorkflowStepContext(
            tenant_id=TENANT, workflow_id=WORKFLOW, step_id=STEP,
            step_name="structured.extract", attempt=1,
            input_refs=refs or {
                "asset_id": ASSET, "transcript_id": TRANSCRIPT,
                "revision": 1, "idempotency_key": KEY,
            },
            heartbeat=lambda: {"lease": "owned"}, lease_seconds=9,
        )

    def test_handler_loads_exact_revision_persists_and_returns_safe_refs(self):
        source = Mock()
        source.load.return_value = object()
        service = Mock()
        service.extract.return_value = object()
        repository = Mock()
        repository.get.return_value = None
        repository.create_or_get.return_value = {
            "extraction_id": WORKFLOW,
            "result": {
                "entities": [{"claim_id": "1"}], "events": [],
                "topics": [{"claim_id": "2"}], "relations": [],
                "action_items": [],
            },
        }
        handler = StructuredExtractionWorkflowHandler(
            source=source, service=service, repository=repository,
        )
        result = handler(self._context())
        source.load.assert_called_once_with(TENANT, ASSET, TRANSCRIPT, 1)
        service.extract.assert_called_once()
        repository.create_or_get.assert_called_once_with(TENANT, KEY, service.extract.return_value)
        self.assertEqual(result, {
            "extraction_id": WORKFLOW, "transcript_id": TRANSCRIPT,
            "revision": 1, "claim_counts": {
                "entities": 1, "events": 0, "topics": 1,
                "relations": 0, "action_items": 0,
            },
        })
        self.assertNotIn("transcript_text", result)


    def test_handler_reuses_persisted_result_without_duplicate_provider_call(self):
        source = Mock()
        service = Mock()
        repository = Mock()
        repository.get.return_value = {
            "extraction_id": WORKFLOW,
            "result": {
                "asset_id": ASSET, "transcript_id": TRANSCRIPT, "transcript_revision": 1,
                "entities": [], "events": [], "topics": [], "relations": [], "action_items": [],
            },
        }
        handler = StructuredExtractionWorkflowHandler(
            source=source, service=service, repository=repository,
        )
        result = handler(self._context())
        source.load.assert_not_called()
        service.extract.assert_not_called()
        repository.create_or_get.assert_not_called()
        self.assertEqual(result["extraction_id"], WORKFLOW)


    def test_handler_rejects_reused_key_for_a_different_source(self):
        repository = Mock()
        repository.get.return_value = {
            "extraction_id": WORKFLOW,
            "result": {
                "asset_id": ASSET, "transcript_id": TRANSCRIPT,
                "transcript_revision": 9,
                "entities": [], "events": [], "topics": [], "relations": [], "action_items": [],
            },
        }
        handler = StructuredExtractionWorkflowHandler(
            source=Mock(), service=Mock(), repository=repository,
        )
        with self.assertRaises(WorkflowHandlerError) as raised:
            handler(self._context())
        self.assertEqual(raised.exception.code, "STRUCTURED_IDEMPOTENCY_CONFLICT")
        self.assertFalse(raised.exception.retryable)

    def test_handler_rejects_untrusted_or_unexpected_step_references(self):
        handler = StructuredExtractionWorkflowHandler(
            source=Mock(), service=Mock(), repository=Mock(),
        )
        with self.assertRaises(WorkflowHandlerError) as raised:
            handler(self._context({"asset_id": ASSET, "transcript": "untrusted text"}))
        self.assertEqual(raised.exception.code, "STRUCTURED_INPUT_INVALID")


if __name__ == "__main__":
    unittest.main()
