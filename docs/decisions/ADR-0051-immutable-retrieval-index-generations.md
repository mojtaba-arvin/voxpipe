# ADR-0051: immutable transcript-scoped retrieval index generations

- **Status:** Accepted
- **Date:** 2026-12-25
- **Related:** Issues #603 and #612; ADR-0031 and ADR-0040

## Context

The original semantic index keyed vectors by tenant, transcript revision, segment and embedding model/version. Re-indexing overwrote vectors in place. That made it difficult to prove which complete corpus snapshot a query used, to stage a replacement without exposing partial writes, or to roll back after a model/configuration change. Source erasure also needed to remove query visibility immediately rather than leave a partially populated index.

## Decision

Use immutable generations scoped to one tenant and transcript revision. The generation identity digest binds the tenant/transcript/revision, canonical source-segment snapshot, embedding provider, model and immutable version, generation schema version, and normalized embedding configuration digest.

Store generation vectors in a separate tenant-RLS table. Keep one active-generation pointer per tenant/transcript. Build and validate new generations off-path; validate the full segment set and every source-text binding; activate by atomically swapping the pointer under a transaction-scoped advisory lock. Record the previous generation for rollback. Failed builds do not change the active pointer. Rollback revalidates the previous source snapshot before activation.

Use explicit lifecycle states: building, validated, active, retired, failed, invalidated and erased. Retirement removes query visibility; erasure deletes derived vectors while retaining the lifecycle record. A source segment delete or relevant metadata/text update invalidates every generation referencing it and removes active pointers before FK cascades remove derived vectors. The migration backfills existing vectors into legacy generations and chooses the latest revision/model-version per transcript as active.

Hybrid search may return only candidates attached to active generations and includes the generation ID in every result. Lexical-only candidates without active-generation provenance are not returned as hybrid results.

## Consequences

- A query can be traced to an immutable transcript snapshot and embedding configuration.
- Replacement builds are isolated; incomplete or failed generations never become visible.
- Rollback is deterministic while the prior source snapshot remains available.
- Source erasure invalidates affected generations in the same database transaction path as segment deletion.
- Additional storage is required while active and retired generations coexist; operators can retire or erase obsolete generations under tenant scope.
- Human-judged relevance quality, model selection and latency/cost tuning remain separate quality-evidence work; generation conformance does not imply semantic relevance.
