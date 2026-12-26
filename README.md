# VoxPipe

**Autonomous Audio Intelligence & Structured Knowledge Platform**

VoxPipe turns audio into traceable, structured, searchable knowledge that both people and software agents can consume.

> Audio → Speech → Structured Intelligence → Searchable Knowledge → Actions

## Project status

**Repository status:** The executable roadmap and work ledger are the source of truth. VP-0001–VP-0046 and the repository-controlled legacy Phase 9 automated-evaluation gate is complete. VP-0080 / [Issue #429](https://github.com/mojtaba-arvin/voxpipe/issues/429) is also complete: the full public Neyshekar V6.0 ASR Test split ran successfully on main (run [#49111327250](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49111327250)). The aggregate-only artifact records 2,149/2,149 test samples across 30 speakers, zero failures/rejections, zero validation/test speaker overlap, and pinned shard/split fingerprints. Faster-Whisper Small CPU/INT8 measured normalized WER 61.22%, CER 20.11%, raw WER 71.65%, CER 22.25%, RTF 0.3361 and p50/p95 latency 2.045s/3.112s. This is a reproducible public read-speech benchmark, not human-gold, natural-conversation or production-quality evidence. Train audio was not downloaded and no per-item audio, transcript, hypothesis, sample ID or speaker ID was published.

The legacy Persian ASR evaluation M1 implementation and evidence gates are closed (#176–#178, #180–#181, #236); this is distinct from the current Audio Intelligence M1 structured-extraction milestone. The separate human-gold Common Voice annotation pilot (#279/#302) was explicitly marked not planned and is not a VoxPipe delivery requirement. Synthetic/read-speech fixtures do not establish human-gold or natural-conversation quality. See [the roadmap](docs/ROADMAP.md), [product direction](docs/PRODUCT_DIRECTION_2026-12.md), and [machine-readable work ledger](planning/WORK_ITEMS.json).

**Release status:** protected `v0.1.3` remains the latest published release. The OCI security remediation merged to protected `main` as `a09d3bb4057e37a967f9daa88f57e1738799418c`. Exact PR-head OCI security preflight [#50475076388](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50475076388), Repository Validate [#50475079708](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50475079708), Runtime Integration [#50475079699](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50475079699), and S3 smoke [#50475079751](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50475079751) passed. Post-merge Repository Validate [#50515114140](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50515114140), Runtime Integration [#50515114176](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50515114176), and strict OCI security preflight [#50515114236](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50515114236) also passed on the exact merge SHA, including all eight image/platform scans. The current machine-readable ledger contains 112 items: 84 done, 6 cancelled/not-planned, and 22 planned/in-progress/review. The M0 architecture and executable-backlog baseline is complete through [Issue #599](https://github.com/mojtaba-arvin/voxpipe/issues/599) / [PR #624](https://github.com/mojtaba-arvin/voxpipe/pull/624), merged as `5bc34408cc7c1267bfaefcb4f8f53a522a7017e9`. The active Audio Intelligence M0–M9 capability roadmap and its evidence-based status matrix are documented in [the capability architecture](docs/architecture/audio-intelligence-capability-architecture.md). Per [ADR-0049](docs/decisions/ADR-0049-repository-ownership-boundaries.md), downstream iOS/Android product acceptance and GHif OTP/backend tests are owned by their respective consumer repositories and do not block VoxPipe completion or OCI release qualification. Production backup/erasure consistency (#327), object-storage retention/expiry (#339), representative-volume RPO/RTO (#361), and off-host PITR/immutability/key recovery (#362) remain deferred operator-evidence work, separate from mobile integration.

The current Audio Intelligence capability roadmap is tracked in [the capability architecture and M0–M9 execution plan](docs/architecture/audio-intelligence-capability-architecture.md). M0 architecture and executable-backlog baseline is complete through [PR #624](https://github.com/mojtaba-arvin/voxpipe/pull/624) (merge commit `5bc34408cc7c1267bfaefcb4f8f53a522a7017e9`); M1 structured extraction is complete through [#594](https://github.com/mojtaba-arvin/voxpipe/issues/594), and M2–M9 work is tracked in linked, dependency-ordered Issues. This roadmap does not convert optional human-gold datasets, hosted-provider activation, or production operator evidence into software merge gates.

**Product maturity:** VoxPipe includes tenant-scoped ingestion and transcript persistence, durable PostgreSQL-backed jobs/workflows, local Faster-Whisper STT, optional disabled-by-default Deepgram integration, VAD and diarization adapters, calibrated language identification, evidence-validated structured extraction, lexical and pgvector hybrid retrieval, adaptive provider routing, privacy-safe telemetry, tenant-scoped local erasure, provider-retention disclosures, and OCI release automation. These are repository implementation claims backed by tests; they are not a blanket production-readiness claim.

**Explicit limitations:** FLEURS VAD labels are utterance-envelope proxies, diarization data is controlled read speech rather than natural overlapping conversation, LID has no code-switch/noisy-field evaluation, extraction has no human-reviewed Persian gold set, and retrieval has no human-judged Persian relevance score or selected production embedding model. Deepgram remains disabled pending an API key and separately approved spend (current test budget: USD 0). Production capacity, staging SLOs, live notification delivery, customer-traffic canaries, production backup/PITR and RPO/RTO are not established. Structured extraction is now exposed through a tenant-scoped API and durable workflow when an explicit compatible provider is configured; it is not silently enabled, and evidence validation does not replace semantic quality evaluation. Local filesystem storage remains the default single-node option. S3-compatible mode removes the shared POSIX staging dependency between API and worker, but real-cloud IAM, durability, backup objectives and capacity remain deployment-specific.

**Default branch:** `main`


## Object storage configuration

The guided local stack uses the local filesystem adapter and needs no cloud credentials. A shared S3-compatible backend is merged but opt-in:

- Install its optional SDK with `pip install -r requirements-s3.txt`.
- Set `VOXPIPE_STORAGE_BACKEND=s3_compatible`, `VOXPIPE_S3_BUCKET`, `VOXPIPE_S3_REGION`, and an explicit `VOXPIPE_S3_SERVER_SIDE_ENCRYPTION=AES256` or `aws:kms`.
- KMS mode also requires `VOXPIPE_S3_KMS_KEY_ID` using the canonical provider key ID/ARN (not an alias). Credentials may come from a workload role or the paired `VOXPIPE_S3_ACCESS_KEY_ID` / `VOXPIPE_S3_SECRET_ACCESS_KEY` variables.
- Use `VOXPIPE_S3_ENDPOINT_URL` for an S3-compatible endpoint; non-loopback endpoints require HTTPS.

For the ingestion worker image, include the optional SDK with `docker build --build-arg VOXPIPE_INSTALL_S3=1 -f Dockerfile.worker -t voxpipe-worker-s3 .`; the default image and local Compose quickstart do not install or use boto3. Configure the Go API with its staging-only `VOXPIPE_S3_STAGING_ACCESS_KEY_ID` / `VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY` pair (or its own workload identity); configure the Python worker separately with its durable-object credential pair (or its own workload identity). See [the object-storage boundary](docs/architecture/storage.md) and [S3 deployment and recovery runbook](docs/operations/s3-storage-deployment.md). The separate-container topology no longer requires a shared POSIX staging volume; production cloud configuration and recovery objectives still require target-environment validation.

## Operational deployment boundary

VP-0046 completes the repository-scoped S3 deployment and recovery contract: separate runtime identities, content-free dependency readiness, lifecycle safety validation, version-recovery mechanics, outage-safe reconciliation and a deployment runbook. Local storage remains the quickstart default. A real deployment still needs target-provider IAM/policy review, coordinated PostgreSQL/object backup and restore rehearsal, measured capacity, explicit RPO/RTO, and a customer-traffic canary/rollback plan. No production account, bucket, region, KMS key or credential is selected by this repository. See [VP-0046](https://github.com/mojtaba-arvin/voxpipe/issues/157), [ADR-0046](docs/decisions/ADR-0046-s3-deployment-recovery.md), and [the S3 recovery runbook](docs/operations/s3-storage-deployment.md).

## Tenant-scoped erasure and provider retention

The versioned API exposes the `ingestion:erase` capability and a durable tenant-scoped local erasure lifecycle. Local completion is reported only after the reconciler verifies absence of in-scope source objects and asset-derived database rows. Cross-tenant lookups remain denied. This is local VoxPipe erasure, not end-to-end deletion.

The API separately reports `local_state`, `provider_state`, `provider_retention`, `backup_retention`, `legal_hold`, and `end_to_end_state`. Deepgram request opt-out is recorded as `policy_opt_out_requested`, not provider deletion; provider metadata/usage may be `retained_by_policy`. The privileged legal-hold registry and race-safe local-media worker enforcement are implemented together in PR #357 for [#328](https://github.com/mojtaba-arvin/voxpipe/issues/328) and [#353](https://github.com/mojtaba-arvin/voxpipe/issues/353); provider-data enforcement remains tracked separately in [#356](https://github.com/mojtaba-arvin/voxpipe/issues/356). Production backup expiry and restore evidence remain open in [#327](https://github.com/mojtaba-arvin/voxpipe/issues/327), [#338](https://github.com/mojtaba-arvin/voxpipe/issues/338), and [#339](https://github.com/mojtaba-arvin/voxpipe/issues/339). See [the ingestion lifecycle](docs/architecture/ingestion.md), [provider erasure and retention runbook](docs/operations/provider-erasure-retention.md), and [the v1 API contract](contracts/openapi/ingestion.v1.yaml).

## Design principles

1. **Autonomous by default, human-supervisable.** Agents can plan, implement, test, review, and recover routine work without a human in the loop; humans retain optional inspection and override authority.
2. **Evidence over declarations.** A task is complete only when its acceptance criteria have reproducible evidence.
3. **Contracts before implementations.** Components communicate through versioned, testable boundaries.
4. **Replaceable capabilities.** Providers, models, storage engines, and workflow runtimes sit behind explicit ports.
5. **Measure before optimizing.** Language and infrastructure choices require representative benchmarks, not blanket claims.
6. **Safe autonomy.** Least privilege, bounded retries, budgets, audit trails, and rollback are part of the design.
7. **Durable progress.** Work state lives in versioned repository artifacts, not only in an agent's conversation memory.

## Repository map

```text
.
├── .github/workflows/validate.yml
├── .agents/skills/
│   ├── voxpipe-task-execution/SKILL.md
│   ├── voxpipe-ci-triage/SKILL.md
│   ├── voxpipe-postgres-reliability/SKILL.md
│   ├── voxpipe-contract-evolution/SKILL.md
│   ├── voxpipe-ingestion/SKILL.md
│   └── voxpipe-asset-discovery/SKILL.md
├── .codex/agents/
│   ├── failure-triager.toml
│   ├── security-reviewer.toml
│   └── contract-reviewer.toml
├── .codex/config.toml
├── AGENTS.md
├── Makefile
├── Dockerfile.api
├── Dockerfile.worker
├── compose.yaml
├── README.md
├── LICENSE
├── go.mod
├── cmd/voxpipe-api/main.go
├── internal/httpapi/
│   ├── auth.go
│   ├── oidc.go
│   ├── upload_limits.go
│   ├── server.go
│   ├── staging.go
│   ├── store.go
│   ├── uuid.go
│   ├── server_test.go
│   ├── oidc_test.go
│   ├── upload_limits_test.go
│   └── store_integration_test.go
├── contracts/
│   ├── README.md
│   ├── examples/
│   │   ├── audio-asset.valid.json
│   │   ├── ingestion-session.valid.json
│   │   └── transcript.valid.json
│   ├── mcp/capabilities.v1.json
│   ├── openapi/ingestion.v1.yaml
│   └── schemas/
│       ├── audio-asset.v1.schema.json
│       ├── ingestion-session.v1.schema.json
│       └── transcript.v1.schema.json
├── docs/
│   ├── ROADMAP.md
│   ├── architecture/
│   ├── decisions/
│   └── operations/
├── migrations/postgres/
│   ├── 0001_create_ingestion_tables.sql
│   ├── 0002_add_tenant_rls_and_updated_at.sql
│   ├── 0003_create_durable_ingestion_jobs.sql
│   ├── 0004_add_upload_leases_and_audit.sql
│   └── 0005_add_job_started_at.sql
├── planning/WORK_ITEMS.json
├── requirements-dev.txt
├── requirements-postgres.txt
├── scripts/
│   ├── generate_mcp_docs.py
│   ├── inspect_ingestion_queue.py
│   ├── prepare_test_database.py
│   ├── reconcile_ingestion.py
│   ├── run_ingestion_worker.py
│   ├── bootstrap_local_postgres.py
│   ├── dev_quickstart.py
│   ├── validate_repo.py
│   └── voxpipe_cli.py
├── src/voxpipe/
│   ├── __init__.py
│   ├── ingestion/
│   │   ├── __init__.py
│   │   ├── jobs.py
│   │   ├── postgres.py
│   │   ├── recovery.py
│   │   ├── repository.py
│   │   ├── service.py
│   │   └── worker.py
│   ├── speech/
│   │   ├── __init__.py
│   │   ├── contracts.py
│   │   ├── ports.py
│   │   └── service.py
│   ├── mcp/
│   │   ├── __init__.py
│   │   └── server.py
│   ├── media/
│   │   ├── __init__.py
│   │   ├── probe.py
│   │   └── validation.py
│   └── storage/
│       ├── __init__.py
│       ├── local.py
│       ├── ports.py
│       └── staging.py
└── tests/
    ├── test_contract_schemas.py
    ├── test_ingestion_recovery.py
    ├── test_ingestion_service.py
    ├── test_ingestion_worker.py
    ├── test_local_storage.py
    ├── test_mcp_server.py
    ├── test_media_probe.py
    ├── test_media_validation.py
    ├── test_postgres_repository.py
    ├── test_staging_cleanup.py
    ├── test_speech_contracts.py
    └── test_validate_repo.py
```

## Quick start

Requirements: Python 3.11+, Go 1.25+, and Make. The repository pins Python 3.12 in `.python-version`; Go is used by the public HTTP API.

Create an isolated environment and install development/test dependencies:

```bash
make bootstrap
. .venv/bin/activate
make check
make go-check
```

The optional local STT runtime is installed separately with `pip install -r requirements-stt.txt`; provision and pin model weights before offline use. `FasterWhisperAdapter` defaults to local-only model loading, CPU int8, and no diarization. See [the STT evaluation](docs/research/stt-provider-evaluation.md) and [ADR-0022](docs/decisions/ADR-0022-first-stt-adapter.md). The optional `DeepgramNova3Adapter` uses the provider-neutral port and standard-library HTTPS transport; it requires `DEEPGRAM_API_KEY`, explicit runtime selection, and an operator-approved positive spend ceiling. Its tests use a fake transport and never send audio or incur provider charges. The adapter does not claim provider-side idempotency; ambiguous network failures are not automatically retried. The benchmark scorer accepts JSONL results from a consented corpus: `python scripts/benchmark_stt.py results.jsonl`. The optional private BYOD workflow uses the local resource map and evaluator documented in [local ASR evaluation](docs/operations/local-asr-evaluation.md); it leaves the pinned FLEURS runner unchanged.

Media integration tests require FFmpeg/ffprobe on the system. PostgreSQL integration tests run when `VOXPIPE_TEST_POSTGRES_ADMIN_DSN` is configured; CI provisions PostgreSQL 16 and a non-superuser RLS application role.

Run the authenticated MCP stdio adapter with `PYTHONPATH=src python -m voxpipe.mcp.server`; configure `VOXPIPE_MCP_API_URL` and `VOXPIPE_MCP_API_TOKEN`. See [MCP capabilities](docs/architecture/mcp-capabilities.md).

Set VOXPIPE_DEFAULT_RETENTION_DAYS to a positive value for server-assigned asset expiry; 0 (default) disables automatic asset expiry. Run per-tenant cleanup with PYTHONPATH=src python scripts/reconcile_ingestion.py --tenant-id UUID after setting VOXPIPE_DATABASE_DSN, VOXPIPE_STAGING_ROOT, and VOXPIPE_OBJECT_STORE_ROOT.

For a PostgreSQL deployment, install the optional driver with `pip install -r requirements-postgres.txt` and apply the versioned migrations using `voxpipe.ingestion.apply_migrations`. See [PostgreSQL operations](docs/architecture/postgres.md). The authenticated Go upload API and Python worker topology are described in [Upload API operations](docs/architecture/upload-api.md).

## First-party CLI

The CLI covers the core audio workflow without a custom API client:

```bash
PYTHONPATH=src python scripts/voxpipe_cli.py ingest ./meeting.wav --wait
PYTHONPATH=src python scripts/voxpipe_cli.py result SESSION_UUID --wait
PYTHONPATH=src python scripts/voxpipe_cli.py status SESSION_UUID
PYTHONPATH=src python scripts/voxpipe_cli.py search 'جلسه فروش' --language fa
PYTHONPATH=src python scripts/voxpipe_cli.py extract TRANSCRIPT_UUID --revision 1
PYTHONPATH=src python scripts/voxpipe_cli.py extraction EXTRACTION_UUID --wait
```

`ingest --wait` waits for upload/ingestion processing. The separate `result --wait` command waits for the asynchronous local or configured speech workflow and returns the transcript, segment timings and provenance. Search returns tenant-scoped transcript segments. The optional `extract` / `extraction` commands enqueue and retrieve evidence-grounded entities, events, topics, relations and action items for an immutable transcript revision. They require the dedicated `transcript:extract` and `structured:read` scopes and an explicitly configured provider. The bounded evidence audio-excerpt API is separate and requires `evidence:excerpt:read`; see the [consumer API example](contracts/examples/consumer-api.md). See [CLI setup, scopes and safety boundaries](docs/architecture/cli.md). The `health` command requires the separate `operations:read` scope and returns aggregate-only tenant queue/processing metrics. Use HTTPS outside loopback.

For operational aggregates, provision a separate least-privilege operator token with `operations:read` and run:

```bash
PYTHONPATH=src python scripts/voxpipe_cli.py health --window-hours 24
```

## Guided local quickstart

With Docker Compose v2 and Python 3.11+, run:

```bash
python3 scripts/dev_quickstart.py up
```

This builds and starts PostgreSQL 16, the Go API, ingestion worker and speech workflow worker; provisions the pinned local Faster-Whisper tiny model; creates a random local tenant/token; uploads a generated eSpeak speech sample; waits for actual transcription; and prints the transcript. No hosted STT provider or paid API key is required for transcription. Structured extraction is optional and disabled until a compatible local Ollama endpoint, model and immutable digest are configured; see [structured intelligence](docs/architecture/structured-intelligence.md). The API binds to loopback only; PostgreSQL is not exposed to the host.

Stop containers while preserving local data with `python3 scripts/dev_quickstart.py down`. See [the full quickstart and its security boundaries](docs/architecture/local-quickstart.md).

The API exposes unauthenticated, content-free `/health/live` and `/health/ready` probes for orchestration. Readiness checks PostgreSQL and the core ingestion schema; it does not prove worker progress or production SLOs. See [health-check semantics](docs/operations/health-checks.md).

## Development workflow

- Read [AGENTS.md](AGENTS.md) before changing the repository.
- Select work from [planning/WORK_ITEMS.json](planning/WORK_ITEMS.json).
- Follow the [agent execution protocol](docs/operations/agent-execution-protocol.md).
- Load the matching repository skill and use read-only specialist agents for independent review when supported.
- Record material architecture decisions as ADRs.
- Run `make check` for Python changes and `make go-check` for Go/cross-runtime changes before reporting completion. CI runs both gates independently.
- Keep changes focused and submit them through a pull request.

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md) for phase goals, gates, and current priorities.

## License

VoxPipe is distributed under the [MIT License](LICENSE).


## Distribution and releases

VoxPipe has three distinct distribution surfaces:

- **GitHub Releases** are the canonical version record and carry release notes, source references, the OCI release manifest, SBOMs, checksums and verified binary artifacts where produced. A GitHub Release alone does not mean that runnable container images were published.
- **GHCR** is the primary distribution channel for the self-hosted application: the API, worker and patched PostgreSQL/pgvector images. Deployments must use the exact manifest digests from the matching release manifest with [the published-image Compose guide](docs/operations/oci-publishing.md). Do not use a mutable `latest` tag.
- **PyPI** is reserved for a future standalone Python SDK or CLI with its own package boundary and compatibility/release policy. The multi-service VoxPipe server is not a PyPI package; no PyPI publication is currently promised.

The source-build `compose.yaml` and [guided local quickstart](docs/architecture/local-quickstart.md) remain the development/evaluation path. The digest-pinned `compose.images.yaml` overlay is the published-image path. Retrieval is intentionally excluded from the published image set until its multi-architecture dependency/runtime contract is accepted.

**Current v0.1.3 release:** the protected semantic-version Publisher completed successfully on 2026-12-12 (run [#48948133524](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48948133524)) for source commit `44bdc6be5827c5574b0e4707f20aba04fdb97c0d`. API, worker and patched PostgreSQL/pgvector indexes are published for linux/amd64 and linux/arm64; the release carries the OCI manifest, CycloneDX SBOMs, checksums and binary artifacts. See [the v0.1.3 release](https://github.com/mojtaba-arvin/voxpipe/releases/tag/v0.1.3), [ADR-0048](docs/decisions/ADR-0048-distribution-channels.md) and [OCI distribution operations](docs/operations/oci-publishing.md). Retrieval remains source-build-only. Production backup/DR and provider-retention guarantees are not implied by this repository-level release evidence.

The `Release candidate artifacts` workflow builds Linux amd64/arm64 API binaries, a source archive, a CycloneDX dependency SBOM, a release manifest and SHA-256 checksums. Candidate artifacts are not themselves a published OCI release or a production deployment.


## Current product direction (2026-12)

The current product boundary, Audio Intelligence M0–M9 capability roadmap, Persian ASR status, quality-evaluation gates and branch disposition policy are documented in [the capability architecture](docs/architecture/audio-intelligence-capability-architecture.md) and [Product direction and delivery plan](docs/PRODUCT_DIRECTION_2026-12.md). The full public Neyshekar V6.0 ASR test-split benchmark (VP-0080 / #429) is complete; production backup/retention and representative RPO/RTO evidence remain deferred as described in the roadmap. VoxPipe is an independent OSS engine and has no Ghif runtime dependency.


## Data enablement roadmap

This repository's BYOD, self-hosted data intake, qualification, provenance, and evaluation decisions are recorded in the [data enablement adoption roadmap](docs/data-enablement-roadmap.md). The shared architecture principles are maintained in [commands](https://github.com/mojtaba-arvin/commands/blob/main/docs/data-enablement-architecture.md); implementation remains repository-owned.


## Cross-repository ownership

VoxPipe is the independent audio-intelligence provider. GHif owns application/backend orchestration, OTP/identity and recording-library lifecycle. iOS and Android repositories own their native clients, UI/app lifecycle, Simulator/Emulator suites and physical-device acceptance. VoxPipe owns provider-side API/contract tests, speech processing, runtime, storage, OCI build, security and provenance. The accepted boundary is documented in [ADR-0049](docs/decisions/ADR-0049-repository-ownership-boundaries.md).

Consumer workflows may pin and exercise immutable VoxPipe artifacts, but iOS/Android UI, OTP, Simulator/Emulator, app-restart and independent human-review gates remain consumer-owned. Their status does not block VoxPipe software completion or release qualification. See the owning consumer repositories for their live acceptance state.


## Go SDK

The first generated client is Go, selected from public integration evidence in [GHif](https://github.com/mojtaba-arvin/ghif). The source package is github.com/mojtaba-arvin/voxpipe/sdk/go; it is generated from the versioned OpenAPI contracts and uses the same auth, error, retry, idempotency and pagination semantics as the Consumer API. See the [Go SDK guide](sdk/go/README.md), [conformance policy](docs/architecture/sdk-conformance.md), and [ADR-0052](docs/decisions/ADR-0052-sdk-strategy.md).

The Python CLI remains a first-party CLI, not a separately supported Python SDK. TypeScript/JavaScript SDK work is deferred until a public consumer demonstrates demand. No independent SDK package release is promised by this change.
