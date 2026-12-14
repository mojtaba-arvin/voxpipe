# Durable Workflow and Agent Orchestration Options

**Original comparison checked:** 2026-11-19  
**Current addendum checked:** 2026-12-14  
**Status:** Comparative research. ADR-0034 selects the bounded PostgreSQL-native workflow journal for current repository scope; no additional external workflow runtime has been approved.

## Decision context

VoxPipe needs durable audio-processing jobs and, separately, durable multi-agent engineering/operations workflows. These may have different requirements. Do not assume one engine must own both planes.

## Shortlist

| Dimension | Temporal | DBOS | Restate |
|---|---|---|---|
| Core model | External durable workflow service with language SDKs | Library-backed durable execution using PostgreSQL | Distributed durable execution runtime and log |
| Python | Official SDK | Official SDK | Official SDK |
| Go | Official SDK | Official SDK | Official SDK |
| TypeScript | Official SDK | Official SDK | Official SDK |
| Durable jobs | Workflows and, as of Sep 2026, GA Standalone Activities | Workflows, steps, queues, scheduling | Durable functions, workflows, async tasks |
| Operational footprint | Separate Temporal service/Cloud plus workers | PostgreSQL plus application processes; optional Conductor | Restate runtime/server plus services |
| Agent relevance | Durable workflows and activities; workflow messages via Signals, Queries, and Updates | Official durable-agent examples; inbox/receive pattern for long-lived approvals | Durable agent integrations, multi-agent calls, and human approvals via awakeables/promises |
| License observed in upstream repository | MIT (Temporal server repository) | MIT (DBOS Python repository) | Business Source License 1.1; Additional Use Grant permits own/internal deployments but restricts offering a Public Restate Platform Service |
| Key evaluation risk | Workflow determinism, service operations, history/versioning and cost | Postgres coupling, transaction boundaries, concurrency and operational scaling | BSL restrictions, runtime adoption, SDK maturity for our exact use cases, state/version evolution |

## Evidence from official sources

### Temporal

- Python client supports starting workflows, signaling, querying, and retrieving results: https://docs.temporal.io/develop/python/client/temporal-client
- Standalone Activities became generally available across Python, Go, TypeScript, and other SDKs on 2026-09-15. The documented feature set includes durable jobs, retries, timeouts, heartbeats, priority/fairness, start delay, and lifecycle controls: https://temporal.io/changelog/standalone-activities-durable-job-processing-ga
- Temporal's standalone activity model may cover a durable job queue without forcing every task into a multi-step workflow.
- Workflow Signals, Queries, and Updates provide asynchronous and synchronous message-passing patterns: https://docs.temporal.io/encyclopedia/workflow-message-passing
- The upstream Temporal server repository declares MIT: https://github.com/temporalio/temporal/blob/main/LICENSE

**Interpretation:** Strong candidate when workflow history, long-running orchestration, cross-service coordination, and independent orchestration operations justify a dedicated system.

### DBOS

- Official documentation describes durable workflows, steps, queues, scheduling, messaging, and timers backed by PostgreSQL: https://docs.dbos.dev/
- Python workflow documentation describes recovery from the last completed step and explains the distinction between retried steps and committed transactions: https://docs.dbos.dev/python/tutorials/workflow-tutorial
- DBOS supports multiple languages and documents cross-language interaction between separately deployed applications through clients/shared system databases: https://docs.dbos.dev/architecture
- Official material includes AI-agent integrations and examples: https://www.dbos.dev/
- The official Python agent-inbox example demonstrates durable workflows waiting hours or days for human input and resuming after process restarts: https://docs.dbos.dev/python/examples/agent-inbox
- The DBOS Python repository declares MIT: https://github.com/dbos-inc/dbos-transact-py/blob/main/LICENSE

**Interpretation:** Strong candidate for an initial Python-centric modular system if PostgreSQL is already a foundational dependency and we want to avoid operating a separate workflow cluster. Exactly-once guarantees must be understood at the transaction boundary; external side effects still require idempotency and careful step design.

### Restate

