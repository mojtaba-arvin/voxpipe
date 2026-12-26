# OCI container distribution

VoxPipe publishes three multi-architecture images to GHCR from the same protected version tag and source commit:

- `ghcr.io/mojtaba-arvin/voxpipe-api`
- `ghcr.io/mojtaba-arvin/voxpipe-worker`
- `ghcr.io/mojtaba-arvin/voxpipe-postgres` (patched PostgreSQL/pgvector with pgBackRest)

The API and worker provide the application runtime; the PostgreSQL/pgvector image is the database runtime used by the published Compose overlay. Retrieval is intentionally not published yet: its optional embedding dependency/platform contract has not been validated for both architectures. The existing `compose.yaml` remains the local source-build developer path.

## Release and tag policy

1. Merge code to protected `main`; the release candidate workflow must pass Python/PostgreSQL and Go/PostgreSQL integration checks.
2. Create a new semantic version tag `vMAJOR.MINOR.PATCH` pointing to a commit already on `main`.
3. A successful `Release candidate artifacts` workflow triggers `.github/workflows/publish-oci.yml`. It rechecks the tag/commit relationship before building.
4. The workflow builds linux/amd64 and linux/arm64 API, worker, and PostgreSQL/pgvector images, creates BuildKit SBOM/provenance attestations, runs pinned Trivy 0.70.0 OS/library vulnerability scans for fixable HIGH/CRITICAL findings across all eight image/platform combinations (API, worker, PostgreSQL, and BusyBox on amd64 and arm64), and generates downloadable CycloneDX SBOMs. Unfixed findings remain visible in scan output; a passing gate is not a zero-vulnerability claim.
5. Before promotion, the publisher starts the full default Compose stack with candidate API, worker, and PostgreSQL digests via `compose.yaml` + `compose.images.yaml`, verifies that published services have no build contexts and resolve to the candidate digests, waits for health, and checks `/health/ready`; the stack and temporary volumes are always removed. Only after scans succeed does it promote the candidate index to immutable `vX.Y.Z` and `sha-<full-commit-sha>` tags. It refuses to move an existing version or commit tag to a different digest; a retry is accepted only when the existing tag already points to the exact expected digest. Release asset upload is retryable with the same workflow-run artifacts. There is deliberately no mutable `latest` tag.
6. It verifies both architecture manifests for all three images and creates a GitHub Release containing the binary release-candidate artifacts, OCI release manifest, and all three image SBOMs. Provenance attestations are pushed to GHCR and referenced by image digest.

Do not force-move or reuse a version tag. A failed candidate may leave a run-specific `candidate-<sha>-<run-id>` tag in GHCR; it is not a supported release reference.

### Retry a failed OCI publication without retagging

If the release-candidate run succeeded but the OCI publisher failed after building and attesting its images, retry the existing version on `main` through the `workflow_dispatch` entry in `.github/workflows/publish-oci.yml`. Supply the exact release tag, source commit SHA, successful `Release candidate artifacts` run ID, failed Publisher run ID containing the original attested image digests, and Gateway request ID. The publisher verifies both runs, confirms that the original Publisher run failed specifically during immutable-tag promotion after all three provenance attestations succeeded, and extracts the original image digests and attestation links from that run's logs.

The recovery path does not rebuild or overwrite candidate images. It re-scans and smoke-tests the exact original digest references, verifies each existing provenance attestation against the source commit and Publisher workflow identity, then promotes those same digests. The Git tag is never moved or recreated, and no new semantic version is created. Existing GHCR version and commit tags are accepted only when their digests match. Registry read-after-write checks use six bounded attempts at two-second intervals; non-404 inspection errors fail closed.

### Protect version tags

The one-time protected semantic-tag ruleset must be active before publication. It restricts creation, update and deletion of `v*` tags, while explicitly allowing the qualified GitHub App used by the repository's Gateway to bypass this tag-only ruleset. Preserve the existing RepositoryRole Admin bypass; do not grant broad repository administration or weaken other protections. Verify the live ruleset and its Gateway Integration actor before release:

```bash
gh api --method POST repos/mojtaba-arvin/voxpipe/rulesets --input - <<'JSON'
{
  "name": "Protected semantic version tags",
  "target": "tag",
  "enforcement": "active",
  "conditions": {
    "ref_name": {
      "include": ["refs/tags/v*"],
      "exclude": []
    }
  },
  "rules": [
    {"type": "creation"},
    {"type": "update"},
    {"type": "deletion"}
  ],
  "bypass_actors": [
    {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}
  ]
}
JSON
```

