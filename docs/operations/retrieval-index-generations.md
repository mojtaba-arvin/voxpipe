# Immutable retrieval index generations

## Scope and identity

An index generation belongs to exactly one tenant and immutable transcript revision. Its identity digest binds:

- tenant, transcript ID and revision;
- the sorted source-segment snapshot (segment ID, start/end time, speaker ID and SHA-256 of segment text);
- embedding provider, model and immutable model version;
- generation schema version and normalized embedding configuration digest.

A generation is never edited after activation. Reindexing creates a new generation and preserves the previous active generation until the replacement has been fully built and validated.

## Lifecycle

| State | Meaning | Query-visible |
|---|---|---|
| `building` | Isolated vectors are being written | No |
| `validated` | Exact source snapshot and complete vector set verified | No |
| `active` | Active pointer references this generation | Yes |
| `retired` | Superseded or explicitly retired | No |
| `failed` | Build failed before activation | No |
| `invalidated` | Source changed or was erased | No |
| `erased` | Derived vectors removed; lifecycle record retained | No |

The active pointer is unique per tenant/transcript. Build and validation never replace it. Activation serializes on a tenant/transcript advisory lock, verifies that the active generation is still the build's recorded predecessor, and swaps the pointer in one transaction. A failed or stale build leaves the old generation active. Rollback revalidates the previous generation before restoring its pointer.

Deleting or changing a source segment invalidates all generations that reference it and removes their active pointers before the foreign-key cascade removes derived vectors. The source erasure workflow remains authoritative; this trigger does not bypass retention or legal-hold controls.

## Build or rebuild

The optional retrieval profile must already be configured with a pre-provisioned local model. No model is downloaded by this command.

```bash
PYTHONPATH=src python scripts/manage_retrieval_generation.py \
  --action build \
  --tenant "$TENANT_ID" \
  --transcript "$TRANSCRIPT_ID" \
  --revision 3
```

Omit `--revision` to use the repository's latest transcript revision. `build` and `rebuild` create/resume the generation, embed in bounded batches, validate the full source snapshot, and activate it. The JSON result includes `generation_id`, segment count, model and model version. Generation state also records resource metadata (dimension, provider, model/version and vector count) and technical quality metadata (source-snapshot verification, hash-mismatch count and vector coverage); no private segment content is stored in this metadata.

## Inspect and recover a generation

Set `VOXPIPE_RETRIEVAL_DATABASE_DSN`, `VOXPIPE_EMBEDDING_PROVIDER` (defaults to `local-sentence-transformers`), `VOXPIPE_EMBEDDING_MODEL` and `VOXPIPE_EMBEDDING_MODEL_VERSION` in the operator environment. Build/rebuild currently uses the local Sentence Transformers provider. The lifecycle command uses the application database role and transaction-local tenant RLS context.

```bash
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action state --tenant "$TENANT_ID" --generation "$GENERATION_ID"
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action validate --tenant "$TENANT_ID" --generation "$GENERATION_ID"
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action activate --tenant "$TENANT_ID" --generation "$GENERATION_ID"
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action rollback --tenant "$TENANT_ID" --generation "$ACTIVE_GENERATION_ID"
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action retire --tenant "$TENANT_ID" --generation "$GENERATION_ID"
PYTHONPATH=src python scripts/manage_retrieval_generation.py --action erase --tenant "$TENANT_ID" --generation "$GENERATION_ID"
```

- `validate` is verification-only except that a changed source snapshot or incomplete previously validated vector set transitions the generation to `invalidated`. The selected generation's provider/model/version must match the operator environment.
- `activate` accepts only a validated generation whose recorded predecessor is still active.
- `rollback` takes the generation being rolled back and restores its recorded previous generation after source revalidation. Set the environment's provider/model/version to the previous generation's profile before invoking it.
- `retire` removes the active pointer if it references the selected generation; provider/model/version must match the selected generation.
- `erase` removes only derived vectors for that generation and retains an `erased` lifecycle record. It also removes any matching legacy vectors. It does not delete source transcripts or audio; provider/model/version must match the selected generation.
- Model-version cleanup is tenant-scoped and erases matching generations; source erasure remains governed by the existing retention workflow.

## Query and evidence boundary

Hybrid search reads only rows reachable through the active-generation pointer. Every returned item includes `generation_id`; the response also lists the generation IDs used. Lexical-only candidates without active-generation provenance are excluded. If no active generation exists for the configured model/version, the API returns `503 RETRIEVAL_INDEX_NOT_READY`.

The migration backfills existing vectors into legacy generations, so existing indexed transcript revisions remain queryable through the same active-pointer contract. Synthetic or technical lifecycle tests do not establish Persian relevance quality or natural-speech accuracy.
