"""Environment-driven composition for a supervised local speech workflow worker."""
from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import dataclass
from voxpipe.speech.model_cache import verify_local_model_directory
from threading import Thread
from typing import Mapping
from uuid import UUID, uuid4

from voxpipe.ingestion.postgres import PostgresIngestionRepository
from voxpipe.speech.faster_whisper import FasterWhisperAdapter
from voxpipe.speech.runtime import build_speech_resilience_runtime
from voxpipe.storage.factory import build_object_store
from voxpipe.workflows.postgres import PostgresWorkflowRepository
from voxpipe.workflows.runner import PostgresWorkflowWorker, WorkflowHandlerRegistry
from voxpipe.workflows.scheduler import SpeechWorkflowScheduler
from voxpipe.workflows.speech import SpeechTranscriptionWorkflowHandler
from voxpipe.workflows.structured import StructuredExtractionWorkflowHandler


@dataclass(frozen=True, slots=True)
class WorkflowWorkerRuntime:
    worker: PostgresWorkflowWorker
    scheduler: SpeechWorkflowScheduler
    tenant_id: str
    poll_interval_seconds: float
    scheduler_interval_seconds: float
    health_file: str

    def _write_health_heartbeat(self) -> None:
        if not self.health_file:
            return
        temporary = self.health_file + ".tmp"
        with open(temporary, "w", encoding="utf-8") as stream:
            stream.write(f"{time.time():.6f}\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.health_file)

    def run_forever(self, stop_event) -> None:
        logger = logging.getLogger("voxpipe.workflow.scheduler")

        def schedule_forever() -> None:
            while not stop_event.is_set():
                try:
                    scheduled = self.scheduler.schedule_tenant(self.tenant_id)
                    self._write_health_heartbeat()
                    if scheduled:
                        logger.info(
                            "speech workflows scheduled tenant=%s count=%s",
                            self.tenant_id, scheduled,
                        )
                except Exception:
                    logger.exception(
                        "speech workflow scheduling pass failed tenant=%s",
                        self.tenant_id,
                    )
                stop_event.wait(self.scheduler_interval_seconds)

        scheduler_thread = Thread(
            target=schedule_forever,
            name="voxpipe-speech-workflow-scheduler",
            daemon=True,
        )
        scheduler_thread.start()
        try:
            self.worker.run_forever(
                self.tenant_id, stop_event,
                poll_interval_seconds=self.poll_interval_seconds,
            )
        finally:
            stop_event.set()
            scheduler_thread.join(timeout=self.scheduler_interval_seconds + 1.0)


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise ValueError(f"{key} is required")
    return value


def _integer(env: Mapping[str, str], key: str, default: int, minimum: int, maximum: int) -> int:
    raw = env.get(key, str(default)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}")
    return value


def _positive_float(env: Mapping[str, str], key: str, default: float, maximum: float) -> float:
    raw = env.get(key, str(default)).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None
    if not math.isfinite(value) or not 0 < value <= maximum:
        raise ValueError(f"{key} must be greater than zero and at most {maximum}")
    return value


def build_local_speech_worker(env: Mapping[str, str] | None = None) -> WorkflowWorkerRuntime:
    """Build only the allowlisted local speech handler; never enable hosted STT."""
    settings = os.environ if env is None else env
    dsn = _required(settings, "VOXPIPE_WORKFLOW_DATABASE_DSN")
    tenant_id = _required(settings, "VOXPIPE_WORKFLOW_TENANT_ID")
    try:
        tenant_id = str(UUID(tenant_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("VOXPIPE_WORKFLOW_TENANT_ID must be a UUID") from None

    worker_id = settings.get("VOXPIPE_WORKFLOW_WORKER_ID", "").strip() or str(uuid4())
    try:
        worker_id = str(UUID(worker_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("VOXPIPE_WORKFLOW_WORKER_ID must be a UUID") from None

    lease_seconds = _integer(settings, "VOXPIPE_WORKFLOW_LEASE_SECONDS", 60, 3, 3600)
    scan_limit = _integer(settings, "VOXPIPE_WORKFLOW_SCAN_LIMIT", 100, 1, 1000)
    poll_interval = _positive_float(settings, "VOXPIPE_WORKFLOW_POLL_INTERVAL_SECONDS", 1.0, 60.0)
    scheduler_interval = _positive_float(
        settings, "VOXPIPE_WORKFLOW_SCHEDULER_INTERVAL_SECONDS", 2.0, 300.0,
    )
    health_file = settings.get(
        "VOXPIPE_WORKFLOW_HEALTH_FILE", "/tmp/voxpipe-workflow-worker.health",
    ).strip()
    max_audio_bytes = _integer(
        settings, "VOXPIPE_WORKFLOW_MAX_AUDIO_BYTES", 512 * 1024 * 1024, 1, 2 * 1024 * 1024 * 1024,
    )

    max_active_workflows = _integer(
        settings, "VOXPIPE_WORKFLOW_MAX_ACTIVE_PER_TENANT", 1000, 1, 100000,
    )
    workflow_repository = PostgresWorkflowRepository(
        dsn, max_active_workflows_per_tenant=max_active_workflows,
    )
    asset_repository = PostgresIngestionRepository(dsn)
    object_store, _storage_provider = build_object_store(
        settings,
        local_root=settings.get("VOXPIPE_OBJECT_STORE_ROOT"),
        local_root_env="VOXPIPE_OBJECT_STORE_ROOT",
        max_object_size_bytes=max_audio_bytes,
    )
    model_name = settings.get("VOXPIPE_STT_MODEL_NAME", "small").strip() or "small"
    if os.path.isabs(model_name) and not verify_local_model_directory(model_name):
        raise ValueError("local STT model cache is incomplete or does not match the pinned file sizes")
    adapter = FasterWhisperAdapter(
        model_name=model_name,
        device=settings.get("VOXPIPE_STT_DEVICE", "cpu").strip() or "cpu",
        compute_type=settings.get("VOXPIPE_STT_COMPUTE_TYPE", "int8").strip() or "int8",
        download_root=settings.get("VOXPIPE_STT_MODEL_CACHE") or None,
        local_files_only=True,
        max_audio_bytes=max_audio_bytes,
    )
    resilience = build_speech_resilience_runtime(adapter, environ=settings)
    handler = SpeechTranscriptionWorkflowHandler(
        repository=asset_repository,
        object_store=object_store,
        adapter=resilience.speech_port,
        max_audio_bytes=max_audio_bytes,
    )
    handlers = {"speech.transcribe": handler}
    structured_settings = (
        settings.get("VOXPIPE_STRUCTURED_LLM_ENDPOINT", "").strip(),
        settings.get("VOXPIPE_STRUCTURED_LLM_MODEL", "").strip(),
        settings.get("VOXPIPE_STRUCTURED_LLM_MODEL_VERSION", "").strip(),
    )
    if any(structured_settings):
        if not all(structured_settings):
            raise ValueError("structured extraction endpoint, model and immutable model version must be configured together")
        handlers["structured.extract"] = StructuredExtractionWorkflowHandler.from_environment(dsn, dict(settings))
    registry = WorkflowHandlerRegistry(handlers)
    worker = PostgresWorkflowWorker(
        workflow_repository, registry, worker_id=worker_id,
        lease_seconds=lease_seconds, scan_limit=scan_limit,
    )
    scheduler = SpeechWorkflowScheduler(
        asset_repository, workflow_repository,
        max_attempts=_integer(settings, "VOXPIPE_WORKFLOW_STEP_MAX_ATTEMPTS", 3, 1, 20),
    )
    return WorkflowWorkerRuntime(
        worker, scheduler, tenant_id, poll_interval, scheduler_interval, health_file,
    )
