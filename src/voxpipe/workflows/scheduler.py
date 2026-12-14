"""Idempotently schedule local speech workflows for completed consumer ingestions."""
from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from voxpipe.workflows.postgres import WorkflowStepSpec


class SpeechWorkflowScheduler:
    """Discover accepted file-upload assets and create one durable transcription workflow."""

    def __init__(
        self,
        asset_repository: Any,
        workflow_repository: Any,
        *,
        max_attempts: int = 3,
    ) -> None:
        if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= 20:
            raise ValueError("max_attempts must be between 1 and 20")
        self._asset_repository = asset_repository
        self._workflow_repository = workflow_repository
        self._max_attempts = max_attempts

    def schedule_tenant(self, tenant_id: str, *, limit: int = 100) -> int:
        try:
            tenant = str(UUID(tenant_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("tenant_id must be a UUID") from None
        assets = self._asset_repository.list_assets_missing_speech_workflow(
            tenant, limit=limit,
        )
        scheduled = 0
        for asset in assets:
            if not isinstance(asset, dict) or asset.get("tenant_id") != tenant:
                raise ValueError("asset repository returned an asset outside the scheduled tenant")
            if asset.get("state") != "accepted":
                raise ValueError("asset repository returned a non-accepted asset")
            source = asset.get("source")
            media = asset.get("media")
            if not isinstance(source, dict) or source.get("kind") != "file_upload":
                raise ValueError("asset repository returned a non-upload source")
            if not isinstance(media, dict) or not str(media.get("mime_type", "")).startswith("audio/"):
                raise ValueError("asset repository returned a non-audio asset")
            try:
                asset_id = str(UUID(asset["asset_id"]))
            except (KeyError, ValueError, TypeError, AttributeError):
                raise ValueError("asset repository returned an invalid asset UUID") from None

            workflow_id = uuid5(
                NAMESPACE_URL, f"voxpipe:speech-transcription:v1:{tenant}:{asset_id}",
            )
            step_id = uuid5(NAMESPACE_URL, f"{workflow_id}:speech.transcribe")
            transcript_id = uuid5(NAMESPACE_URL, f"{workflow_id}:transcript")
            self._workflow_repository.create_workflow(
                workflow_id=str(workflow_id),
                tenant_id=tenant,
                workflow_type="speech-transcription",
                workflow_version="1.0.0",
                idempotency_key=f"speech-transcription:v1:{asset_id}",
                asset_id=asset_id,
                steps=[WorkflowStepSpec(
                    step_id=str(step_id),
                    name="speech.transcribe",
                    input_refs={
                        "asset_id": asset_id,
                        "transcript_id": str(transcript_id),
                        "revision": 1,
                        "word_timestamps": True,
                        "diarization": False,
                    },
                    max_attempts=self._max_attempts,
                )],
            )
            scheduled += 1
        return scheduled
