"""Tenant-isolated pgvector storage and immutable index-generation lifecycle."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import re
from uuid import UUID, uuid4

from voxpipe.retrieval.hybrid import SearchCandidate
from voxpipe.retrieval.ports import Embedding, RetrievalFilters
from voxpipe.retrieval.entity_filter import entity_filter_parameters, entity_filter_predicate


_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class PostgresSemanticSearchAdapter:
    """Search active immutable transcript generations under forced tenant RLS."""

    DIMENSIONS = 384
    SCHEMA_VERSION = "1.0.0"

    def __init__(self, dsn: str, *, model: str, model_version: str,
                 provider: str = "local-sentence-transformers") -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("PostgreSQL DSN is required")
        if not isinstance(model, str) or not model.strip() or len(model) > 128:
            raise ValueError("model must be a non-empty bounded string")
        if not isinstance(model_version, str) or not model_version.strip() or len(model_version) > 128:
            raise ValueError("model_version must be a non-empty bounded string")
        if not isinstance(provider, str) or not provider.strip() or len(provider) > 64:
            raise ValueError("provider must be a non-empty bounded string")
        self._dsn, self.model, self.model_version, self.provider = dsn, model, model_version, provider

    @contextmanager
    def _tenant_connection(self, tenant_id: str):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self._dsn, row_factory=dict_row) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s, true)", (tenant_id,))
            yield connection

    @staticmethod
    def _uuid(value: str, field: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, TypeError, AttributeError):
            raise ValueError(f"{field} must be a UUID") from None

    @classmethod
    def _vector_literal(cls, embedding: Embedding) -> str:
        if not isinstance(embedding, Embedding) or embedding.dimensions != cls.DIMENSIONS:
            raise ValueError(f"embedding must have exactly {cls.DIMENSIONS} dimensions")
        if not any(value != 0 for value in embedding.values):
            raise ValueError("cosine similarity does not accept a zero vector")
        return "[" + ",".join(format(float(value), ".9g") for value in embedding.values) + "]"

    @staticmethod
    def _snapshot(segments: list[dict]) -> str:
        manifest = "\n".join(
            ":".join((
                str(row["segment_id"]),
                str(int(row["start_ms"])),
                str(int(row["end_ms"])),
                str(row["speaker_id"]) if row.get("speaker_id") else "",
                hashlib.sha256(row["text"].encode("utf-8")).hexdigest(),
            ))
            for row in segments
        )
        return hashlib.sha256(manifest.encode("utf-8")).hexdigest()

    def _assert_profile(self, row: dict) -> None:
        if (row["embedding_provider"] != self.provider
                or row["embedding_model"] != self.model
                or row["embedding_version"] != self.model_version):
            raise ValueError("generation provider/model/version does not match this adapter")

    @staticmethod
    def _lock(connection, tenant_id: str, transcript_id: str) -> None:
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"voxpipe:retrieval-generation:{tenant_id}:{transcript_id}",),
        )

    def begin_generation(
        self, tenant_id: str, transcript_id: str, revision: int, *, config_sha256: str,
    ) -> dict:
        """Create or resume an isolated build for an exact immutable transcript revision."""
        tenant = self._uuid(tenant_id, "tenant_id")
        transcript = self._uuid(transcript_id, "transcript_id")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise ValueError("revision must be a positive integer")
        if not isinstance(config_sha256, str) or not _SHA256.fullmatch(config_sha256):
            raise ValueError("config_sha256 must be a lowercase SHA-256 digest")

        with self._tenant_connection(tenant) as connection:
            self._lock(connection, tenant, transcript)
            source = connection.execute(
                """SELECT segment_id, start_ms, end_ms, speaker_id, text
                   FROM transcript_segments
                   WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
                   ORDER BY segment_id""",
                (tenant, transcript, revision),
            ).fetchall()
            if not source:
                raise ValueError("cannot build an index generation for a transcript revision without segments")
            snapshot = self._snapshot(source)
            identity = hashlib.sha256(json.dumps({
                "tenant_id": tenant,
                "transcript_id": transcript,
                "revision": revision,
                "source_snapshot_sha256": snapshot,
                "embedding_provider": self.provider,
                "embedding_model": self.model,
                "embedding_version": self.model_version,
                "schema_version": self.SCHEMA_VERSION,
                "config_sha256": config_sha256,
            }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

            active = connection.execute(
                """SELECT generation_id FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND transcript_id=%s FOR UPDATE""",
                (tenant, transcript),
            ).fetchone()
            active_id = str(active["generation_id"]) if active else None
            existing = connection.execute(
                """SELECT generation_id, state, expected_segment_count, identity_sha256,
                          previous_generation_id
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
                     AND identity_sha256=%s AND state IN ('building','validated','active')
                   ORDER BY created_at DESC LIMIT 1""",
                (tenant, transcript, revision, identity),
            ).fetchone()
            if existing is not None:
                existing_id = str(existing["generation_id"])
                existing_previous = str(existing["previous_generation_id"]) if existing["previous_generation_id"] else None
                if ((existing["state"] == "active" and active_id == existing_id)
                        or (existing["state"] in {"building", "validated"} and existing_previous == active_id)):
                    return {
                        "generation_id": existing_id,
                        "state": existing["state"],
                        "expected_segment_count": existing["expected_segment_count"],
                        "identity_sha256": existing["identity_sha256"],
                        "reused": True,
                    }
            generation_id = str(uuid4())
            connection.execute(
                """INSERT INTO retrieval_index_generations
                       (tenant_id, generation_id, transcript_id, revision,
                        source_snapshot_sha256, identity_sha256, embedding_provider, embedding_model,
                        embedding_version, schema_version, config_sha256,
                        expected_segment_count, state, previous_generation_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'building',%s)""",
                (tenant, generation_id, transcript, revision, snapshot, identity,
                 self.provider, self.model, self.model_version, self.SCHEMA_VERSION, config_sha256,
                 len(source), str(active["generation_id"]) if active else None),
            )
        return {
            "generation_id": generation_id,
            "state": "building",
            "expected_segment_count": len(source),
            "identity_sha256": identity,
            "reused": False,
        }

    def store_embedding(
        self, tenant_id: str, generation_id: str,
        candidate: SearchCandidate, embedding: Embedding,
    ) -> None:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        if not isinstance(candidate, SearchCandidate):
            raise TypeError("candidate must be a SearchCandidate")
        if embedding.model != self.model or embedding.model_version != self.model_version:
            raise ValueError("embedding model/version does not match this index adapter")
        vector = self._vector_literal(embedding)
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT state, transcript_id, revision, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                raise LookupError("index generation was not found")
            if row["state"] != "building":
                raise ValueError("embeddings can only be written to a building generation")
            if (str(row["transcript_id"]) != candidate.transcript_id
                    or row["revision"] != candidate.revision
                    or row["embedding_provider"] != self.provider
                    or row["embedding_model"] != embedding.model
                    or row["embedding_version"] != embedding.model_version):
                raise ValueError("candidate or embedding does not match the generation identity")
            source = connection.execute(
                """SELECT s.text, s.start_ms, s.end_ms, s.speaker_id, t.asset_id
                   FROM transcript_segments AS s
                   JOIN transcripts AS t
                     ON t.tenant_id=s.tenant_id AND t.transcript_id=s.transcript_id AND t.revision=s.revision
                   WHERE s.tenant_id=%s AND s.transcript_id=%s AND s.revision=%s AND s.segment_id=%s""",
                (tenant, candidate.transcript_id, candidate.revision, candidate.segment_id),
            ).fetchone()
            if (source is None or str(source["asset_id"]) != candidate.asset_id
                    or source["text"] != candidate.text or source["start_ms"] != candidate.start_ms
                    or source["end_ms"] != candidate.end_ms
                    or (str(source["speaker_id"]) if source["speaker_id"] else None) != candidate.speaker_id):
                raise ValueError("candidate does not match the immutable tenant-scoped transcript segment")
            source_hash = hashlib.sha256(candidate.text.encode("utf-8")).hexdigest()
            connection.execute(
                """INSERT INTO retrieval_index_generation_segments
                       (tenant_id, generation_id, transcript_id, revision, segment_id, embedding, source_text_sha256)
                   VALUES (%s,%s,%s,%s,%s,%s::vector,%s)
                   ON CONFLICT (tenant_id, generation_id, transcript_id, revision, segment_id)
                   DO UPDATE SET embedding=EXCLUDED.embedding, source_text_sha256=EXCLUDED.source_text_sha256""",
                (tenant, generation, candidate.transcript_id, candidate.revision,
                 candidate.segment_id, vector, source_hash),
            )

    def _verify_generation(self, connection, tenant: str, generation: str) -> dict:
        row = connection.execute(
            """SELECT transcript_id, revision, source_snapshot_sha256, expected_segment_count,
                      state, embedding_provider, embedding_model, embedding_version
               FROM retrieval_index_generations
               WHERE tenant_id=%s AND generation_id=%s""",
            (tenant, generation),
        ).fetchone()
        if row is None:
            raise LookupError("index generation was not found")
        source = connection.execute(
            """SELECT segment_id, start_ms, end_ms, speaker_id, text
               FROM transcript_segments
               WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
               ORDER BY segment_id""",
            (tenant, str(row["transcript_id"]), row["revision"]),
        ).fetchall()
        if not source or len(source) != row["expected_segment_count"]:
            raise ValueError("source transcript snapshot no longer matches the generation")
        if self._snapshot(source) != row["source_snapshot_sha256"]:
            raise ValueError("source transcript snapshot changed while the generation was being built")
        counts = connection.execute(
            """SELECT count(*) AS stored,
                      count(*) FILTER (WHERE e.source_text_sha256 <>
                          encode(digest(s.text, 'sha256'), 'hex')) AS mismatched
               FROM retrieval_index_generation_segments AS e
               JOIN transcript_segments AS s
                 ON s.tenant_id=e.tenant_id AND s.transcript_id=e.transcript_id
                AND s.revision=e.revision AND s.segment_id=e.segment_id
               WHERE e.tenant_id=%s AND e.generation_id=%s""",
            (tenant, generation),
        ).fetchone()
        missing = connection.execute(
            """SELECT count(*) AS missing
               FROM transcript_segments AS s
               LEFT JOIN retrieval_index_generation_segments AS e
                 ON e.tenant_id=s.tenant_id AND e.transcript_id=s.transcript_id
                AND e.revision=s.revision AND e.segment_id=s.segment_id
                AND e.generation_id=%s
               WHERE s.tenant_id=%s AND s.transcript_id=%s AND s.revision=%s
                 AND e.segment_id IS NULL""",
            (generation, tenant, str(row["transcript_id"]), row["revision"]),
        ).fetchone()["missing"]
        if counts["stored"] != row["expected_segment_count"] or counts["mismatched"] or missing:
            raise ValueError("generation vector set is incomplete or has stale source-text bindings")
        return row

    def validate_generation(self, tenant_id: str, generation_id: str) -> dict:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT transcript_id, revision, state, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                raise LookupError("index generation was not found")
            self._assert_profile(row)
            if row["state"] not in {"building", "validated", "active", "retired"}:
                raise ValueError(f"generation in state {row['state']} cannot be validated")
            try:
                verified = self._verify_generation(connection, tenant, generation)
            except ValueError as exc:
                if "snapshot" in str(exc) or row["state"] in {"validated", "active", "retired"}:
                    connection.execute(
                        """UPDATE retrieval_index_generations
                           SET state='invalidated', retired_at=coalesce(retired_at, now()), updated_at=now()
                           WHERE tenant_id=%s AND generation_id=%s""",
                        (tenant, generation),
                    )
                    connection.execute(
                        """DELETE FROM retrieval_index_active_generations
                           WHERE tenant_id=%s AND generation_id=%s""",
                        (tenant, generation),
                    )
                    connection.execute(
                        """DELETE FROM retrieval_index_generation_segments
                           WHERE tenant_id=%s AND generation_id=%s""",
                        (tenant, generation),
                    )
                raise
            next_state = "validated" if row["state"] == "building" else row["state"]
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state=%s, validated_at=coalesce(validated_at, now()), updated_at=now(),
                       resource_metadata=%s::jsonb, quality_metadata=%s::jsonb
                   WHERE tenant_id=%s AND generation_id=%s""",
                (next_state,
                 json.dumps({
                    "vector_dimension": self.DIMENSIONS,
                    "segment_count": verified["expected_segment_count"],
                    "embedding_provider": verified["embedding_provider"],
                    "embedding_model": verified["embedding_model"],
                    "embedding_version": verified["embedding_version"],
                 }, sort_keys=True),
                 json.dumps({
                    "source_snapshot_verified": True,
                    "source_text_hash_mismatches": 0,
                    "vector_coverage": 1.0,
                    "quality_scope": "technical_conformance_only",
                    "schema_version": self.SCHEMA_VERSION,
                 }, sort_keys=True), tenant, generation),
            )
            return {
                "generation_id": generation,
                "state": "validated" if row["state"] == "building" else row["state"],
                "segment_count": verified["expected_segment_count"],
                "source_snapshot_sha256": verified["source_snapshot_sha256"],
            }

    def activate_generation(self, tenant_id: str, generation_id: str) -> dict:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            identity = connection.execute(
                """SELECT transcript_id FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            ).fetchone()
            if identity is None:
                raise LookupError("index generation was not found")
            transcript = str(identity["transcript_id"])
            self._lock(connection, tenant, transcript)
            row = connection.execute(
                """SELECT transcript_id, state, previous_generation_id,
                          embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                raise LookupError("index generation was not found")
            self._assert_profile(row)
            current = connection.execute(
                """SELECT generation_id FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND transcript_id=%s FOR UPDATE""",
                (tenant, transcript),
            ).fetchone()
            if row["state"] == "active" and current and str(current["generation_id"]) == generation:
                return {"generation_id": generation, "state": "active", "idempotent": True}
            if row["state"] != "validated":
                raise ValueError("only a fully validated generation can become active")
            current_id = str(current["generation_id"]) if current else None
            previous_id = str(row["previous_generation_id"]) if row["previous_generation_id"] else None
            if current_id != previous_id:
                raise ValueError("active generation changed during the build; rebuild against the new snapshot")
            if current_id:
                connection.execute(
                    """UPDATE retrieval_index_generations
                       SET state='retired', retired_at=now(), updated_at=now()
                       WHERE tenant_id=%s AND generation_id=%s AND state='active'""",
                    (tenant, current_id),
                )
            connection.execute(
                """INSERT INTO retrieval_index_active_generations (tenant_id, transcript_id, generation_id)
                   VALUES (%s,%s,%s)
                   ON CONFLICT (tenant_id, transcript_id)
                   DO UPDATE SET generation_id=EXCLUDED.generation_id, activated_at=now()""",
                (tenant, transcript, generation),
            )
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='active', activated_at=now(), retired_at=NULL, updated_at=now()
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
        return {"generation_id": generation, "state": "active", "idempotent": False}

    def rollback_generation(self, tenant_id: str, generation_id: str) -> dict:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT transcript_id, previous_generation_id, state
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                raise LookupError("index generation was not found")
            previous = str(row["previous_generation_id"]) if row["previous_generation_id"] else None
            if previous is None:
                raise ValueError("generation has no previous generation to roll back to")
            transcript = str(row["transcript_id"])
        self.validate_generation(tenant, previous)
        with self._tenant_connection(tenant) as connection:
            self._lock(connection, tenant, transcript)
            active_generation = connection.execute(
                """SELECT generation_id FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if active_generation is None:
                raise LookupError("index generation was not found")
            target = connection.execute(
                """SELECT state, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, previous),
            ).fetchone()
            if target is None or target["state"] not in {"retired", "active"}:
                raise ValueError("previous generation is not eligible for rollback")
            current = connection.execute(
                """SELECT generation_id FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND transcript_id=%s FOR UPDATE""",
                (tenant, transcript),
            ).fetchone()
            current_id = str(current["generation_id"]) if current else None
            previous_state = target["state"]
            if current_id == previous and row["state"] == "retired" and previous_state == "active":
                return {"generation_id": previous, "state": "active",
                        "rolled_back_from": generation, "idempotent": True}
            if current_id != generation:
                raise ValueError("rollback is allowed only for the currently active generation")
            if current:
                connection.execute(
                    """UPDATE retrieval_index_generations
                       SET state='retired', retired_at=now(), updated_at=now()
                       WHERE tenant_id=%s AND generation_id=%s""",
                    (tenant, generation),
                )
            connection.execute(
                """INSERT INTO retrieval_index_active_generations (tenant_id, transcript_id, generation_id)
                   VALUES (%s,%s,%s)
                   ON CONFLICT (tenant_id, transcript_id)
                   DO UPDATE SET generation_id=EXCLUDED.generation_id, activated_at=now()""",
                (tenant, transcript, previous),
            )
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='active', activated_at=now(), retired_at=NULL, updated_at=now()
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, previous),
            )
        return {"generation_id": previous, "state": "active", "rolled_back_from": generation}

    def retire_generation(self, tenant_id: str, generation_id: str) -> dict:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            identity = connection.execute(
                """SELECT transcript_id FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            ).fetchone()
            if identity is None:
                raise LookupError("index generation was not found")
            transcript = str(identity["transcript_id"])
            self._lock(connection, tenant, transcript)
            row = connection.execute(
                """SELECT transcript_id, state, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                raise LookupError("index generation was not found")
            self._assert_profile(row)
            if row["state"] in {"erased", "invalidated", "failed", "retired"}:
                return {"generation_id": generation, "state": row["state"], "idempotent": True}
            if row["state"] == "building":
                raise ValueError("a building generation must be completed or failed, not retired")
            connection.execute(
                """DELETE FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND transcript_id=%s AND generation_id=%s""",
                (tenant, transcript, generation),
            )
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='retired', retired_at=coalesce(retired_at, now()), updated_at=now()
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
        return {"generation_id": generation, "state": "retired", "idempotent": False}

    def erase_generation(self, tenant_id: str, generation_id: str) -> dict:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            identity = connection.execute(
                """SELECT transcript_id FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            ).fetchone()
            if identity is None:
                raise LookupError("index generation was not found")
            transcript = str(identity["transcript_id"])
            self._lock(connection, tenant, transcript)
            current = connection.execute(
                """SELECT transcript_id, revision, state, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if current is None:
                raise LookupError("index generation was not found")
            self._assert_profile(current)
            if current["state"] == "erased":
                return {"generation_id": generation, "state": "erased", "idempotent": True}
            connection.execute(
                """DELETE FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND transcript_id=%s AND generation_id=%s""",
                (tenant, transcript, generation),
            )
            connection.execute(
                """DELETE FROM retrieval_index_generation_segments
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='erased', retired_at=coalesce(retired_at, now()), updated_at=now()
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
            if self.provider == "local-sentence-transformers":
                connection.execute(
                    """DELETE FROM transcript_segment_embeddings
                       WHERE tenant_id=%s AND transcript_id=%s AND revision=%s
                         AND embedding_model=%s AND embedding_version=%s""",
                    (tenant, str(current["transcript_id"]), current["revision"], self.model, self.model_version),
                )
        return {"generation_id": generation, "state": "erased", "idempotent": False}

    def fail_generation(self, tenant_id: str, generation_id: str, *, error_code: str = "BUILD_FAILED") -> None:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        if not isinstance(error_code, str) or not re.fullmatch(r"[A-Z0-9_]{1,64}", error_code):
            error_code = "BUILD_FAILED"
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT state, embedding_provider, embedding_model, embedding_version
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s FOR UPDATE""",
                (tenant, generation),
            ).fetchone()
            if row is None:
                return
            self._assert_profile(row)
            if row["state"] not in {"building", "validated"}:
                return
            connection.execute(
                """DELETE FROM retrieval_index_generation_segments
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
            connection.execute(
                """DELETE FROM retrieval_index_active_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            )
            connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='failed', failure_code=%s, updated_at=now()
                   WHERE tenant_id=%s AND generation_id=%s AND state IN ('building','validated')""",
                (error_code, tenant, generation),
            )

    def generation_state(self, tenant_id: str, generation_id: str) -> dict | None:
        tenant = self._uuid(tenant_id, "tenant_id")
        generation = self._uuid(generation_id, "generation_id")
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT generation_id, transcript_id, revision, state, identity_sha256,
                          source_snapshot_sha256, embedding_provider, embedding_model, embedding_version,
                          schema_version, config_sha256, expected_segment_count, previous_generation_id,
                          failure_code, resource_metadata, quality_metadata,
                          created_at, validated_at, activated_at, retired_at
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND generation_id=%s""",
                (tenant, generation),
            ).fetchone()
        if row is None:
            return None
        return {key: (str(value) if key in {"generation_id", "transcript_id", "previous_generation_id"} and value else value)
                for key, value in row.items()}

    def search_similar(self, tenant_id: str, embedding: Embedding, *, filters: RetrievalFilters, limit: int):
        tenant = self._uuid(tenant_id, "tenant_id")
        if not isinstance(filters, RetrievalFilters):
            raise ValueError("filters must be RetrievalFilters")
        filter_tenant = self._uuid(filters.tenant_id, "retrieval filter tenant_id")
        if filter_tenant != tenant:
            raise ValueError("semantic search tenant must match authenticated retrieval filters")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if embedding.model != self.model or embedding.model_version != self.model_version:
            raise ValueError("query embedding model/version does not match indexed vectors")
        vector = self._vector_literal(embedding)
        entity_clause = entity_filter_predicate() if filters.entity_filter is not None else ""
        entity_parameters = entity_filter_parameters(filters.entity_filter) if filters.entity_filter is not None else ()
        with self._tenant_connection(tenant) as connection:
            rows = connection.execute(
                f"""SELECT g.generation_id, s.transcript_id, s.revision, t.asset_id, s.segment_id,
                          s.start_ms, s.end_ms, s.text, t.language, s.speaker_id
                   FROM retrieval_index_generation_segments AS e
                   JOIN retrieval_index_active_generations AS a
                     ON a.tenant_id=e.tenant_id AND a.transcript_id=e.transcript_id
                    AND a.generation_id=e.generation_id
                   JOIN retrieval_index_generations AS g
                     ON g.tenant_id=e.tenant_id AND g.generation_id=e.generation_id
                    AND g.transcript_id=e.transcript_id AND g.revision=e.revision
                    AND g.state='active' AND g.embedding_provider=%s
                    AND g.embedding_model=%s AND g.embedding_version=%s
                   JOIN transcript_segments AS s
                     ON s.tenant_id=e.tenant_id AND s.transcript_id=e.transcript_id
                    AND s.revision=e.revision AND s.segment_id=e.segment_id
                   JOIN transcripts AS t
                     ON t.tenant_id=s.tenant_id AND t.transcript_id=s.transcript_id
                    AND t.revision=s.revision
                   WHERE e.tenant_id=%s
                     AND (%s::uuid IS NULL OR s.transcript_id=%s::uuid)
                     AND (%s::uuid IS NULL OR t.asset_id=%s::uuid)
                     AND (%s::integer IS NULL OR s.revision=%s::integer)
                     AND (%s::text IS NULL OR t.language=%s::text)
                     AND (%s::uuid IS NULL OR s.speaker_id=%s::uuid)
                     AND (%s::bigint IS NULL OR s.end_ms>%s::bigint)
                     AND (%s::bigint IS NULL OR s.start_ms<%s::bigint)
                     {entity_clause}
                   ORDER BY e.embedding <=> %s::vector, s.start_ms, s.segment_id
                   LIMIT %s""",
                (self.provider, self.model, self.model_version, tenant,
                 filters.transcript_id, filters.transcript_id, filters.asset_id, filters.asset_id,
                 filters.revision, filters.revision, filters.language, filters.language,
                 filters.speaker_id, filters.speaker_id, filters.start_ms, filters.start_ms,
                 filters.end_ms, filters.end_ms, *entity_parameters, vector, limit),
            ).fetchall()
        return tuple(SearchCandidate(
            transcript_id=str(row["transcript_id"]), revision=row["revision"],
            asset_id=str(row["asset_id"]), segment_id=str(row["segment_id"]),
            start_ms=row["start_ms"], end_ms=row["end_ms"], text=row["text"],
            language=row["language"], speaker_id=str(row["speaker_id"]) if row["speaker_id"] else None,
            generation_id=str(row["generation_id"]),
        ) for row in rows)

    def delete_model_version(self, tenant_id: str, *, model: str, model_version: str) -> int:
        tenant = self._uuid(tenant_id, "tenant_id")
        if model != self.model or model_version != self.model_version:
            raise ValueError("delete request must match this adapter's model/version")
        with self._tenant_connection(tenant) as connection:
            affected = connection.execute(
                """SELECT DISTINCT transcript_id
                   FROM retrieval_index_generations
                   WHERE tenant_id=%s AND embedding_provider=%s
                     AND embedding_model=%s AND embedding_version=%s
                   ORDER BY transcript_id""",
                (tenant, self.provider, model, model_version),
            ).fetchall()
            for item in affected:
                self._lock(connection, tenant, str(item["transcript_id"]))
            cursor = connection.execute(
                """UPDATE retrieval_index_generations
                   SET state='erased', retired_at=coalesce(retired_at, now()), updated_at=now()
                   WHERE tenant_id=%s AND embedding_provider=%s AND embedding_model=%s AND embedding_version=%s
                     AND state <> 'erased'""",
                (tenant, self.provider, model, model_version),
            )
            connection.execute(
                """DELETE FROM retrieval_index_active_generations AS a
                   USING retrieval_index_generations AS g
                   WHERE a.tenant_id=g.tenant_id AND a.generation_id=g.generation_id
                     AND g.tenant_id=%s AND g.embedding_provider=%s AND g.embedding_model=%s AND g.embedding_version=%s""",
                (tenant, self.provider, model, model_version),
            )
            connection.execute(
                """DELETE FROM retrieval_index_generation_segments AS e
                   USING retrieval_index_generations AS g
                   WHERE e.tenant_id=g.tenant_id AND e.generation_id=g.generation_id
                     AND g.tenant_id=%s AND g.embedding_provider=%s AND g.embedding_model=%s AND g.embedding_version=%s""",
                (tenant, self.provider, model, model_version),
            )
            if self.provider == "local-sentence-transformers":
                connection.execute(
                    """DELETE FROM transcript_segment_embeddings
                       WHERE tenant_id=%s AND embedding_model=%s AND embedding_version=%s""",
                    (tenant, model, model_version),
                )
            return cursor.rowcount

    def has_indexed_segments(self, tenant_id: str) -> bool:
        tenant = self._uuid(tenant_id, "tenant_id")
        with self._tenant_connection(tenant) as connection:
            row = connection.execute(
                """SELECT EXISTS (
                       SELECT 1
                       FROM retrieval_index_active_generations AS a
                       JOIN retrieval_index_generations AS g
                         ON g.tenant_id=a.tenant_id AND g.generation_id=a.generation_id
                        AND g.state='active' AND g.embedding_provider=%s
                        AND g.embedding_model=%s AND g.embedding_version=%s
                       JOIN retrieval_index_generation_segments AS e
                         ON e.tenant_id=g.tenant_id AND e.generation_id=g.generation_id
                       WHERE a.tenant_id=%s
                   ) AS available""",
                (self.provider, self.model, self.model_version, tenant),
            ).fetchone()
        return bool(row["available"])
