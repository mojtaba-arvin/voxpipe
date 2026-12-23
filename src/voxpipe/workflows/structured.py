"""Durable structured extraction handler over immutable tenant transcript revisions."""
from __future__ import annotations

import threading
from typing import Any
from uuid import UUID, NAMESPACE_URL, uuid5

from voxpipe.structuring.llm import LLMAdapterError, OpenAICompatibleStructuredAdapter
from voxpipe.structuring.postgres import (
    PostgresStructuredIntelligenceRepository,
    StructuredExtractionConflict,
    StructuredExtractionSourceNotFound,
)
from voxpipe.structuring.service import StructuredExtractionRequest, StructuredExtractionService
from voxpipe.structuring.contracts import StructuredIntelligenceValidationError, TranscriptWordEvidence
from voxpipe.workflows.postgres import WorkflowLeaseLost
from voxpipe.workflows.runner import WorkflowHandlerError, WorkflowStepContext


class _ExtractionHeartbeat:
    def __init__(self, callback, interval: float) -> None:
        self._callback, self._interval = callback, interval
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = threading.Thread(target=self._run, name="voxpipe-extraction-heartbeat", daemon=True)

    def start(self) -> None:
        try:
            self._callback()
        except Exception:
            raise WorkflowLeaseLost("structured extraction lease could not be confirmed") from None
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._callback()
            except Exception:
                self._lost.set()
                return

    def ensure_owned(self) -> None:
        if self._lost.is_set():
            raise WorkflowLeaseLost("structured extraction lease was lost")

    def close(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=max(1.0, self._interval * 2))
        if self._thread.is_alive():
            self._lost.set()
        self.ensure_owned()


class PostgresTranscriptSource:
    """Load one exact transcript revision under forced tenant RLS."""

    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("PostgreSQL DSN is required")
        self._dsn = dsn

    def load(self, tenant_id: str, asset_id: str, transcript_id: str, revision: int) -> StructuredExtractionRequest:
        tenant, asset, transcript = (str(UUID(value)) for value in (tenant_id, asset_id, transcript_id))
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(self._dsn, row_factory=dict_row) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s, true)", (tenant,))
            source = connection.execute(
                """SELECT asset_id,language FROM transcripts
                   WHERE tenant_id=%s AND asset_id=%s AND transcript_id=%s AND revision=%s""",
                (tenant, asset, transcript, revision),
            ).fetchone()
            if source is None:
                raise StructuredExtractionSourceNotFound("source transcript revision is unavailable")
            rows = connection.execute(
                """SELECT segment_id,text FROM transcript_segments
                   WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
                   ORDER BY start_ms,segment_id""",
                (tenant, transcript, revision),
            ).fetchall()
            word_rows = connection.execute(
                """SELECT segment_id,word_index,start_ms,end_ms,text FROM transcript_words
                   WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
                   ORDER BY segment_id,word_index""",
                (tenant, transcript, revision),
            ).fetchall()

        segments = {str(row["segment_id"]): row["text"] for row in rows}
        words: dict[str, list[TranscriptWordEvidence]] = {}
        for row in word_rows:
            words.setdefault(str(row["segment_id"]), []).append(
                TranscriptWordEvidence(row["word_index"], row["start_ms"], row["end_ms"], row["text"])
            )
        return StructuredExtractionRequest(
            document_id=asset,
            asset_id=asset,
            transcript_id=transcript,
            transcript_revision=revision,
            language=source["language"],
            transcript_segments=segments,
            transcript_words={key: tuple(value) for key, value in words.items()},
        )


