# ADR-0048: Product distribution channels

- **Status:** Accepted
- **Date:** 2026-12-11
- **Decision owners:** VoxPipe repository owner; implementation delegated to repository operators
- **Related:** #286, #326, #410

## Context

VoxPipe is a self-hosted, multi-service audio intelligence application. Its supported runtime combines a Go API, a Python worker and PostgreSQL/pgvector. A source archive, a Python package and a runnable multi-service deployment are different distribution artifacts; treating them as interchangeable makes installation expectations and release evidence ambiguous.

The repository already has a source-build developer Compose stack, a digest-pinned published-image Compose overlay, a protected semantic-tag workflow, and OCI publishing automation.

## Decision

Use three distinct distribution surfaces with non-overlapping responsibilities:

1. **GitHub Releases — canonical version and release-artifact record.**
   - Publish release notes, source links, the OCI release manifest, CycloneDX SBOMs, checksums and verified release-candidate binaries where the workflow produces them.
   - Reference the exact source commit and the immutable OCI image digests.
   - A GitHub Release existing does not prove that OCI images were successfully published or are deployable.

2. **GitHub Container Registry (GHCR) — primary distribution channel for the self-hosted application.**
   - Publish three multi-architecture images from the same protected semantic-version tag and source commit: `voxpipe-api`, `voxpipe-worker`, and `voxpipe-postgres` (patched PostgreSQL/pgvector).
   - Publish immutable semantic-version and full-commit tags, but deploy by manifest digest from the release manifest. Do not publish or recommend a mutable `latest` tag.
   - Require the strict eight-report Trivy gate, architecture-correct manifests, BuildKit SBOM/provenance, GitHub provenance attestations, digest-based Compose smoke, health/readiness checks, and release-asset read-back before calling the OCI release complete.
   - Keep `compose.yaml` as the local source-build developer path. Use `compose.images.yaml` for published-image deployment with all application images pinned by digest.
   - Keep Retrieval out of the published image set until its optional embedding dependency and multi-architecture runtime contract are validated and accepted.

3. **PyPI — reserved for independently consumable Python packages.**
   - Do not publish the whole VoxPipe application as a PyPI package; PyPI cannot distribute the Go API, database service and complete runtime topology.
   - Consider PyPI only after a standalone public Python SDK or CLI has a defined package boundary, supported Python versions, API compatibility/deprecation policy, tests, ownership, license metadata, provenance and an independently tested release workflow.
   - Until those prerequisites exist, PyPI publication is deferred and is not a VoxPipe release gate.

## Release-completion boundaries

- **Source release:** a protected version tag and GitHub Release identify the source version and its associated release artifacts.
- **OCI distribution release:** additionally requires all three GHCR images to be promoted immutably, both architecture manifests to be verified, security/provenance/SBOM evidence to be attached or addressable, and the digest-pinned Compose smoke to pass.
- **Production deployment readiness:** remains separate. A successful OCI release does not establish a customer's production IAM, backups, RPO/RTO, capacity, TLS/OIDC, monitoring or disaster-recovery readiness.

## Current v0.1.2 evidence and limitation

The `v0.1.2` tag and GitHub Release exist for source commit `10cb2dadc5f822c2edd02e14db8391d6c72325d8`. The tag-triggered Release Candidate workflow succeeded (run [#48828313655](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48828313655)).

The downstream OCI Publisher run [#48828770249](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48828770249) built and scanned the three candidate image indexes, but failed its digest-based Compose smoke because the merged Compose configuration retained an inherited `build` definition for `bootstrap`. Candidate image creation is not immutable version promotion and is not a completed OCI release. Do not advertise `v0.1.2` as GHCR-installable until a corrected Publisher run succeeds and the three registry references, manifest digests, attestations, SBOMs and GitHub Release assets are read back and verified.

## Consequences

- Users evaluating source code use the GitHub repository and source-build quickstart.
- Users deploying a released self-hosted VoxPipe use the published-image instructions and digest-pinned Compose overlay.
- Users consuming a future Python client install that independently versioned SDK/CLI from PyPI; they do not install the multi-service server from PyPI.
- Release notes and README must distinguish source release, OCI distribution and production deployment readiness.
- A release workflow failure must be diagnosed against its exact run and source SHA; do not move or recreate an existing protected version tag to retry.
