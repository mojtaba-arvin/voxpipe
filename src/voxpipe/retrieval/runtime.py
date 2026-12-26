"""Configured local hybrid retrieval and idempotent transcript indexing."""
from __future__ import annotations

import hashlib
import json
from threading import RLock

from voxpipe.ingestion.postgres import PostgresIngestionRepository
from voxpipe.retrieval import (
    HybridRetrievalService,
    LocalSentenceTransformerEmbeddingAdapter,
    PostgresSemanticSearchAdapter,
    EntityFilter,
    RetrievalFilters,
    SearchCandidate,
)


class RetrievalIndexNotReady(RuntimeError):
    """The tenant has no segment index for the configured embedding model version."""


class RetrievalNotConfigured(RuntimeError):
    """The optional semantic model is not configured for indexing operations."""


class LocalHybridRetrievalRuntime:
    def __init__(
        self, *, database_dsn: str, model_path: str | None = None, model: str | None = None,
        model_version: str | None = None, dimensions: int = 384,
        query_prefix: str = "", document_prefix: str = "",
    ) -> None:
        if dimensions != 384:
            raise ValueError("the transcript embedding index contract requires exactly 384 dimensions")
        if bool(model) != bool(model_version) or bool(model) != bool(model_path):
            raise ValueError("model, immutable model version and local model path must be configured together")
        self.semantic_enabled = bool(model)
        self.model = model or "postgresql-fts"
        self.model_version = model_version or "1.0.0"
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self._model_lock = RLock()
        self.repository = PostgresIngestionRepository(database_dsn)
        self.embeddings = None
        self.semantic = None
        if self.semantic_enabled:
            self.embeddings = LocalSentenceTransformerEmbeddingAdapter(
                model_path, model=model, model_version=model_version, dimensions=dimensions,
                device="cpu", query_prefix=query_prefix, document_prefix=document_prefix,
            )
            self.semantic = PostgresSemanticSearchAdapter(
                database_dsn, model=model, model_version=model_version,
            )
        self.hybrid = HybridRetrievalService(
            lexical=self.repository, embeddings=self.embeddings, semantic=self.semantic,
        )

    def index_transcript(
        self, tenant_id: str, transcript_id: str, revision: int | None = None,
    ) -> dict:
        if not self.semantic_enabled:
            raise RetrievalNotConfigured("semantic indexing requires an explicitly configured local model")
        transcript = self.repository.get_transcript_revision(tenant_id, transcript_id, revision)
        if transcript is None:
            raise LookupError("transcript revision was not found")
        selected_revision = int(transcript["revision"])
        asset_id = str(transcript["asset_id"])
        language = str(transcript["language"])
        segments = transcript.get("segments") or []
        if len(segments) > 5000:
            raise ValueError("transcript revision exceeds the 5000-segment indexing limit")
        config_sha256 = hashlib.sha256(json.dumps({
            "dimensions": 384,
            "normalization": "l2",
            "query_prefix": self.query_prefix,
            "document_prefix": self.document_prefix,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        generation = self.semantic.begin_generation(
            tenant_id, transcript_id, selected_revision, config_sha256=config_sha256,
        )
        generation_id = generation["generation_id"]
        if generation["state"] == "active":
            return {
                "transcript_id": transcript_id,
                "revision": selected_revision,
                "indexed_segments": generation["expected_segment_count"],
                "generation_id": generation_id,
                "model": self.model,
                "model_version": self.model_version,
            }

        indexed = 0
        try:
            if generation["state"] == "building":
                with self._model_lock:
                    for offset in range(0, len(segments), 64):
                        batch = segments[offset:offset + 64]
                        vectors = self.embeddings.embed_documents([segment["text"] for segment in batch])
                        if len(vectors) != len(batch):
                            raise RuntimeError("local embedding model returned an incomplete batch")
                        for segment, embedding in zip(batch, vectors):
                            candidate = SearchCandidate(
                                transcript_id=transcript_id,
                                revision=selected_revision,
                                asset_id=asset_id,
                                segment_id=str(segment["segment_id"]),
                                start_ms=int(segment["start_ms"]),
                                end_ms=int(segment["end_ms"]),
                                text=segment["text"],
                                language=language,
                                speaker_id=str(segment["speaker_id"]) if segment.get("speaker_id") else None,
                            )
                            self.semantic.store_embedding(tenant_id, generation_id, candidate, embedding)
                            indexed += 1
                self.semantic.validate_generation(tenant_id, generation_id)
            self.semantic.activate_generation(tenant_id, generation_id)
        except Exception:
            self.semantic.fail_generation(tenant_id, generation_id)
            raise
        return {
            "transcript_id": transcript_id,
            "revision": selected_revision,
            "indexed_segments": indexed or generation["expected_segment_count"],
            "generation_id": generation_id,
            "model": self.model,
            "model_version": self.model_version,
        }

    def search(self, tenant_id: str, request: dict) -> dict:
        raw_entity_filter = request.get("entity_filter")
        entity_filter = EntityFilter.from_mapping(raw_entity_filter) if raw_entity_filter is not None else None
        filters = RetrievalFilters(
            tenant_id=tenant_id,
            transcript_id=request.get("transcript_id"),
            asset_id=request.get("asset_id"),
            revision=request.get("revision"),
            language=request.get("language"),
            speaker_id=request.get("speaker_id"),
            start_ms=request.get("start_ms"),
            end_ms=request.get("end_ms"),
            entity_filter=entity_filter,
        )
        if self.semantic_enabled and not self.semantic.has_indexed_segments(tenant_id):
            raise RetrievalIndexNotReady("no transcript segments are indexed for the configured model version")
        with self._model_lock:
            hits = self.hybrid.search(
                request["query"], filters=filters, limit=request.get("limit", 20),
            )
        items = []
        for hit in hits:
            candidate = hit.candidate
            item = {
                "transcript_id": candidate.transcript_id,
                "revision": candidate.revision,
                "asset_id": candidate.asset_id,
                "segment_id": candidate.segment_id,
                "generation_id": candidate.generation_id,
                "start_ms": candidate.start_ms,
                "end_ms": candidate.end_ms,
                "text": candidate.text,
                "language": candidate.language,
                "speaker_id": candidate.speaker_id,
                "fused_score": hit.fused_score,
                "lexical_rank": hit.lexical_rank,
                "semantic_rank": hit.semantic_rank,
            }
            reference = candidate.evidence_reference
            if reference is not None:
                item["evidence_reference"] = reference
            items.append(item)
        return {
            "model": self.model,
            "model_version": self.model_version,
            "retrieval_mode": "hybrid" if self.semantic_enabled else "lexical",
            "generations": sorted({item["generation_id"] for item in items if item.get("generation_id")}),
            "items": items,
        }
