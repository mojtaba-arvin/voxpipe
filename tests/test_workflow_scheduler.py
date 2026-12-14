from __future__ import annotations

import unittest
from uuid import uuid4

from voxpipe.workflows.scheduler import SpeechWorkflowScheduler


class FakeAssetRepository:
    def __init__(self, assets):
        self.assets = assets
        self.scheduled_keys = set()

    def list_assets_missing_speech_workflow(self, tenant_id: str, *, limit: int = 100):
        return [
            asset for asset in self.assets
            if asset["tenant_id"] == tenant_id
            and f"speech-transcription:v1:{asset['asset_id']}" not in self.scheduled_keys
        ][:limit]


class FakeWorkflowRepository:
    def __init__(self, asset_repository):
        self.asset_repository = asset_repository
        self.workflows = {}

    def create_workflow(self, **kwargs):
        key = (kwargs["tenant_id"], kwargs["idempotency_key"])
        existing = self.workflows.get(key)
        if existing is not None and existing != kwargs:
            raise AssertionError("idempotent workflow payload changed")
        self.workflows[key] = kwargs
        self.asset_repository.scheduled_keys.add(kwargs["idempotency_key"])
        return kwargs


class SpeechWorkflowSchedulerTests(unittest.TestCase):
    def asset(self, tenant_id: str):
        return {
            "asset_id": str(uuid4()),
            "tenant_id": tenant_id,
            "state": "accepted",
            "source": {"kind": "file_upload"},
            "media": {"mime_type": "audio/wav"},
        }

    def test_schedules_once_with_deterministic_references(self):
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        assets = FakeAssetRepository([asset])
        workflows = FakeWorkflowRepository(assets)
        scheduler = SpeechWorkflowScheduler(assets, workflows, max_attempts=4)

        self.assertEqual(scheduler.schedule_tenant(tenant_id), 1)
        self.assertEqual(scheduler.schedule_tenant(tenant_id), 0)
        self.assertEqual(len(workflows.workflows), 1)
        workflow = next(iter(workflows.workflows.values()))
        self.assertEqual(workflow["workflow_type"], "speech-transcription")
        self.assertEqual(workflow["workflow_version"], "1.0.0")
        self.assertEqual(workflow["idempotency_key"], f"speech-transcription:v1:{asset['asset_id']}")
        step = workflow["steps"][0]
        self.assertEqual(step.name, "speech.transcribe")
        self.assertEqual(step.max_attempts, 4)
        self.assertEqual(step.input_refs["asset_id"], asset["asset_id"])
        self.assertEqual(step.input_refs["revision"], 1)
        self.assertTrue(step.input_refs["word_timestamps"])
        self.assertFalse(step.input_refs["diarization"])
        self.assertNotIn("tenant_id", step.input_refs)

    def test_rejects_cross_tenant_and_non_audio_assets(self):
        tenant_id = str(uuid4())
        other_tenant = str(uuid4())
        invalid_assets = [
            {**self.asset(other_tenant)},
            {**self.asset(tenant_id), "media": {"mime_type": "application/pdf"}},
        ]
        for asset in invalid_assets:
            assets = FakeAssetRepository([asset])
            scheduler = SpeechWorkflowScheduler(assets, FakeWorkflowRepository(assets))
            with self.assertRaises(ValueError):
                scheduler.schedule_tenant(tenant_id)

    def test_rejects_invalid_tenant_and_attempt_bounds(self):
        assets = FakeAssetRepository([])
        workflows = FakeWorkflowRepository(assets)
        with self.assertRaises(ValueError):
            SpeechWorkflowScheduler(assets, workflows, max_attempts=0)
        with self.assertRaises(ValueError):
            SpeechWorkflowScheduler(assets, workflows).schedule_tenant("not-a-uuid")


if __name__ == "__main__":
    unittest.main()
