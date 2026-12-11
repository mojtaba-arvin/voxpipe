# OCI container distribution

VoxPipe publishes two application images to GHCR:

- `ghcr.io/mojtaba-arvin/voxpipe-api`
- `ghcr.io/mojtaba-arvin/voxpipe-worker`

The API and worker are built from the same protected version tag and commit. Retrieval is intentionally not published yet: its optional embedding dependency/platform contract has not been validated for both architectures. The existing `compose.yaml` remains the local source-build developer path.

## Release and tag policy

1. Merge code to protected `main`; the release candidate workflow must pass Python/PostgreSQL and Go/PostgreSQL integration checks.
2. Create a new semantic version tag `vMAJOR.MINOR.PATCH` pointing to a commit already on `main`.
3. A successful `Release candidate artifacts` workflow triggers `.github/workflows/publish-oci.yml`. It rechecks the tag/commit relationship before building.
4. The workflow builds linux/amd64 and linux/arm64 API and worker images, creates BuildKit SBOM/provenance attestations, runs pinned Trivy 0.70.0 OS/library vulnerability scans for fixable HIGH/CRITICAL findings across all eight runtime image/platform combinations (API, worker, PostgreSQL and BusyBox on amd64 and arm64), and generates downloadable CycloneDX SBOMs. Unfixed findings remain visible in scan output; a passing gate is not a zero-vulnerability claim.
5. Before promotion, the publisher starts the full default Compose stack with the candidate API/worker digests via `compose.yaml` + `compose.images.yaml`, verifies that application services have no build contexts, waits for health, and checks `/health/ready`; the stack and temporary volumes are always removed. Only after scans succeed does it promote the candidate index to immutable `vX.Y.Z` and `sha-<full-commit-sha>` tags. It refuses to move an existing version or commit tag to a different digest; a retry is accepted only when the existing tag already points to the exact expected digest. Release asset upload is retryable with the same workflow-run artifacts. There is deliberately no mutable `latest` tag.
6. It verifies both architecture manifests and creates a GitHub Release containing the binary release-candidate artifacts, OCI release manifest and image SBOMs. Provenance attestations are pushed to GHCR and referenced by image digest.

Do not force-move or reuse a version tag. A failed candidate may leave a run-specific `candidate-<sha>-<run-id>` tag in GHCR; it is not a supported release reference.

### Protect version tags

The repository owner must create this one-time tag ruleset before the first production release. The GitHub connector cannot create repository rulesets. This restricts creation, update and deletion of `v*` tags to repository administrators:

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

After the first successful push, set both GHCR packages to Public in GitHub Packages if they did not inherit public visibility from the repository. Do not make a package public before confirming it contains only the intended application image.

## Pinned base images

The Dockerfiles and Compose infrastructure images use multi-platform manifest-list digests, not mutable tags alone:

| Build/runtime stage | Image | Pinned manifest digest |
|---|---|---|
| API builder | `golang:1.26.11-bookworm` | `sha256:4ebd099cae89439fff17af404a9c724079d439b4d92178819318735312ee9eb3` |
| API runtime | `debian:bookworm-slim` | `sha256:88200866dfff7ea7f5cbcb6ec7c8a701889efe6fe859fe64d6990e4b07ea4171` |
| Worker/retrieval runtime | `python:3.12-slim-bookworm` | `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64` |
| Compose PostgreSQL + pgvector | `pgvector/pgvector:0.8.7-pg16-bookworm` | `sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f` |
| Compose storage-init utility | `busybox:1.37` | `sha256:bdf57e528e45e4433820e045b29b4597825a1c9e38353532d90a01445013f82e` |

Digest source pages: Docker Official Images on Docker Hub and docker.debian.net. Verify the digest and both platform manifests before changing a pin. Update pins only in a reviewed PR, run the full integration suite, multi-architecture builds, Trivy scans and release-candidate checks, then record the new digest here. The OCI release manifest records both application base images and the PostgreSQL/BusyBox Compose infrastructure digests. Do not auto-update a base image by mutable tag in a release workflow.

### Immutable Debian security snapshots and package floors

The API and worker Bookworm runtime images use the immutable Debian main snapshot `20261203T000000Z` and security snapshot `20261209T000000Z`. The PostgreSQL/pgvector Trixie build and runtime stages use the main snapshot `20261204T080000Z` and security snapshot `20261209T000000Z`. These security snapshots include the December 8 Debian fixes used by the current strict OCI preflight.