class StructuredExtractionWorkflowHandler:
    _ALLOWED_INPUTS = {"asset_id", "transcript_id", "revision", "idempotency_key"}

    def __init__(self, *, source: PostgresTranscriptSource,
                 service: StructuredExtractionService,
                 repository: PostgresStructuredIntelligenceRepository) -> None:
        self._source, self._service, self._repository = source, service, repository

    @classmethod
    def from_environment(cls, dsn: str, env: dict[str, str]) -> "StructuredExtractionWorkflowHandler":
        endpoint = env.get("VOXPIPE_STRUCTURED_LLM_ENDPOINT", "").strip()
        model = env.get("VOXPIPE_STRUCTURED_LLM_MODEL", "").strip()
        model_version = env.get("VOXPIPE_STRUCTURED_LLM_MODEL_VERSION", "").strip()
        if not endpoint or not model or not model_version:
            raise ValueError("structured extraction requires endpoint, model and immutable model version")
        trusted_hosts = tuple(
            item.strip().lower() for item in env.get("VOXPIPE_STRUCTURED_LLM_TRUSTED_HTTP_HOSTS", "").split(",")
            if item.strip()
        )
        adapter = OpenAICompatibleStructuredAdapter(
            endpoint=endpoint,
            model=model,
            api_key=env.get("VOXPIPE_STRUCTURED_LLM_API_KEY") or "",
            model_version=model_version,
            prompt_version=env.get("VOXPIPE_STRUCTURED_LLM_PROMPT_VERSION", "structured-fa-v17"),
            timeout_seconds=float(env.get("VOXPIPE_STRUCTURED_LLM_TIMEOUT_SECONDS", "120")),
            trusted_http_hosts=trusted_hosts,
        )
        return cls(
            source=PostgresTranscriptSource(dsn),
            service=StructuredExtractionService(adapter),
            repository=PostgresStructuredIntelligenceRepository(dsn),
        )

    def __call__(self, context: WorkflowStepContext) -> dict[str, Any]:
        refs = context.input_refs
        if not isinstance(refs, dict) or set(refs) != self._ALLOWED_INPUTS:
            raise WorkflowHandlerError("STRUCTURED_INPUT_INVALID", retryable=False)
        try:
            tenant_id = str(UUID(context.tenant_id))
            asset_id = str(UUID(refs["asset_id"]))
            transcript_id = str(UUID(refs["transcript_id"]))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise WorkflowHandlerError("STRUCTURED_INPUT_INVALID", retryable=False) from None
        revision = refs["revision"]
        idempotency_key = refs["idempotency_key"]
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise WorkflowHandlerError("STRUCTURED_INPUT_INVALID", retryable=False)
        expected_key = f"structured-extraction:{transcript_id}:{revision}"
        expected_workflow_id = str(uuid5(NAMESPACE_URL, tenant_id + ":" + expected_key))
        if (idempotency_key != expected_key or context.workflow_id != expected_workflow_id):
            raise WorkflowHandlerError("STRUCTURED_INPUT_INVALID", retryable=False)

        heartbeat = _ExtractionHeartbeat(context.heartbeat, min(15.0, context.lease_seconds / 3))
        heartbeat.start()
        try:
            try:
                # A previous attempt may have persisted the immutable result but
                # lost its lease before the journal step was acknowledged. Reuse
                # it before calling the provider again.
                extraction_id = str(uuid5(NAMESPACE_URL, tenant_id + ":" + idempotency_key))
                existing = self._repository.get(tenant_id, extraction_id)
                if existing is not None:
                    payload = existing.get("result")
                    if (not isinstance(payload, dict)
                            or payload.get("asset_id") != asset_id
                            or payload.get("transcript_id") != transcript_id
                            or payload.get("transcript_revision") != revision):
                        raise WorkflowHandlerError("STRUCTURED_IDEMPOTENCY_CONFLICT", retryable=False)
                    return self._result_refs(existing, transcript_id, revision)
                request = self._source.load(tenant_id, asset_id, transcript_id, revision)
                heartbeat.ensure_owned()
                result = self._service.extract(request)
                heartbeat.ensure_owned()
                persisted = self._repository.create_or_get(
                    tenant_id, idempotency_key, result,
                )
            except StructuredExtractionSourceNotFound:
                raise WorkflowHandlerError("STRUCTURED_SOURCE_NOT_FOUND", retryable=False) from None
            except StructuredIntelligenceValidationError:
                raise WorkflowHandlerError("STRUCTURED_EVIDENCE_INVALID", retryable=False) from None
            except StructuredExtractionConflict:
                raise WorkflowHandlerError("STRUCTURED_IDEMPOTENCY_CONFLICT", retryable=False) from None
            except LLMAdapterError:
                raise WorkflowHandlerError("STRUCTURED_PROVIDER_FAILED", retryable=True, retry_delay_seconds=min(300, 2 ** min(context.attempt, 8))) from None
            except WorkflowHandlerError:
                raise
            except WorkflowLeaseLost:
                raise
            except (ValueError, TypeError, KeyError):
                raise WorkflowHandlerError("STRUCTURED_INPUT_INVALID", retryable=False) from None
            except Exception:
                raise WorkflowHandlerError("STRUCTURED_PERSISTENCE_FAILED", retryable=True, retry_delay_seconds=min(300, 2 ** min(context.attempt, 8))) from None
            heartbeat.ensure_owned()
            return self._result_refs(persisted, transcript_id, revision)
        finally:
            heartbeat.close()

    @staticmethod
    def _result_refs(persisted: dict[str, Any], transcript_id: str, revision: int) -> dict[str, Any]:
        payload = persisted.get("result")
        if not isinstance(payload, dict):
            raise WorkflowHandlerError("STRUCTURED_RESULT_INVALID", retryable=False)
        counts = {
            name: len(payload.get(name, []))
            for name in ("entities", "events", "topics", "relations", "action_items")
        }
        return {
            "extraction_id": persisted["extraction_id"],
            "transcript_id": transcript_id,
            "revision": revision,
            "claim_counts": counts,
        }
