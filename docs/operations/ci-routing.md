# VoxPipe CI routing matrix

The CI workflows are split by the evidence a change needs. A pull request should not pay for unrelated infrastructure or model evaluation.

## Always-on PR orchestration
- `.github/workflows/validate.yml` runs a lightweight path classifier and the final required-result aggregator.
- Commit-message policy runs for pull requests.
- Python, Go/PostgreSQL, observability, PostgreSQL backup/restore, and telemetry jobs are selected independently from changed paths.
- Documentation-only changes do not start those integration jobs.
- The aggregate `Python and PostgreSQL integration` result remains present and fails closed if the classifier or any selected job fails. Intentionally skipped scoped jobs are accepted.

## Runtime integration
- Quickstart E2E is selected for application/runtime source, contracts, migrations, Compose/Docker, and quickstart/bootstrap changes.
- S3 integration is selected only for storage/ingestion implementation, S3 deployment/configuration, S3 verification scripts, and S3-specific tests.
- A speech/LID-only source change can run quickstart where appropriate, but does not automatically run S3 integration.
- Pushes to main, scheduled runs, and manual dispatch retain full runtime integration.

## Expensive model evaluation
Dedicated benchmark and model-runtime workflows retain their own explicit path filters and manual/scheduled entry points. The Silver extraction/retrieval PR workflow is scoped to Group A/Group B code, tests, and dependencies; Persian ASR/LID/alignment changes must not launch those unrelated evaluations. Do not broaden benchmark workflows to all source changes. When adding a workflow, document its input paths and evidence class here.

## Change-routing rules
1. Keep path classification conservative: include every file that can affect the relevant runtime contract.
2. Do not use a whole-workflow path filter for a required check unless an always-running aggregate status is guaranteed.
3. Workflow-definition-only changes are validated by the lightweight workflow linter; they must not self-trigger expensive model/runtime benchmarks. Keep manual and scheduled entry points available for explicit end-to-end verification.
4. Do not replace real model or dataset evidence with fixtures to make CI faster.
5. Keep release and scheduled full-validation paths available.
6. Concurrency cancellation is limited to superseded pull-request runs. Main-branch, scheduled, manual, and release evidence is not cancelled by newer runs in the same workflow group.
7. When changing this matrix, validate at least docs-only, LID-only, S3-only, speech, dependency, workflow, and release/schedule scenarios.