- Official documentation positions Restate for durable agents, workflows, microservice orchestration, and event processing: https://restate.dev/
- The official project lists SDKs for Python, Go, TypeScript, Java/Kotlin, and Rust: https://github.com/restatedev/restate
- Restate's durable promises/awakeables support external callbacks and human approvals, while its agent integrations document durable multi-agent communication: https://github.com/restatedev/docs-restate/blob/main/docs/tour/microservice-orchestration.mdx
- The current upstream server repository uses Business Source License 1.1. Its Additional Use Grant permits production and internal deployments of the licensee's own services, while restricting a Public Restate Platform Service. Review the exact license text and intended VoxPipe distribution model before adoption: https://github.com/restatedev/restate/blob/main/LICENSE

**Interpretation:** Strong candidate for low-latency durable service interactions and stateful orchestration. The BSL 1.1 terms are a material product/distribution consideration; a self-hosted VoxPipe deployment appears distinct from offering Restate itself as a public platform, but the exact planned use must be checked against the full license and legal advice. Validate SDK behavior, deployment topology, operational requirements, and versioning semantics in a small proof of concept before adoption.

## Provisional recommendation

ADR-0034 is the operative decision for current repository scope: keep the existing bounded PostgreSQL-native workflow journal and ingestion queue. Do not add a second workflow engine without a concrete capability gap and comparative evidence.

If that journal later proves insufficient, DBOS is the closest PostgreSQL-oriented candidate; Temporal is the alternative when standalone durable jobs, workflow history, and independently operated orchestration justify the additional service. Restate should be reconsidered only for a demonstrated need for durable service-to-service interactions or stateful actors, with its current license terms reviewed for the intended distribution model.

The shortlist is not a decision to add any dependency. Any future proof of concept must compare the same VoxPipe workload and verify recovery correctness, duplicate side effects, cancellation, latency, throughput, operational burden, observability, deployment footprint, upgrade safety, and license impact.

## Proof-of-concept acceptance criteria

- A workflow survives worker/process termination and resumes without repeating completed durable steps.
- External calls use idempotency keys or an equivalent deduplication strategy.
- Retryable and non-retryable errors are classified explicitly.
- Cancellation and timeout behavior are observable and tested.
- A second worker can safely claim and execute queued work.
- Workflow history/state can be inspected and correlated with application traces.
- The same workload is run with documented versions, hardware, concurrency, and repetitions.
- License, self-hosting, backup/restore, upgrade, and operational costs are reviewed.

## Sources and freshness

All sources above are official project documentation or project-maintained repositories, checked on 2026-11-19. License observations are based on the upstream repository LICENSE files at the linked revisions and are not legal advice. Marketing performance claims are not used as benchmark evidence.


## Current-source update — 2026-12-14

This addendum refreshes the 2026-11-19 comparison using current official documentation. It does not change ADR-0034 or select a new runtime.

### Temporal: standalone durable jobs are now GA

Temporal documents Standalone Activities as generally available across Go, Python, TypeScript, Java, .NET, and Ruby. They provide durable job execution with retries, timeouts, heartbeats, priority/fairness, deduplication, delayed start, and lifecycle controls. A Standalone Activity is an independent top-level execution and does not have a Workflow Event History; a Workflow Activity is scoped to a Workflow Run and its steps are recorded in workflow history. This distinction matters when comparing a durable queue to a multi-step orchestration engine.

- GA announcement: https://temporal.io/changelog/standalone-activities-durable-job-processing-ga
- Activity execution and Standalone-vs-Workflow comparison: https://docs.temporal.io/activity-execution
- Self-hosted service, security, visibility, monitoring, and upgrade guidance: https://docs.temporal.io/self-hosted-guide

**Updated assessment:** Temporal is more capable for a durable workflow/job service than the older comparison may suggest, but it still introduces an independently operated service (or Temporal Cloud). Do not count standalone activity support as proof that VoxPipe needs a second workflow engine.

### DBOS: distinguish core transactions from paid control-plane extensions

Current DBOS documentation lists Python, TypeScript, Go, Java, and Rust SDKs and describes durable workflows, queues, observability, and control-plane capabilities. The Go datasource documentation states that a DBOS-managed transaction commits application writes and the durability record atomically in the same database. It explicitly distinguishes this from a step that writes to a database and can re-execute after a crash between the write and checkpoint.