Verify the ruleset with:

```bash
gh api repos/mojtaba-arvin/voxpipe/rulesets
```

After verifying the ruleset is active and includes creation, update and deletion rules for refs/tags/v*, set the workflow's explicit owner confirmation variable:

```bash
gh variable set OCI_TAG_RULESET_CONFIRMED --body true --repo mojtaba-arvin/voxpipe
```

The publishing workflow fails closed unless this repository variable is exactly true. This variable is an owner attestation that the ruleset was configured; it does not replace the GitHub ruleset itself.

After the first successful push, set all three GHCR packages to Public in GitHub Packages if they did not inherit public visibility from the repository. Do not make a package public before confirming each package contains only its intended image.

## Pinned base images

The Dockerfiles and Compose infrastructure images use multi-platform manifest-list digests, not mutable tags alone:

| Build/runtime stage | Image | Pinned manifest digest |
|---|---|---|
| API builder | `golang:1.27.5-bookworm` | `sha256:d4287285014a0f2664e06158c254c19ac707abbdc2120e66cf6a5b6b6d29ed8f` |
| API runtime | `debian:bookworm-slim` | `sha256:88200866dfff7ea7f5cbcb6ec7c8a701889efe6fe859fe64d6990e4b07ea4171` |
| Worker/retrieval runtime | `python:3.12-slim-bookworm` | `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64` |
| Compose source-build PostgreSQL + pgvector | `pgvector/pgvector:0.8.7-pg16-bookworm` | `sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f` |
| Published PostgreSQL/pgvector runtime | `pgvector/pgvector:0.8.7-pg16-trixie` | `sha256:c28c0b700f3f1b5eec14082b31ad6e7c8a566d14386323609c615315e7c0ffc8` |
| Compose storage-init utility | `busybox:1.37` | `sha256:bdf57e528e45e4433820e045b29b4597825a1c9e38353532d90a01445013f82e` |

Digest source pages: Docker Official Images on Docker Hub and docker.debian.net. Verify the digest and both platform manifests before changing a pin. Update pins only in a reviewed PR, run the full integration suite, multi-architecture builds, Trivy scans and release-candidate checks, then record the new digest here. The OCI release manifest records the API, worker, and PostgreSQL/pgvector image digests, their pinned base images, both platform manifests, and the BusyBox Compose infrastructure digest. Do not auto-update a base image by mutable tag in a release workflow.

### Immutable Debian security snapshots and package floors

The API, worker, webhook-worker and workflow-worker Bookworm images use the immutable Debian main snapshot `20261203T000000Z` and security snapshot `20261220T000000Z`. The API and worker are the published application images; webhook-worker and workflow-worker remain source-build runtime profiles. The PostgreSQL/pgvector Trixie build and runtime stages use the main snapshot `20261204T080000Z` and security snapshot `20261217T000000Z`.

Build-time guards intentionally fail closed below these fixed package versions:

| Image | Package | Minimum version | Advisory |
|---|---|---|---|
| API and worker (Bookworm) | `libc-bin`, `libc6` | `2.36-9+deb12u15` | DLA-4975-1 |
| API and worker (Bookworm) | `bsdutils` | `1:2.38.1-5+deb12u4` | DLA-4976-1 |
| API and worker (Bookworm) | `libblkid1`, `libmount1`, `libsmartcols1`, `libuuid1`, `mount`, `util-linux`, `util-linux-extra` | `2.38.1-5+deb12u4` | DLA-4976-1 |
| Worker (Bookworm) | `libdbus-1-3` | `1.14.10-1~deb12u2` | DLA-4972-1 |
| Worker (Bookworm) | `libtiff6` | `4.5.0-6+deb12u5` | DLA-4964-1 |
| API, worker, webhook-worker and workflow-worker (Bookworm) | `libexpat1` | `2.5.0-1+deb12u6` | CVE-2026-113351, CVE-2026-115506, CVE-2026-117610, CVE-2026-118370, CVE-2026-137992 |
| PostgreSQL runtime (Trixie) | `libc-bin`, `libc-l10n`, `libc6`, `locales` | `2.41-12+deb13u6` | DSA-6693-1 |

When refreshing a snapshot, verify the package versions in the immutable archive for both architectures, update the Dockerfile guards and this table together, then require a fresh eight-report OCI preflight. Keep the HIGH/CRITICAL threshold, `--ignore-unfixed`, and nonzero exit policy unchanged; never replace package remediation with a broad ignore or severity downgrade.