Build-time guards intentionally fail closed below these fixed package versions:

| Image | Package | Minimum version | Advisory |
|---|---|---|---|
| API and worker (Bookworm) | `libc-bin`, `libc6` | `2.36-9+deb12u15` | DLA-4975-1 |
| API and worker (Bookworm) | `bsdutils` | `1:2.38.1-5+deb12u4` | DLA-4976-1 |
| API and worker (Bookworm) | `libblkid1`, `libmount1`, `libsmartcols1`, `libuuid1`, `mount`, `util-linux`, `util-linux-extra` | `2.38.1-5+deb12u4` | DLA-4976-1 |
| Worker (Bookworm) | `libdbus-1-3` | `1.14.10-1~deb12u2` | DLA-4972-1 |
| Worker (Bookworm) | `libtiff6` | `4.5.0-6+deb12u5` | DLA-4964-1 |
| PostgreSQL runtime (Trixie) | `libc-bin`, `libc-l10n`, `libc6`, `locales` | `2.41-12+deb13u6` | DSA-6693-1 |

When refreshing a snapshot, verify the package versions in the immutable archive for both architectures, update the Dockerfile guards and this table together, then require a fresh eight-report OCI preflight. Keep the HIGH/CRITICAL threshold, `--ignore-unfixed`, and nonzero exit policy unchanged; never replace package remediation with a broad ignore or severity downgrade.

## Run using published image digests

Keep the existing `.env` file generated by `python scripts/dev_quickstart.py up` (or create a complete least-privilege deployment environment as documented in the Compose quickstart). Set the image variables to the **manifest digests** from the OCI release manifest, not just version tags:

```bash
export VOXPIPE_API_IMAGE='ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>'
export VOXPIPE_WORKER_IMAGE='ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>'
docker compose -f compose.yaml -f compose.images.yaml pull
docker compose -f compose.yaml -f compose.images.yaml up -d --no-build
docker compose -f compose.yaml -f compose.images.yaml ps
```

The overlay removes local builds for bootstrap, API and worker and requires digest references. The default stack therefore runs the published application images without building them locally. Retrieval is not part of this published stack; enabling `retrieval-local-build` explicitly uses the existing local source-build service and is not covered by the OCI release.

The API retains its Dockerfile health check. API and worker run as UID/GID 10001. The worker currently has no dedicated health check; Docker restart policy and the worker's supervised process are retained. The published worker includes the optional S3 client dependency so the same digest supports local and S3 storage configuration; credentials remain runtime-only environment variables.

## Verify image identity and provenance

```bash
docker buildx imagetools inspect ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>
docker buildx imagetools inspect ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>
gh attestation verify 'oci://ghcr.io/mojtaba-arvin/voxpipe-api@sha256:<api-manifest-digest>' --repo mojtaba-arvin/voxpipe
gh attestation verify 'oci://ghcr.io/mojtaba-arvin/voxpipe-worker@sha256:<worker-manifest-digest>' --repo mojtaba-arvin/voxpipe
```

Check the attached CycloneDX files and `oci-release-manifest.json` in the matching GitHub Release. Compare the image digests with the release manifest before deployment.

## Upgrade and rollback

1. Read the release notes and verify the image attestations/SBOMs.
2. Take a PostgreSQL backup before upgrading:
   ```bash
   docker compose -f compose.yaml exec -T postgres pg_dump -U postgres -d voxpipe_dev -Fc > voxpipe-pre-upgrade.dump
   ```
3. Change both image variables together to the API and worker digests from the same release. Pull and run the overlay with `--no-build`; the bootstrap service applies the release's database migrations before API/worker startup.
4. Verify `/health`, ingestion, worker processing, storage and retrieval configuration before routing production traffic.
5. For an application-only rollback, restore the previous API and worker digests together only when the migration compatibility notes explicitly permit it. If the release migrated the database incompatibly, stop the stack and restore the pre-upgrade database backup before starting the previous image pair:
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

The publisher's candidate-digest Compose startup gate is implemented in PR #309. It is intentionally before immutable version/commit tag promotion and checks the resolved digest-only overlay, full-stack startup, readiness endpoint and cleanup. The successful pre-sync validation run #46999326645 is historical evidence only; the synchronized branch must pass validation again before PR #309 is merged. This PR does not itself publish stable OCI tags or images.