- Current documentation and SDK overview: https://docs.dbos.dev/
- Go datasource transaction guarantee and migration/permission details: https://docs.dbos.dev/golang/tutorials/transaction-tutorial
- Go workflow recovery and deterministic replay requirements: https://docs.dbos.dev/golang/tutorials/workflow-tutorial
- Enterprise Extensions are a separate package/license and include features such as Conductor access, workflow retention, auto-upgrade, suspension, external storage, archiving, and sharding: https://docs.dbos.dev/enterprise-extensions

**Updated assessment:** The atomic exactly-once statement applies to the documented DBOS transaction boundary when the application write and durability record share the managed database transaction. It does not make arbitrary provider calls or external side effects exactly-once. Evaluate core DBOS Transact separately from Enterprise Extensions; do not assume Conductor, sharding, archival, or other enterprise features are part of the open-source core.

### Restate: re-check the actual server license, not marketing shorthand

The current upstream server LICENSE remains Business Source License 1.1. Its Additional Use Grant permits production deployments invoking services/workflows written by the licensee and internal deployments, while prohibiting a Public Restate Platform Service as defined by the license. The license text also specifies a future change to Apache 2.0 four years after release. Restate's SDK repositories and server evolve independently; pin and inspect the exact server release/license before any adoption.

- Current upstream LICENSE: https://github.com/restatedev/restate/blob/main/LICENSE
- Current upstream project and SDK overview: https://github.com/restatedev/restate

**Updated assessment:** Treat the server as source-available under BSL 1.1, not as OSI-approved open source today. A self-hosted deployment for VoxPipe's own services is explicitly within the Additional Use Grant described in the current LICENSE, but offering a managed public platform for third-party registered services is restricted. Any commercial distribution or hosted-service plan needs a version-specific license review.

### Important boundary: internal workflow engine versus external consumer adapter

There are two different decisions and they must not be conflated:

1. **VoxPipe internal durable execution:** ADR-0034 selected the bounded PostgreSQL-native workflow journal for current repository scope. Temporal, DBOS, and Restate are alternatives only if a measured internal capability gap justifies revisiting that decision.
2. **V3 external-orchestrator adapter:** the adapter is a client of VoxPipe's authenticated Consumer API. The target runtime belongs to the consuming product/team. Selecting Temporal, DBOS, or Restate as an internal VoxPipe engine does not identify which external orchestrator should receive a first-party adapter. A concrete adapter still requires a named target, supported deployment/version, authorization model, and a reproducible integration environment.

Until those target details are selected, the correct repository work is to preserve and test the provider-neutral HTTP contract. Do not introduce a guessed platform integration, public SDK, second queue, caller-controlled tenant/provider/model/storage fields, or paid dependency.

### Decision gates before a future runtime spike

- Name the exact consumer/orchestrator product and supported version.
- Identify who owns the orchestrator deployment and who provisions its credentials.
- Define the credential mechanism and minimum scopes for ingestion, status, result, cancellation, and erasure; do not assume one token needs every scope.
- Verify where audio bytes are uploaded and how secrets, retries, restarts, and cancellation are handled.
- Provide an authorized test environment and synthetic audio fixture; no production credential, customer audio, paid provider call, or production deployment is needed for the initial conformance spike.
- Reuse the adapter conformance checklist in docs/architecture/external-orchestrator-execution.md and verify exact Consumer OpenAPI operation IDs, scopes, status semantics, immutable result pagination, and log redaction.
- Keep target-specific workflow definitions and credentials outside the VoxPipe core API and do not claim exactly-once external side effects.

## Current-source freshness

The 2026-12-14 update checked the official Temporal GA announcement and self-hosted/Activity documentation, DBOS documentation for Go workflows, datasource transactions and Enterprise Extensions, and the current Restate upstream LICENSE. Earlier comparison entries remain historical where they are explicitly dated 2026-11-19. This research is a capability and licensing comparison, not a workload benchmark or legal opinion.