## Run using published image digests

Keep the existing `.env` file generated by `python scripts/dev_quickstart.py up` (or create a complete least-privilege deployment environment as documented in the Compose quickstart). Set the image variables to the **manifest digests** from the OCI release manifest, not just version tags:

```bash
export VOXPIPE_API_IMAGE='ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>'
export VOXPIPE_WORKER_IMAGE='ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>'
export VOXPIPE_POSTGRES_IMAGE='ghcr.io/mojtaba-arvin/voxpipe-postgres@sha256:<postgres-manifest-digest>'
docker compose -f compose.yaml -f compose.images.yaml pull
docker compose -f compose.yaml -f compose.images.yaml up -d --no-build
docker compose -f compose.yaml -f compose.images.yaml ps
```

The overlay removes local builds for bootstrap, API, worker, and PostgreSQL and requires digest references for all three published images. The default stack therefore runs the published application images without building them locally. Retrieval is not part of this published stack; enabling `retrieval-local-build` explicitly uses the existing local source-build service and is not covered by the OCI release.

The API retains its Dockerfile health check. API and worker run as UID/GID 10001. The worker currently has no dedicated health check; Docker restart policy and the worker's supervised process are retained. The published worker includes the optional S3 client dependency so the same digest supports local and S3 storage configuration; credentials remain runtime-only environment variables.

## Verify image identity and provenance

```bash
docker buildx imagetools inspect ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>
docker buildx imagetools inspect ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>
docker buildx imagetools inspect ghcr.io/mojtaba-arvin/voxpipe-postgres@sha256:<postgres-manifest-digest>
gh attestation verify 'oci://ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>' --repo mojtaba-arvin/voxpipe
gh attestation verify 'oci://ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>' --repo mojtaba-arvin/voxpipe
gh attestation verify 'oci://ghcr.io/mojtaba-arvin/voxpipe-postgres@sha256:<postgres-manifest-digest>' --repo mojtaba-arvin/voxpipe
```

Check the attached CycloneDX files and `oci-release-manifest.json` in the matching GitHub Release. Compare the image digests with the release manifest before deployment.

## Upgrade and rollback

1. Read the release notes and verify the image attestations/SBOMs.
2. Take a PostgreSQL backup before upgrading:
   ```bash
   docker compose -f compose.yaml exec -T postgres pg_dump -U postgres -d voxpipe_dev -Fc > voxpipe-pre-upgrade.dump
   ```
3. Change all three image variables together to the API, worker, and PostgreSQL/pgvector digests from the same release. Pull and run the overlay with `--no-build`; the bootstrap service applies the release's database migrations before API/worker startup.
4. Verify `/health`, ingestion, worker processing, storage and retrieval configuration before routing production traffic.
5. For an application-only rollback, restore the previous API, worker, and PostgreSQL/pgvector digests together only when the migration compatibility notes explicitly permit it. If the release migrated the database incompatibly, stop the stack and restore the pre-upgrade database backup before starting the previous image pair:
   ```bash
   docker compose -f compose.yaml stop api worker bootstrap
   docker compose -f compose.yaml exec -T postgres pg_restore -U postgres -d voxpipe_dev --clean --if-exists < voxpipe-pre-upgrade.dump
   ```

Never assume an older image can read a newer database schema. Each release must document whether its migrations are backward-compatible; otherwise rollback requires database restore. Keep the existing source-build quickstart unchanged for development and recovery.

## Security boundaries

- No model weights, API tokens, tenant data, customer audio, local `.env`, or local `models/` directory is copied into an image or release artifact.
- `.dockerignore` excludes local credentials, data, audio, model and evaluation artifacts from build context.
- Images use non-root UID/GID 10001. API health check is preserved.
- The worker's S3 extra is installed at build time; all S3 credentials, database credentials and API tokens are injected at runtime only.
- Retrieval is deliberately excluded from published OCI images until its runtime dependency and multi-architecture contract has its own acceptance evidence.

## Compose smoke gate implementation

The publisher's candidate-digest Compose startup gate runs before immutable version/commit tag promotion. It checks the resolved digest-only overlay, full-stack startup, readiness endpoint, and cleanup. A successful image release proves image build, scan, Compose smoke, SBOM, and provenance gates only; it does not establish a production deployment, off-host backup, retention, or disaster-recovery guarantee.
