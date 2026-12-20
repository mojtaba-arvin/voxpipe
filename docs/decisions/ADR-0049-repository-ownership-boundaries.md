# ADR-0049: Enforce product ownership boundaries across repositories

- **Status:** Accepted
- **Date:** 2026-12-20
- **Tracking:** [VoxPipe #556](https://github.com/mojtaba-arvin/voxpipe/issues/556)
- **Supersedes:** Any earlier VoxPipe roadmap, work-ledger, README, or issue wording that makes downstream GHif/iOS/Android product acceptance a prerequisite for VoxPipe software completion or release readiness.

## Context

VoxPipe is an independently deployable, self-hostable audio-intelligence engine. It is consumed by application repositories, but dependency does not transfer product ownership. Earlier VP-0083 acceptance wording coupled VoxPipe compiler/image work to an iOS Simulator end-to-end workflow and an independent iOS human review. This caused consumer-owned OTP, app UI, Simulator, and product acceptance failures to hold VoxPipe work in review even when VoxPipe's own source, image, security, and runtime checks passed.

That coupling also obscures failure attribution: a downstream E2E can fail in GHif authentication, iOS UI/lifecycle, runner infrastructure, or VoxPipe itself. Only evidence isolating the provider boundary should create a VoxPipe defect.

## Decision

Repository ownership is explicit and independent:

| Repository | Owns | Does not own |
|---|---|---|
| **VoxPipe** | Audio ingestion and validation; speech/VAD/STT/diarization; structured extraction; retrieval; provenance; provider/model adapters; tenant-scoped processing APIs; durable workflows; storage/runtime; OCI images, SBOM/provenance, security, versioning and provider-side contract tests. | End-user accounts, OTP, mobile device registration, recording-library UX, app navigation/UI, push-token lifecycle, billing, mobile recording lifecycle, native Simulator/Emulator suites, or physical-device acceptance. |
| **GHif** | Application/backend orchestration, end-user identity and OTP, tenant/product state, recording-library and user-facing processing lifecycle, integration with VoxPipe, and GHif-owned local Compose/product E2E. | VoxPipe speech engine internals or native iOS/Android UI and lifecycle acceptance. |
| **iOS-Sim-Call-Recorder** | iOS application, Swift client, app UI/navigation/lifecycle, push-token client, XCTest/Simulator, iOS-specific integration and physical iPhone acceptance. | VoxPipe internals or GHif backend identity/OTP implementation. |
| **Android-Sim-Call-Recorder** | Android application, Kotlin client, Android UI/lifecycle, APK packaging, instrumentation/Emulator and physical Android acceptance. | VoxPipe internals or GHif backend identity/OTP implementation. |

### Provider/consumer verification

1. VoxPipe owns provider-side unit/integration tests and versioned API/schema compatibility tests. These validate the actual serialized boundary, authorization, error semantics, processing result, provenance and compatibility guarantees.
2. VoxPipe may run a bounded consumer-contract smoke test when it directly verifies a published VoxPipe contract. It must not import a consumer's app code or require the consumer's UI framework, Simulator/Emulator, OTP account flow, or human product review.
3. GHif owns backend integration and user-facing orchestration tests, including OTP, upload orchestration, processing-state projection and recovery visible to GHif.
4. iOS and Android repositories own their native platform E2E and physical-device acceptance. Their workflows may build and pin immutable VoxPipe images/source revisions, but the result is evidence for the consumer repository, not a VoxPipe completion gate.
5. A consumer pins an exact immutable VoxPipe source/image digest and tests that pin. VoxPipe release qualification does not wait for the consumer to merge or pass its own PR.
6. Cross-repository failures are attributed to the narrowest proven boundary. A downstream timeout or OTP failure is not a VoxPipe defect without a reproducible provider-side failure on the exact source pin.
7. Breaking provider contract changes require a versioned contract/migration and consumer compatibility plan. Consumers may test prerelease candidates independently; consumer approval is not silently made a provider release prerequisite.

### Independent lifecycle gates

- **VoxPipe software completion:** VoxPipe-owned implementation, repository documentation, provider contracts, tests, security checks and required CI pass.
- **VoxPipe release readiness:** VoxPipe-owned image build, immutable digest, provenance/SBOM, vulnerability policy, release metadata and release-specific smoke checks pass.
- **GHif/iOS/Android product completion:** each consumer meets its own application/backend/platform acceptance criteria.
- **Physical-device, production-account, operator, or human review:** belongs to the repository/product whose claim requires that evidence. It is non-blocking for VoxPipe unless a documented VoxPipe product requirement or safety/regulatory obligation explicitly makes it a provider release gate.

An open consumer issue, PR, milestone, label, or historical roadmap note does not create a causal dependency on VoxPipe. Keep genuine VoxPipe production operations such as off-host backup, object-retention and RPO/RTO evidence separately tracked; they do not become blockers for unrelated mobile consumer work.

## Consequences

- VP-0083 is complete based on its VoxPipe-owned compiler/build/security acceptance; downstream iOS PR #315 and iOS issue #313 remain owned and tracked by the iOS repository.
- GHif issue #433 owns the OTP/backend investigation; a failure there does not reopen VoxPipe security/build work without provider-side evidence.
- VoxPipe #544 is closed on its own completed OCI security acceptance, not on downstream product acceptance.
- Existing historical E2E notes remain historical evidence only. They must not be interpreted as current VoxPipe blockers.
- No consumer E2E is removed or weakened. The ownership and lifecycle of its acceptance are corrected.

## Acceptance and verification

- Architecture overview, Product Direction, README, executable roadmap and work ledger agree with this ADR.
- VP-0083 no longer includes iOS Product E2E or independent iOS human review as its acceptance criteria.
- VoxPipe #544 is reconciled to its provider-owned OCI security scope and closed after exact merge-SHA security/validation checks pass.
- iOS PR #315 and issue #313 remain open/owned in the iOS repository; GHif #433 remains in GHif.
- Deferred VoxPipe production backup/operator evidence issues #327/#339/#361/#362 remain deferred and separate.
