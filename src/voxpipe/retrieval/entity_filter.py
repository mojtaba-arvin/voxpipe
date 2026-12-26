"""Shared SQL predicate for the versioned structured-extraction entity filter."""

from __future__ import annotations

from voxpipe.retrieval.ports import EntityFilter


def entity_filter_predicate(segment_alias: str = "s") -> str:
    """Return a static EXISTS predicate; only the trusted segment alias is interpolated."""
    if segment_alias != "s":
        raise ValueError("unsupported segment SQL alias")
    return """
      AND EXISTS (
          SELECT 1
          FROM (
              SELECT se.result
              FROM structured_extractions AS se
              WHERE se.tenant_id = s.tenant_id
                AND se.transcript_id = s.transcript_id
                AND se.transcript_revision = s.revision
              ORDER BY se.created_at DESC, se.extraction_id DESC
              LIMIT 1
          ) AS latest_extraction
          CROSS JOIN LATERAL jsonb_array_elements(latest_extraction.result->'entities') AS entity(value)
          CROSS JOIN LATERAL jsonb_array_elements(entity.value->'source_evidence') AS source_evidence(value)
          WHERE latest_extraction.result->>'schema_version' = '1.0.0'
            AND source_evidence.value->>'segment_id' = s.segment_id::text
            AND source_evidence.value->>'transcript_revision' = s.revision::text
            AND (cardinality(%s::text[]) = 0 OR entity.value->>'claim_id' = ANY(%s::text[]))
            AND (cardinality(%s::text[]) = 0 OR entity.value->'value'->>'entity_type' = ANY(%s::text[]))
            AND (cardinality(%s::text[]) = 0 OR entity.value->'value'->>'name' = ANY(%s::text[]))
            AND (cardinality(%s::text[]) = 0 OR coalesce(entity.value->'value'->'aliases', '[]'::jsonb) ?| %s::text[])
      )
    """


def entity_filter_parameters(entity_filter: EntityFilter) -> tuple[list[str], ...]:
    if not isinstance(entity_filter, EntityFilter):
        raise TypeError("entity_filter must be a validated EntityFilter")
    return (
        list(entity_filter.entity_ids), list(entity_filter.entity_ids),
        list(entity_filter.entity_types), list(entity_filter.entity_types),
        list(entity_filter.names), list(entity_filter.names),
        list(entity_filter.aliases), list(entity_filter.aliases),
    )
