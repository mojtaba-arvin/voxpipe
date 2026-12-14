# Versioning and Release Policy

**Status:** Adopted for deployable application releases. The first public application release, `v0.1.3`, was published on 2026-12-12. The public HTTP API remains pre-1.0; the application release number is not, by itself, a promise of a stable API compatibility contract.

## Versioning surfaces

Track versions independently for:

- Deployable application releases (GitHub Release and the corresponding immutable OCI image digests).
- Public HTTP API.
- Event and job payload schemas.
- Structured extraction schemas.
- SDK packages, when a separately supported SDK package exists.

Internal module refactors do not require a public version change unless they alter an exposed contract. Do not infer the version of an API or persisted schema from the application release tag.

## Compatibility

- Additive optional fields are preferred for backward-compatible evolution.
- Removing or changing the meaning/type of a field is breaking.
- Event consumers must tolerate unknown optional fields.
- Schema changes must include compatibility tests and migration notes.
- Persisted jobs must declare the contract/schema version used to create them.
- Never silently reinterpret historical transcript or extraction data using a new schema.
- API and persisted-schema compatibility must be assessed independently of OCI image compatibility.

## Release process

A release candidate must pass CI, relevant contract/integration tests, dependency/security checks, and migration validation. Production releases should use staged rollout, health checks, and a documented rollback path.

For each deployable application release:

1. Use an immutable semantic-version tag; never move or recreate an existing release tag.
2. Publish the GitHub Release as the canonical version record with release notes, source reference, OCI release manifest, SBOMs, checksums, and verified binary artifacts where produced.
3. Publish OCI images separately and identify them by immutable digests in the release manifest. A GitHub Release alone does not mean runnable container images were published.
4. Verify the published registry digests, provenance/attestations, and digest-pinned deployment smoke before declaring publication complete.
5. Keep source-build development Compose and digest-pinned published-image deployment as distinct distribution paths.

## Public HTTP API stability

The application is currently in the `0.x` pre-1.0 series. Do not claim a stable public HTTP API or semantic-versioning compatibility guarantee until a public contract has been explicitly approved and the following are present:

- A canonical, versioned API contract and documented compatibility policy.
- Automated backward-compatibility checks against the previously released contract.
- Contract tests covering authentication scopes, tenant isolation, error behavior, pagination, and schema evolution.
- Migration and deprecation guidance for consumers.

Until that gate is met, API changes may occur between pre-1.0 application releases and must include appropriate migration notes and contract tests. Provider-neutral integration adapters must not imply a stable external API before this gate is met.

## Package boundaries

PyPI is reserved for a future standalone Python SDK or CLI with its own package boundary and compatibility/release policy. The multi-service VoxPipe server is not a PyPI package; no PyPI publication is currently promised.
